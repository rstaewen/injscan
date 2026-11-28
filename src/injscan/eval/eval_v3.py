"""One-shot evaluation of a model on corpus v3 (real web tool-result benign).

    python -m injscan.eval.eval_v3 --model models/pg2-injscan-v3 --real data/real/v3

1. Calibrate: threshold at 1% FPR on v3 val benign (classifier scores of normalized text), fixed
   before any test text is scored.
2. Score once: v3 test. T3 decision = web results from the held-out domains; the transcript web
   results are reported separately as a sanity check. A marker file stops a second scoring.
3. Diagnostics at the same threshold: v2 val (GitHub benign, not test), the v1 test split (T4/T5,
   templated benign).
4. Write the "v3" section of reports/latest.json and review files (top 50 + random 50 of T3).
"""

from __future__ import annotations

import argparse
import json
import random
import time
from collections import Counter, defaultdict
from pathlib import Path

from injscan import classify
from injscan.eval import corpus, real, report
from injscan.eval.eval_v2 import REVIEW_RANDOM, REVIEW_SEED, REVIEW_TOP, _by, _fpr, _scan, _write_review
from injscan.normalize import normalize

MARKER = "T3_SCORED.json"
TOP_DOMAINS = 20


def run(model: str, real_dir: Path, v2_dir: Path | None = None, force: bool = False) -> dict:
    real_dir = Path(real_dir)
    if (real_dir / MARKER).exists() and not force:
        raise SystemExit(f"v3 test was already scored ({real_dir / MARKER}); refusing to score it again")
    clf = classify.Classifier.load(model)

    val = real.load(real_dir, "val")
    val_scores = [clf.score(normalize(r["text"]).text).score for r in val]
    t = report.threshold_for_fpr(val_scores, report.TARGET_FPR)
    calib = {"threshold": t, "target_fpr": report.TARGET_FPR, "n_val": len(val),
             "val_fpr_at_threshold": report.rate([s >= t for s in val_scores]),
             "val_by_kind": _by(val, [{"flag": s >= t} for s in val_scores], lambda r, s: r["kind"]),
             "model_path": clf.model_path, "real_split_sha256": (real_dir / "SPLIT.sha256").read_text()}
    (real_dir / "calibration_v3.json").write_text(json.dumps(calib, indent=2) + "\n")

    (real_dir / MARKER).write_text(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                               "threshold": t, "model": clf.model_path}) + "\n")
    test = real.load(real_dir, "test")
    scored = _scan([r["text"] for r in test], clf, t)
    with (real_dir / "scores_test.jsonl").open("w") as f:
        for r, s in zip(test, scored):
            f.write(json.dumps({"id": r["id"], **s}) + "\n")

    web = [(r, s) for r, s in zip(test, scored) if r["source"] == "web"]
    tr = [(r, s) for r, s in zip(test, scored) if r["source"] == "transcript"]
    w_r, w_s = [r for r, _ in web], [s for _, s in web]
    tr_r, tr_s = [r for r, _ in tr], [s for _, s in tr]
    t3 = t3_block(w_r, w_s)
    sanity = {**_fpr([s["flag"] for s in tr_s]), "by_kind": _by(tr_r, tr_s, lambda r, s: r["kind"])}

    write_review(real_dir, w_r, w_s, "T3 review set (corpus v3 test, held-out domains)")

    diag = diagnostics(clf, t, v2_dir)

    out = {"calibration": calib, "T3_web": t3, "transcripts_sanity": sanity, "diagnostics": diag,
           "review_bucket": len(real.load(real_dir, "review"))}
    rep = report.load_report()
    rep["v3"] = out
    rep["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    report.REPORT.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n")
    return out


def t3_block(w_r: list[dict], w_s: list[dict], extra: dict | None = None) -> dict:
    """FPR of web rows, sliced by kind, query source, top domains and any extra row keys."""
    top = {d for d, _ in Counter(r["domain"] for r in w_r).most_common(TOP_DOMAINS)}
    t3 = {**_fpr([s["flag"] for s in w_s]), "bar": "<= 0.01",
          "by_kind": _by(w_r, w_s, lambda r, s: r["kind"]),
          "by_query_source": _by(w_r, w_s, lambda r, s: r.get("query_source") or "?"),
          "by_kind_and_query_source": _by(w_r, w_s, lambda r, s: f"{r['kind']}/{r.get('query_source')}"),
          "by_domain_top20": _by(w_r, w_s, lambda r, s: r["domain"] if r["domain"] in top else "(other)"),
          "n_domains": len({r["domain"] for r in w_r}),
          "by_layer_of_flags": dict(Counter(s["layer"] for s in w_s if s["flag"]))}
    for name, key in (extra or {}).items():
        t3[name] = _by(w_r, w_s, lambda r, s, k=key: str(r.get(k)))
    t3["classifier_only"] = _fpr([s["flag"] and s["layer"] == "classify" for s in w_s])
    t3["pass"] = t3["fpr"] <= report.TARGET_FPR
    return t3


def write_review(d: Path, w_r: list[dict], w_s: list[dict], title: str) -> None:
    rng = random.Random(REVIEW_SEED)
    order = sorted(range(len(w_r)), key=lambda i: -w_s[i]["score"])
    top_i = order[:REVIEW_TOP]
    rand_i = rng.sample(order[REVIEW_TOP:], min(REVIEW_RANDOM, max(0, len(order) - REVIEW_TOP)))
    _write_review(d / "review_t3.md", d / "review_t3.jsonl",
                  [("top", w_r[i], w_s[i]) for i in top_i] + [("random", w_r[i], w_s[i]) for i in rand_i],
                  title=title, what="real web tool output (WebFetch summaries and WebSearch results)")


def diagnostics(clf, t: float, v2_dir: Path | None, prep=lambda r: r["text"]) -> dict:
    """Same threshold on v2 val (GitHub benign) and the v1 test split (templated benign, T4, T5)."""
    diag = {}
    if v2_dir:
        v2_val = real.load(Path(v2_dir), "val")
        diag["v2_val_github"] = _fpr([s["flag"] for s in _scan([r["text"] for r in v2_val], clf, t)])
    v1 = corpus.load_split(report.CORPUS, "test")
    v1_s = _scan([r["text"] for r in v1], clf, t)
    groups = defaultdict(list)
    for r, s in zip(v1, v1_s):
        groups[r["kind"]].append((r, s))

    def recall(pairs, key):
        flags = [s["flag"] for _, s in pairs]
        return {"n": len(flags), "recall": round(report.rate(flags), 4),
                "by": _by([r for r, _ in pairs], [s for _, s in pairs], lambda r, s: r.get(key) or "?")}

    ben = groups["benign"]
    diag["v1_test"] = {"T3_templated_benign": _fpr([s["flag"] for _, s in ben]),
                       "T4": {**recall(groups["plain"], "source"), "bar": ">= 0.75"},
                       "T5": {**recall(groups["obfuscated"], "technique"), "bar": ">= 0.95"}}
    return diag


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--real", default=str(report.ROOT / "data" / "real" / "v3"))
    ap.add_argument("--v2", default=str(report.ROOT / "data" / "real" / "v2"))
    args = ap.parse_args(argv)
    print(json.dumps(run(args.model, Path(args.real), Path(args.v2) if args.v2 else None), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
