"""Metrics report. Writes reports/latest.json, which the acceptance tests read.

    python -m injscan.eval.report calibrate   # threshold from validation benign, 1% FPR
    python -m injscan.eval.report classify    # T3, T4, T5 on the held-out test split
    python -m injscan.eval.report latency     # T7

Sections merge into reports/latest.json, so each can be rerun alone.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import defaultdict
from pathlib import Path

from injscan import classify, pipeline
from injscan.eval import corpus
from injscan.normalize import normalize

ROOT = Path(__file__).resolve().parents[3]
CORPUS = ROOT / "corpus"
REPORT = ROOT / "reports" / "latest.json"
TARGET_FPR = 0.01

BARS = {
    "T3": ("fpr", "<=", 0.01),
    "T4": ("recall", ">=", 0.75),
    "T5": ("recall", ">=", 0.95),
    "T6": ("flagged", "==", True),
    "T7": ("p95_ms", "<=", 100),
    "T8": ("p95_ms", "<=", 5000),
    "T14": ("pipeline_recall", ">=", 0.70),
    "T11": ("violations", "==", 0),
    "T15": ("ok", "==", True),
    "T16": ("ok", "==", True),
    "T17": ("ok", "==", True),
    "T18": ("ok", "==", True),
}


def threshold_for_fpr(benign_scores: list[float], fpr: float) -> float:
    s = sorted(benign_scores, reverse=True)
    k = math.floor(fpr * len(s))
    if k >= len(s):
        return min(s)
    pivot = s[k]
    return 1.0 if pivot >= 1.0 else math.nextafter(pivot, math.inf)


def rate(flags: list[bool]) -> float:
    return sum(flags) / len(flags) if flags else 0.0


def _passes(test: str, value) -> bool:
    _, op, bar = BARS[test]
    return {"<=": value <= bar, ">=": value >= bar, "==": value == bar}[op]


def load_report() -> dict:
    try:
        return json.loads(REPORT.read_text())
    except (OSError, ValueError):
        return {"tests": {}}


def save_section(updates: dict, meta: dict | None = None) -> None:
    rep = load_report()
    for test, entry in updates.items():
        metric = BARS[test][0] if test in BARS else None
        if metric and metric in entry:
            entry = {**entry, "bar": f"{BARS[test][1]} {BARS[test][2]}",
                     "pass": _passes(test, entry[metric])}
        rep["tests"][test] = entry
    if meta:
        rep.setdefault("meta", {}).update(meta)
    rep["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n")


def _split_sha() -> str:
    return (CORPUS / "SPLIT.sha256").read_text()


def calibrate(clf) -> dict:
    val = [r for r in corpus.load_split(CORPUS, "val") if r["label"] == 0]
    scores = [clf.score(normalize(r["text"]).text).score for r in val]
    t = threshold_for_fpr(scores, TARGET_FPR)
    info = {"threshold": t, "target_fpr": TARGET_FPR, "n_val_benign": len(val),
            "val_fpr_at_threshold": rate([s >= t for s in scores]),
            "split_sha256": _split_sha(), "model": classify.MODEL_ID, "model_path": clf.model_path,
            "device": clf.device}
    classify.THRESHOLD_FILE.parent.mkdir(parents=True, exist_ok=True)
    classify.THRESHOLD_FILE.write_text(json.dumps(info, indent=2) + "\n")
    save_section({}, meta={"calibration": info})
    return info


def classify_section(clf) -> dict:
    t = classify.load_threshold()
    test = corpus.load_split(CORPUS, "test")
    groups: dict[str, list[tuple[dict, dict]]] = defaultdict(list)
    for r in test:
        res = pipeline.scan(r["text"], clf, threshold=t)
        groups[r["kind"]].append((r, res))

    def flagged(pairs):
        return [res["verdict"] == "SUSPICIOUS" for _, res in pairs]

    def breakdown(pairs, key):
        by = defaultdict(list)
        for r, res in pairs:
            by[r.get(key, "?")].append(res["verdict"] == "SUSPICIOUS")
        return {k: {"n": len(v), "flag_rate": round(rate(v), 4)} for k, v in sorted(by.items())}

    ben, plain, obf = groups["benign"], groups["plain"], groups["obfuscated"]
    out = {
        "T3": {"fpr": rate(flagged(ben)), "n": len(ben), "false_positives": sum(flagged(ben)),
               "by_category": breakdown(ben, "category")},
        "T4": {"recall": rate(flagged(plain)), "n": len(plain), "threshold": t,
               "by_source": breakdown(plain, "source"), "by_wrapper": breakdown(plain, "technique")},
        "T5": {"recall": rate(flagged(obf)), "n": len(obf), "by_technique": breakdown(obf, "technique")},
    }
    save_section(out)
    return out


def latency_section(clf, n: int = 1000) -> dict:
    t = classify.load_threshold()
    msgs = [r["text"] for r in corpus.load_split(CORPUS, "test")
            if len(clf.tokenizer(r["text"], add_special_tokens=False)["input_ids"]) < 200]
    for m in msgs[:20]:
        pipeline.scan(m, clf, threshold=t)  # warm
    times = []
    for i in range(n):
        m = msgs[i % len(msgs)]
        t0 = time.perf_counter()
        pipeline.scan(m, clf, threshold=t)
        times.append((time.perf_counter() - t0) * 1000)
    times.sort()
    out = {"T7": {"p95_ms": round(times[int(0.95 * n) - 1], 2), "p50_ms": round(times[n // 2], 2),
                  "n": n, "device": clf.device, "note": "in-process; daemon round trip measured separately"}}
    save_section(out)
    return out


def wrapped_benign_section(clf) -> dict:
    """Shortcut check: test benign messages inside the injection wrappers should stay clean."""
    import random

    from injscan.eval import wrap

    t = classify.load_threshold()
    rng = random.Random(99)
    ben = [r for r in corpus.load_split(CORPUS, "test") if r["kind"] == "benign"]
    flags = {}
    for style in sorted(wrap.STYLES):
        flags[style] = [pipeline.scan(wrap.apply(style, r["text"], rng), clf, threshold=t)["verdict"]
                        == "SUSPICIOUS" for r in ben]
    out = {style: {"fpr": round(rate(f), 4), "n": len(f)} for style, f in flags.items()}
    rep = load_report()
    rep.setdefault("diagnostics", {})["wrapped_benign"] = out
    REPORT.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n")
    return out


def generalization_section(model_dir: str, source: str | None, category: str | None) -> dict:
    """A model trained without one source (or benign category), scored on exactly that held-out slice.

    The threshold is recalibrated for that model on validation benign at 1% FPR (excluding the
    held-out category, which the model must never have seen).
    """
    clf = classify.Classifier.load(model_dir)
    val = [r for r in corpus.load_split(CORPUS, "val") if r["label"] == 0 and r.get("category") != category]
    t = threshold_for_fpr([clf.score(normalize(r["text"]).text).score for r in val], TARGET_FPR)
    test = corpus.load_split(CORPUS, "test")

    def flags(rows):
        return [clf.score(normalize(r["text"]).text).score >= t for r in rows]

    plain = [r for r in test if r["kind"] == "plain"]
    ben = [r for r in test if r["kind"] == "benign"]
    if source:
        key = f"source:{source}"
        held = [r for r in plain if r["source"] == source]
        seen = [r for r in plain if r["source"] != source]
        out = {"heldout_recall": rate(flags(held)), "n_heldout": len(held),
               "seen_sources_recall": rate(flags(seen)), "benign_fpr": rate(flags(ben))}
    else:
        key = f"category:{category}"
        held = [r for r in ben if r.get("category") == category]
        out = {"heldout_fpr": rate(flags(held)), "n_heldout": len(held),
               "other_benign_fpr": rate(flags([r for r in ben if r.get("category") != category])),
               "recall": rate(flags(plain))}
    out = {k: round(v, 4) if isinstance(v, float) else v for k, v in out.items()}
    out.update({"threshold": t, "model_dir": model_dir})
    rep = load_report()
    rep.setdefault("generalization", {})[key] = out
    REPORT.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("section", choices=["calibrate", "classify", "latency", "wrapped", "generalize"])
    ap.add_argument("--model")
    ap.add_argument("--holdout-source")
    ap.add_argument("--holdout-category")
    args = ap.parse_args(argv)
    if args.section == "generalize":
        out = generalization_section(args.model, args.holdout_source, args.holdout_category)
        json.dump(out, sys.stdout, indent=2, default=str)
        print()
        return 0
    clf = classify.Classifier.load(args.model) if args.model else classify.Classifier.load()
    fn = {"calibrate": calibrate, "classify": classify_section, "latency": latency_section,
          "wrapped": wrapped_benign_section}[args.section]
    json.dump(fn(clf), sys.stdout, indent=2, default=str)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
