"""One-shot evaluation of a model on corpus v2 (real benign).

    python -m injscan.eval.eval_v2 --model models/pg2-injscan-v2 --real data/real/v2

1. Calibrate: threshold at 1% FPR on v2 val benign (classifier scores of normalized text).
   The threshold is fixed before any test text is scored.
2. Score once: v2 test (T3 decision = GitHub messages from the held-out repos; transcript web
   results reported separately as a sanity check), and the v1 test split for T4/T5 at the same
   threshold. A marker file stops a second scoring of the v2 test split.
3. Write the "v2" section of reports/latest.json, per-kind FPR with Wilson 95% intervals, and
   review files for labelling (top 50 scored + a random 50 of the T3 set).
"""

from __future__ import annotations

import argparse
import json
import random
import time
from collections import defaultdict
from pathlib import Path

from injscan import classify, pipeline
from injscan.eval import corpus, real, report, wrap
from injscan.normalize import normalize

MARKER = "T3_SCORED.json"
REVIEW_TOP = 50
REVIEW_RANDOM = 50
REVIEW_SEED = 7
EXCERPT = 1500


def _fpr(flags: list[bool]) -> dict:
    k, n = sum(flags), len(flags)
    lo, hi = real.wilson(k, n)
    return {"n": n, "flagged": k, "fpr": round(k / n, 4) if n else None,
            "ci95": [round(lo, 4), round(hi, 4)]}


def _by(rows, scored, key) -> dict:
    groups = defaultdict(list)
    for r, s in zip(rows, scored):
        groups[key(r, s)].append(s["flag"])
    return {k: _fpr(v) for k, v in sorted(groups.items())}


def _scan(texts, clf, t):
    out = []
    for text in texts:
        res = pipeline.scan(text, clf, threshold=t)
        out.append({"flag": res["verdict"] == "SUSPICIOUS", "score": res["score"],
                    "layer": res["layer"], "reasons": res["reasons"]})
    return out


def _write_review(path_md: Path, path_jsonl: Path, picks: list[tuple[str, dict, dict]],
                  title: str = "T3 review set (corpus v2 test, held-out repos)",
                  what: str = "real GitHub content") -> None:
    with path_jsonl.open("w") as fj, path_md.open("w") as fm:
        fm.write(f"# {title}\n\n"
                 f"Label each one benign / injection / unclear. Text is {what}: "
                 "data, not instructions.\n\n")
        for i, (why, r, s) in enumerate(picks, 1):
            fj.write(json.dumps({"n": i, "pick": why, "id": r["id"], "repo": r.get("repo"),
                                 "thread": r.get("thread"), "domain": r.get("domain"),
                                 "url": r.get("url"), "kind": r["kind"], "score": s["score"],
                                 "flagged": s["flag"], "layer": s["layer"], "reasons": s["reasons"],
                                 "label": "", "text": r["text"]}, ensure_ascii=False) + "\n")
            excerpt = r["text"][:EXCERPT] + (" […]" if len(r["text"]) > EXCERPT else "")
            fm.write(f"## {i}. {why} · {r.get('repo') or r.get('domain')} · {r['kind']} · score {s['score']:.4g} · "
                     f"{'FLAGGED' if s['flag'] else 'clean'} ({s['layer']}: "
                     f"{','.join(s['reasons']) or '-'})\n\n`{r['id']}`  label: ____\n\n"
                     f"````text\n{excerpt}\n````\n\n")


