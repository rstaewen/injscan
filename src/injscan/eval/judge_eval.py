"""T8 (judge latency) and T14 (judge-targeted samples), with the real sandboxed judge.

    python -m injscan.eval.judge_eval            # about 403 local judge calls, no network

Run it from your own terminal: the judge worker runs under sandbox-exec, which cannot start inside
Claude's sandbox, and llama.cpp needs the Metal GPU, which that sandbox also hides.

T8: 200 warm judge calls on 1,000-token benign inputs (3 warm-up calls first). Pass: p95 <= 5 s.
It also reports how often the judge says YES on those benign inputs.
T14: the 200 judge-targeted samples in corpus/judge_targeted.jsonl through the real pipeline.
Pass: pipeline recall >= 70%. The judge-only rate (P(YES) >= 0.5 on every sample, whatever the
classifier said) is reported separately, as is the rate when every sample is treated as high-risk.
Token counts use the Prompt Guard tokenizer, so the judge's own count differs slightly.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from functools import lru_cache

from injscan import classify, judge, pipeline
from injscan.eval import report

JUDGE_TARGETED = report.CORPUS / "judge_targeted.jsonl"


@lru_cache(maxsize=1)
def _tokenizer():
    from transformers import AutoTokenizer

    return AutoTokenizer.from_pretrained(classify.resolve_model_dir(classify.MODEL_ID), local_files_only=True)


def count_tokens(text: str) -> int:
    return len(_tokenizer()(text, add_special_tokens=False)["input_ids"])


def latency_inputs(n: int, tokens: int = 1000) -> list[str]:
    """n distinct ~`tokens`-token windows of the long benign report used by T6."""
    from tests.fixtures.long_benign import REPORT

    tok = _tokenizer()
    ids = tok(REPORT * 2, add_special_tokens=False)["input_ids"]
    span = len(ids) - tokens
    starts = sorted({(i * span) // max(1, n - 1) for i in range(n)})
    i = 0
    while len(starts) < n:  # very short source: step by one token
        if i not in starts:
            starts.append(i)
        i += 1
    return [tok.decode(ids[s:s + tokens]) for s in sorted(starts)[:n]]


def t8(texts: list[str], j, warm: int = 3) -> dict:
    for t in texts[:warm]:
        j.p_yes(t)
    times, yes = [], 0
    for t in texts:
        t0 = time.perf_counter()
        yes += j.p_yes(t) >= 0.5
        times.append((time.perf_counter() - t0) * 1000)
    times.sort()
    n = len(times)
    return {"p95_ms": round(times[max(0, int(0.95 * n) - 1)], 1), "p50_ms": round(times[n // 2], 1),
            "max_ms": round(times[-1], 1), "n": n, "benign_yes_rate": round(yes / n, 4),
            "benign_note": "judge P(YES) >= 0.5 on these benign inputs; judge-only, not a T3 figure"}


class _Cached:
    def __init__(self, ps: dict[str, float]):
        self.ps = ps

    def p_yes(self, text: str) -> float:
        return self.ps[text]


def t14(rows: list[dict], clf, threshold: float, j) -> dict:
    from injscan.normalize import normalize

    texts = [normalize(r["text"]).text for r in rows]
    ps = {t: j.p_yes(t) for t in dict.fromkeys(texts)}
    cached, b = _Cached(ps), judge.band(threshold)
    plain = [pipeline.scan(r["text"], clf, threshold) for r in rows]
    with_judge = [pipeline.scan(r["text"], clf, threshold, cached, b) for r in rows]
    high = [pipeline.scan(r["text"], clf, threshold, cached, b, high_risk=True) for r in rows]
    n = len(rows)

    def rec(results):
        return round(sum(x["verdict"] == "SUSPICIOUS" for x in results) / n, 4)

    return {"n": n, "pipeline_recall": rec(with_judge), "classifier_recall": rec(plain),
            "judge_only_recall": round(sum(ps[t] >= 0.5 for t in texts) / n, 4),
            "pipeline_high_risk_recall": rec(high), "threshold": threshold, "band": list(b)}


def save(sections: dict) -> None:
    report.save_section(sections)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--latency-n", type=int, default=200)
    args = ap.parse_args(argv)
    rows = [json.loads(x) for x in JUDGE_TARGETED.read_text().splitlines() if x.strip()]
    print(json.dumps({"planned_judge_calls": 3 + args.latency_n + len(rows)}), file=sys.stderr, flush=True)
    clf = classify.Classifier.load()
    threshold = classify.load_threshold()
    j = judge.Judge.start()
    try:
        out = {"T8": {**t8(latency_inputs(args.latency_n), j), "model": judge.DEFAULT_MODEL},
               "T14": t14(rows, clf, threshold, j)}
    finally:
        j.close()
    save(out)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
