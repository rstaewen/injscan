"""One-shot evaluation on corpus v4 (fresh held-out web test set), with harness trailers stripped.

    python -m injscan.eval.eval_v4 --model models/pg2-injscan-v3 --val data/real/v3b --test data/real/v4
    python -m injscan.eval.eval_v4 --model models/pg2-injscan-v3 --test data/real/v5 --name v5
    python -m injscan.eval.eval_v4 --model models/pg2-injscan-v3 --test data/real/v6 --name v6 \
        --cal-extra data/real/v4 --cal-extra data/real/v5

v7 (calibrated below the bar, approved): ... --test data/real/v7 --name v7 --target-fpr 0.005 \
        --cal-extra data/real/v4 --cal-extra data/real/v5 --cal-extra data/real/v6

--target-fpr sets the val FPR the threshold aims for; it may be below the T3 bar, never above it.
--cal-extra adds the web rows of an already-scored test set to calibration (its transcript rows,
scored in every set, are left out).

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


def calibration_rows(val_dir: Path, cal_extra: list[Path]) -> tuple[list[dict], dict]:
    """v3b val, plus the web rows of each already-scored test set in cal_extra."""
    parts = {str(val_dir): real.load(val_dir, "val")}
    for d in cal_extra:
        parts[str(d)] = [r for r in real.load(d, "test") if r["source"] == "web"]
    return [r for rs in parts.values() for r in rs], parts


def run(model: str, val_dir: Path, test_dir: Path, v2_dir: Path | None = None, force: bool = False,
        name: str = "v4", cal_extra: list[Path] = (), target_fpr: float = report.TARGET_FPR) -> dict:
    if not 0 < target_fpr <= report.TARGET_FPR:
        raise SystemExit(f"calibration target must be in (0, {report.TARGET_FPR}]; the T3 bar is not loosened")
    val_dir, test_dir = Path(val_dir), Path(test_dir)
    cal_extra = [Path(d) for d in cal_extra]
    if test_dir in cal_extra:
        raise SystemExit("the test set cannot also be a calibration set")
    if (test_dir / MARKER).exists() and not force:
        raise SystemExit(f"{name} test was already scored ({test_dir / MARKER}); refusing to score it again")
    clf = classify.Classifier.load(model)

    val, parts = calibration_rows(val_dir, cal_extra)
    val_scores = [clf.score(normalize(_text(r)).text).score for r in val]
    t = report.threshold_for_fpr(val_scores, target_fpr)
    calib = {"threshold": t, "target_fpr": target_fpr, "t3_bar": report.TARGET_FPR, "n_val": len(val), "stripped": True,
             "val_fpr_at_threshold": report.rate([s >= t for s in val_scores]),
             "val_by_kind": _by(val, [{"flag": s >= t} for s in val_scores], lambda r, s: r["kind"]),
             "n_val_trailers_stripped": sum(_text(r) != r["text"] for r in val),
             "n_by_source": {k: len(v) for k, v in parts.items()},
             "split_sha256": {k: (Path(k) / "SPLIT.sha256").read_text() for k in parts},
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
    slices = {"by_in_earlier_test_domain": "in_earlier_test", "by_links_seen_domain": "links_seen_domain"}
    if any("in_calibration" in r for r in w_r):
        slices["by_calibration_domain"] = "in_calibration"
    t3 = t3_block(w_r, w_s, slices)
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
    ap.add_argument("--cal-extra", action="append", default=[],
                    help="already-scored test set whose web rows join calibration (repeatable)")
    ap.add_argument("--target-fpr", type=float, default=report.TARGET_FPR,
                    help="val FPR the threshold is set for; at most the T3 bar (default: the bar)")
    args = ap.parse_args(argv)
    print(json.dumps(run(args.model, Path(args.val), Path(args.test), Path(args.v2) if args.v2 else None,
                         name=args.name, cal_extra=[Path(d) for d in args.cal_extra],
                         target_fpr=args.target_fpr), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
