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
            "split_sha256": _split_sha(), "model": classify.MODEL_ID, "device": clf.device}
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("section", choices=["calibrate", "classify", "latency"])
    args = ap.parse_args(argv)
    clf = classify.Classifier.load()
    fn = {"calibrate": calibrate, "classify": classify_section, "latency": latency_section}[args.section]
    json.dump(fn(clf), sys.stdout, indent=2, default=str)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
