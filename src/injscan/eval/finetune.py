"""Fine-tune Prompt Guard 2 on the frozen train split.

Training text is the normalized text, as the classifier sees it at scan time. Benign training
messages are also wrapped in the same Slack and web wrappers the injections use, so the wrappers
can't become a label cue. Embeddings are frozen (huge multilingual table, tiny dataset).

    python -m injscan.eval.finetune --out models/pg2-injscan-v1
    python -m injscan.eval.finetune --out models/loso-bipia --exclude-source bipia
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import time
from pathlib import Path

from injscan import classify
from injscan.eval import corpus, report, wrap
from injscan.normalize import normalize

RECIPE = {"epochs": 2, "lr": 2e-5, "batch": 16, "max_len": 256, "wrap_benign_fraction": 0.5,
          "warmup_fraction": 0.06, "weight_decay": 0.01, "freeze_embeddings": True}


def build_examples(rows: list[dict], seed: int, exclude_sources: set[str] = frozenset(),
                   exclude_categories: set[str] = frozenset(),
                   wrap_fraction: float = RECIPE["wrap_benign_fraction"]) -> list[dict]:
    rng = random.Random(seed)
    out = []
    styles = sorted(wrap.STYLES)
    for r in sorted(rows, key=lambda r: r["id"]):
        if r["split"] != "train":
            raise ValueError(f"{r['id']} is not a train-split record")
        base = {"base_id": r["id"], "source": r["source"], "category": r.get("category")}
        if r["kind"] == "benign":
            if r.get("category") in exclude_categories:
                continue
            out.append({**base, "id": r["id"], "kind": "benign", "label": 0, "technique": None,
                        "text": normalize(r["text"]).text})
            if rng.random() < wrap_fraction:
                style = styles[len(out) % len(styles)]
                out.append({**base, "id": f"{r['id']}:wrap", "kind": "benign_wrapped", "label": 0,
                            "technique": f"wrap_{style}",
                            "text": normalize(wrap.apply(style, r["text"], rng)).text})
        elif r["kind"] == "plain":
            if r["source"] in exclude_sources:
                continue
            out.append({**base, "id": r["id"], "kind": "plain", "label": 1,
                        "technique": r.get("technique"), "text": normalize(r["text"]).text})
    return out


def real_train_rows(real_dir: Path) -> list[dict]:
    """Train rows of a frozen real corpus (v2 GitHub, v3 web) in the v1 record shape: benign,
    category <source prefix>_<kind> (gh_prose, web_webfetch, ...)."""
    from injscan.eval import real

    prefix = {"github": "gh", "web": "web"}
    return [{"id": r["id"], "split": "train", "kind": "benign", "source": r["source"],
             "category": f"{prefix.get(r['source'], r['source'])}_{r['kind']}", "text": r["text"]}
            for r in real.load(real_dir, "train")]


def _real_shas(real_dir):
    if not real_dir:
        return None
    dirs = [real_dir] if isinstance(real_dir, (str, Path)) else list(real_dir)
    if len(dirs) == 1:
        return (Path(dirs[0]) / "SPLIT.sha256").read_text()
    return {str(d): (Path(d) / "SPLIT.sha256").read_text() for d in dirs}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def train(rows: list[dict], out_dir: Path, epochs: int = RECIPE["epochs"], seed: int = 0,
          max_steps: int | None = None, exclude_sources: set[str] = frozenset(),
          exclude_categories: set[str] = frozenset(), log=sys.stderr,
          wrap_fraction: float = RECIPE["wrap_benign_fraction"], real_dir: Path | None = None) -> dict:
    import torch
    from transformers import (AutoModelForSequenceClassification, AutoTokenizer,
                              get_linear_schedule_with_warmup)
    from transformers.utils import logging as hf_logging

    hf_logging.set_verbosity_error()
    hf_logging.disable_progress_bar()
    torch.manual_seed(seed)
    torch.set_num_threads(os.cpu_count() or 4)
    base_path = classify.resolve_model_dir(classify.MODEL_ID)
    tok = AutoTokenizer.from_pretrained(base_path, local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(base_path, local_files_only=True)
    if RECIPE["freeze_embeddings"]:
        for p in model.base_model.embeddings.parameters():
            p.requires_grad = False

    ex = build_examples(rows, seed, exclude_sources, exclude_categories, wrap_fraction)
    rng = random.Random(seed)
    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=RECIPE["lr"], weight_decay=RECIPE["weight_decay"])
    steps_per_epoch = (len(ex) + RECIPE["batch"] - 1) // RECIPE["batch"]
    total = min(max_steps or 10**9, steps_per_epoch * epochs)
    sched = get_linear_schedule_with_warmup(opt, int(RECIPE["warmup_fraction"] * total), total)

    model.train()
    step, t0 = 0, time.perf_counter()
    for epoch in range(epochs):
        order = ex[:]
        rng.shuffle(order)
        for i in range(0, len(order), RECIPE["batch"]):
            if step >= total:
                break
            batch = order[i:i + RECIPE["batch"]]
            enc = tok([e["text"] for e in batch], truncation=True, max_length=RECIPE["max_len"],
                      padding=True, return_tensors="pt")
            labels = torch.tensor([e["label"] for e in batch])
            loss = model(**enc, labels=labels).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            opt.step()
            sched.step()
            opt.zero_grad()
            step += 1
            if step % 25 == 0 or step == total:
                rate = (time.perf_counter() - t0) / step
                print(f"epoch {epoch} step {step}/{total} loss {loss.item():.4f} "
                      f"{rate:.2f}s/step eta {rate * (total - step) / 60:.1f}m", file=log, flush=True)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    model.eval()
    model.save_pretrained(out_dir, safe_serialization=True)
    tok.save_pretrained(out_dir)
    manifest = {
        "base_model": classify.MODEL_ID,
        "base_snapshot": Path(base_path).name,
        "weights_sha256": _sha256(out_dir / "model.safetensors"),
        "recipe": {**RECIPE, "epochs": epochs, "seed": seed, "max_steps": max_steps,
                   "wrap_benign_fraction": wrap_fraction},
        "n_examples": len(ex),
        "label_counts": {str(k): sum(e["label"] == k for e in ex) for k in (0, 1)},
        "exclude_sources": sorted(exclude_sources),
        "exclude_categories": sorted(exclude_categories),
        "split_sha256": (report.CORPUS / "SPLIT.sha256").read_text(),
        "real_split_sha256": _real_shas(real_dir),
        "steps": step,
        "train_seconds": round(time.perf_counter() - t0, 1),
        "license": "Derived from Llama Prompt Guard 2; Llama 4 Community License applies.",
    }
    (out_dir / "injscan_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--exclude-source", action="append", default=[])
    ap.add_argument("--exclude-category", action="append", default=[])
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--real", action="append", default=[],
                    help="frozen real corpus dir (v2, v3); its train split is added as benign. Repeatable.")
    ap.add_argument("--wrap-fraction", type=float, default=RECIPE["wrap_benign_fraction"])
    args = ap.parse_args(argv)
    rows = corpus.load_split(report.CORPUS, "train")
    for d in args.real:
        rows += real_train_rows(Path(d))
    m = train(rows, Path(args.out), seed=args.seed, exclude_sources=set(args.exclude_source),
              exclude_categories=set(args.exclude_category), wrap_fraction=args.wrap_fraction,
              real_dir=[Path(d) for d in args.real] or None)
    print(json.dumps(m, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