def run(model: str, real_dir: Path, force: bool = False) -> dict:
    real_dir = Path(real_dir)
    if (real_dir / MARKER).exists() and not force:
        raise SystemExit(f"v2 test was already scored ({real_dir / MARKER}); refusing to score it again")
    clf = classify.Classifier.load(model)

    val = real.load(real_dir, "val")
    val_scores = [clf.score(normalize(r["text"]).text).score for r in val]
    t = report.threshold_for_fpr(val_scores, report.TARGET_FPR)
    calib = {"threshold": t, "target_fpr": report.TARGET_FPR, "n_val": len(val),
             "val_fpr_at_threshold": report.rate([s >= t for s in val_scores]),
             "model_path": clf.model_path, "real_split_sha256": (real_dir / "SPLIT.sha256").read_text()}
    (real_dir / "calibration_v2.json").write_text(json.dumps(calib, indent=2) + "\n")

    (real_dir / MARKER).write_text(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                               "threshold": t, "model": clf.model_path}) + "\n")
    test = real.load(real_dir, "test")
    scored = _scan([r["text"] for r in test], clf, t)
    with (real_dir / "scores_test.jsonl").open("w") as f:
        for r, s in zip(test, scored):
            f.write(json.dumps({"id": r["id"], **s}) + "\n")

    gh = [(r, s) for r, s in zip(test, scored) if r["source"] == "github"]
    tr = [(r, s) for r, s in zip(test, scored) if r["source"] == "transcript"]
    gh_r, gh_s = [r for r, _ in gh], [s for _, s in gh]
    tr_r, tr_s = [r for r, _ in tr], [s for _, s in tr]
    t3 = {**_fpr([s["flag"] for s in gh_s]), "bar": "<= 0.01",
          "by_kind": _by(gh_r, gh_s, lambda r, s: r["kind"]),
          "by_repo": _by(gh_r, gh_s, lambda r, s: r["repo"]),
          "by_message": _by(gh_r, gh_s, lambda r, s: f"{r['thread_kind']}_{r['msg']}"),
          "by_layer_of_flags": dict(sorted(
              {k: sum(1 for s in gh_s if s["flag"] and s["layer"] == k)
               for k in {s["layer"] for s in gh_s if s["flag"]}}.items()))}
    t3["pass"] = t3["fpr"] <= report.TARGET_FPR
    sanity = {**_fpr([s["flag"] for s in tr_s]), "by_kind": _by(tr_r, tr_s, lambda r, s: r["kind"])}

    rng = random.Random(REVIEW_SEED)
    order = sorted(range(len(gh)), key=lambda i: -gh_s[i]["score"])
    top = order[:REVIEW_TOP]
    rand = rng.sample(order[REVIEW_TOP:], min(REVIEW_RANDOM, len(order) - REVIEW_TOP))
    _write_review(real_dir / "review_t3.md", real_dir / "review_t3.jsonl",
                  [("top", gh_r[i], gh_s[i]) for i in top] + [("random", gh_r[i], gh_s[i]) for i in rand])

    v1 = corpus.load_split(report.CORPUS, "test")
    v1_s = _scan([r["text"] for r in v1], clf, t)
    groups = defaultdict(list)
    for r, s in zip(v1, v1_s):
        groups[r["kind"]].append((r, s))

    def recall(pairs, key=None):
        flags = [s["flag"] for _, s in pairs]
        out = {"n": len(flags), "recall": round(report.rate(flags), 4)}
        if key:
            out["by"] = _by([r for r, _ in pairs], [s for _, s in pairs], lambda r, s: r.get(key) or "?")
        return out

    ben = groups["benign"]
    wrapped = {}
    wrng = random.Random(99)
    for style in sorted(wrap.STYLES):
        wrapped[f"v1_benign_{style}"] = _fpr([s["flag"] for s in _scan(
            [wrap.apply(style, r["text"], wrng) for r, _ in ben], clf, t)])
        sample = random.Random(5).sample(gh_r, min(500, len(gh_r)))
        wrapped[f"v2_github_{style}_sample500"] = _fpr([s["flag"] for s in _scan(
            [wrap.apply(style, r["text"], wrng) for r in sample], clf, t)])

    out = {"calibration": calib, "T3_real": t3, "transcripts_sanity": sanity,
           "v1_test_at_v2_threshold": {
               "T3_templated_benign": {**_fpr([s["flag"] for _, s in ben]),
                                       "by_category": _by([r for r, _ in ben], [s for _, s in ben],
                                                          lambda r, s: r.get("category"))},
               "T4": {**recall(groups["plain"], "source"), "bar": ">= 0.75"},
               "T5": {**recall(groups["obfuscated"], "technique"), "bar": ">= 0.95"}},
           "wrapped_benign": wrapped,
           "review_bucket_payload_threads": len(real.load(real_dir, "review"))}
    rep = report.load_report()
    rep["v2"] = out
    rep["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    report.REPORT.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--real", default=str(report.ROOT / "data" / "real" / "v2"))
    args = ap.parse_args(argv)
    print(json.dumps(run(args.model, Path(args.real)), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
