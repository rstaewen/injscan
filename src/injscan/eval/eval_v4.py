"""One-shot evaluation on corpus v4 (fresh held-out web test set), with harness trailers stripped.

    python -m injscan.eval.eval_v4 --model models/pg2-injscan-v3 --val data/real/v3b --test data/real/v4
    python -m injscan.eval.eval_v4 --model models/pg2-injscan-v3 --test data/real/v5 --name v5

1. Calibrate: threshold at 1% FPR on v3b val benign, after harness.strip (the WebSearch trailer the
   hook does not see). v3b val was never trained on. Fixed before any v4 text is scored.
2. Score once: v4 test, stripped the same way. T3 decision = web rows. The transcript web results
   are a sanity check only (they were scored before, in v2 and v3). A marker file in the v4 dir
   stops a second scoring.
3. Diagnostics at the new threshold: v2 val (GitHub benign) and the v1 test split (templated
   benign, T4, T5), because the threshold moves.
4. Write the "v4" section of reports/latest.json and the review files (top 50 + random 50).
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from injscan import classify, harness
from injscan.eval import real, report
from injscan.eval.eval_v2 import _by, _fpr, _scan
from injscan.eval.eval_v3 import diagnostics, t3_block, write_review
from injscan.normalize import normalize

MARKER = "T3_SCORED.json"


def _text(r: dict) -> str:
    return harness.strip(r["kind"], r["text"])


def run(model: str, val_dir: Path, test_dir: Path, v2_dir: Path | None = None, force: bool = False,
        name: str = "v4") -> dict:
    val_dir, test_dir = Path(val_dir), Path(test_dir)
    if (test_dir / MARKER).exists() and not force:
        raise SystemExit(f"{name} test was already scored ({test_dir / MARKER}); refusing to score it again")
    clf = classify.Classifier.load(model)

    val = real.load(val_dir, "val")
    val_scores = [clf.score(normalize(_text(r)).text).score for r in val]
    t = report.threshold_for_fpr(val_scores, report.TARGET_FPR)
    calib = {"threshold": t, "target_fpr": report.TARGET_FPR, "n_val": len(val), "stripped": True,
             "val_fpr_at_threshold": report.rate([s >= t for s in val_scores]),
             "val_by_kind": _by(val, [{"flag": s >= t} for s in val_scores], lambda r, s: r["kind"]),
             "n_val_trailers_stripped": sum(_text(r) != r["text"] for r in val),
             "model_path": clf.model_path, "val_split_sha256": (val_dir / "SPLIT.sha256").read_text()}
    (test_dir / f"calibration_{name}.json").write_text(json.dumps(calib, indent=2) + "\n")

    (test_dir / MARKER).write_text(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                               "threshold": t, "model": clf.model_path}) + "\n")
    test = real.load(test_dir, "test")
    scored = _scan([_text(r) for r in test], clf, t)
    with (test_dir / "scores_test.jsonl").open("w") as f:
        for r, s in zip(test, scored):
            f.write(json.dumps({"id": r["id"], **s}) + "\n")

    web = [(r, s) for r, s in zip(test, scored) if r["source"] == "web"]
    tr = [(r, s) for r, s in zip(test, scored) if r["source"] == "transcript"]
    w_r, w_s = [r for r, _ in web], [s for _, s in web]
    tr_r, tr_s = [r for r, _ in tr], [s for _, s in tr]
    t3 = t3_block(w_r, w_s, {"by_in_earlier_test_domain": "in_earlier_test",
                             "by_links_seen_domain": "links_seen_domain"})
    t3["n_trailers_stripped"] = sum(_text(r) != r["text"] for r in w_r)
    sanity = {**_fpr([s["flag"] for s in tr_s]), "by_kind": _by(tr_r, tr_s, lambda r, s: r["kind"]),
              "note": "scored before in v2 and v3; not part of the T3 decision"}

    write_review(test_dir, w_r, w_s, f"T3 review set (corpus {name}, fresh held-out web test)")
    diag = diagnostics(clf, t, v2_dir)

    out = {"calibration": calib, "T3_web": t3, "transcripts_sanity": sanity, "diagnostics": diag,
           "review_bucket": len(real.load(test_dir, "review"))}
    rep = report.load_report()
    rep[name] = out
    rep["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    report.REPORT.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--val", default=str(report.ROOT / "data" / "real" / "v3b"))
    ap.add_argument("--test", default=str(report.ROOT / "data" / "real" / "v4"))
    ap.add_argument("--v2", default=str(report.ROOT / "data" / "real" / "v2"))
    ap.add_argument("--name", default="v4", help="report key and calibration file suffix")
    args = ap.parse_args(argv)
    print(json.dumps(run(args.model, Path(args.val), Path(args.test), Path(args.v2) if args.v2 else None,
                         name=args.name), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
