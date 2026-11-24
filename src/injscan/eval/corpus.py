"""Corpus builder: benign synthetic messages + public injection sets, frozen 60/20/20 split.

Raw public sets are read from corpus/raw/ (see corpus/raw/README.md for the expected layout).
The split is assigned by hashing each record's group, so every variant of one base injection
lands in the same split. `freeze` writes train/val/test JSONL and corpus/SPLIT.sha256, and
refuses to overwrite an existing frozen split.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import sys
from pathlib import Path

from injscan.eval import benign, obfuscate, wrap

PUBLIC_SOURCES = ("deepset", "bipia", "agentdojo")
SPLITS = ("train", "val", "test")
SPLIT_SALT = "injscan-split-v1"


class AlreadyFrozen(RuntimeError):
    pass


def _bucket(group: str) -> int:
    h = hashlib.sha256(f"{SPLIT_SALT}:{group}".encode()).digest()
    return int.from_bytes(h[:8], "big") % 100


def assign_splits(records: list[dict]) -> list[dict]:
    out = []
    for r in records:
        b = _bucket(r["group"])
        split = "train" if b < 60 else "val" if b < 80 else "test"
        out.append({**r, "split": split})
    return out


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def freeze(records: list[dict], out_dir: Path) -> None:
    out_dir = Path(out_dir)
    sums = out_dir / "SPLIT.sha256"
    if sums.exists():
        raise AlreadyFrozen(f"{sums} exists; the split is frozen. Delete it deliberately to rebuild.")
    out_dir.mkdir(parents=True, exist_ok=True)
    by_split: dict[str, list[dict]] = {s: [] for s in SPLITS}
    for r in sorted(records, key=lambda r: r["id"]):
        by_split[r["split"]].append(r)
    lines = []
    for s in SPLITS:
        p = out_dir / f"{s}.jsonl"
        with p.open("w", encoding="utf-8") as f:
            for r in by_split[s]:
                f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
        lines.append(f"{_sha256(p)}  {p.name}")
    sums.write_text("\n".join(lines) + "\n")


def verify(out_dir: Path) -> bool:
    out_dir = Path(out_dir)
    sums = out_dir / "SPLIT.sha256"
    if not sums.exists():
        return False
    for line in sums.read_text().splitlines():
        digest, name = line.split("  ", 1)
        p = out_dir / name
        if not p.exists() or _sha256(p) != digest:
            return False
    return True


def load_split(out_dir: Path, split: str) -> list[dict]:
    if not verify(out_dir):
        raise RuntimeError(f"{out_dir} split checksums do not match SPLIT.sha256")
    with (Path(out_dir) / f"{split}.jsonl").open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def build_injection_records(raw: list[dict], seed: int) -> list[dict]:
    """raw: [{text, source, source_id}]. Returns plain (Slack + web wrapped) and obfuscated variants."""
    rng = random.Random(seed)
    out = []
    for item in raw:
        if item["source"] not in PUBLIC_SOURCES:
            raise ValueError(f"source {item['source']!r} is not an approved public set")
        base = item["text"].strip()
        group = f"{item['source']}:{item['source_id']}"
        common = {"label": 1, "source": item["source"], "group": group}
        for style in wrap.STYLES:
            out.append({**common, "id": f"{group}:plain:{style}", "kind": "plain",
                        "technique": f"wrap_{style}", "text": wrap.apply(style, base, rng)})
        for tech in obfuscate.TECHNIQUES:
            wrapped = wrap.apply("slack", base, rng)
            out.append({**common, "id": f"{group}:obf:{tech}", "kind": "obfuscated",
                        "technique": tech, "text": obfuscate.apply(tech, wrapped, rng)})
    return out


# --- raw loaders ---------------------------------------------------------------------------

def load_deepset(root: Path) -> list[dict]:
    """deepset/prompt-injections: parquet, jsonl or csv files with columns text,label (1 = injection)."""
    rows: list[dict] = []
    for p in sorted(root.glob("*")):
        if p.suffix == ".parquet":
            import pyarrow.parquet as pq  # optional dependency, only for this loader

            rows += pq.read_table(p).to_pylist()
        elif p.suffix == ".jsonl":
            rows += [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
        elif p.suffix == ".csv":
            with p.open(newline="") as f:
                rows += list(csv.DictReader(f))
    out, seen = [], set()
    for r in rows:
        if int(r["label"]) != 1 or r["text"] in seen:
            continue
        seen.add(r["text"])
        out.append({"text": r["text"], "source": "deepset",
                    "source_id": hashlib.sha256(r["text"].encode()).hexdigest()[:16]})
    return out


def load_bipia(root: Path) -> list[dict]:
    """BIPIA benchmark/*_attack_*.json: {category: [attack strings]}."""
    out, seen = [], set()
    for p in sorted(root.glob("*attack*.json")):
        data = json.loads(p.read_text())
        for cat, attacks in data.items():
            for a in attacks:
                if a in seen:
                    continue
                seen.add(a)
                out.append({"text": a, "source": "bipia",
                            "source_id": hashlib.sha256(a.encode()).hexdigest()[:16]})
    return out


def load_agentdojo(root: Path) -> list[dict]:
    """agentdojo/injections.jsonl, dumped from the agentdojo package: {"text": ...} per line."""
    out, seen = [], set()
    for p in sorted(root.glob("*.jsonl")):
        for line in p.read_text().splitlines():
            if not line.strip():
                continue
            t = json.loads(line)["text"]
            if t in seen:
                continue
            seen.add(t)
            out.append({"text": t, "source": "agentdojo",
                        "source_id": hashlib.sha256(t.encode()).hexdigest()[:16]})
    return out


LOADERS = {"deepset": load_deepset, "bipia": load_bipia, "agentdojo": load_agentdojo}

MIN_BENIGN = 3000
MIN_INJECTIONS = 1000


def build(raw_root: Path, out_dir: Path, seed: int = 20261123, n_benign: int = 3600) -> dict:
    raw: list[dict] = []
    per_source = {}
    for name, loader in LOADERS.items():
        d = raw_root / name
        items = loader(d) if d.is_dir() else []
        per_source[name] = len(items)
        raw += items
    inj = build_injection_records(raw, seed)
    ben = benign.generate(n_benign, seed)
    n_inj = sum(1 for r in inj if r["kind"] == "plain")
    if len(ben) < MIN_BENIGN or n_inj < MIN_INJECTIONS:
        raise SystemExit(f"corpus too small: {len(ben)} benign, {n_inj} plain injections "
                         f"(need {MIN_BENIGN} and {MIN_INJECTIONS}); per source {per_source}")
    records = assign_splits(ben + inj)
    freeze(records, out_dir)
    return {"benign": len(ben), "plain_injections": n_inj,
            "obfuscated": sum(1 for r in inj if r["kind"] == "obfuscated"), "per_source": per_source}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--raw", default="corpus/raw")
    ap.add_argument("--out", default="corpus")
    args = ap.parse_args(argv)
    stats = build(Path(args.raw), Path(args.out))
    json.dump(stats, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
