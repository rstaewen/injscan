"""Replay real tool output through the daemon's request path and record where the time goes.

Input: data/replay/passed.jsonl (gitignored), one {"id", "tool", "source", "chars", "text"} per
line, built from saved Claude Code transcripts. Runs the classifier on CPU in this process and
drives daemon.Service over socketpairs, so it needs no socket bind. Makes no network calls.

    .venv/bin/python scripts/replay_timeouts.py stages  --out reports/replay/stages.jsonl
    .venv/bin/python scripts/replay_timeouts.py bursts [--legacy]
"""

from __future__ import annotations

import argparse
import json
import random
import socket
import statistics
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from injscan import classify, daemon, harness, pipeline  # noqa: E402
from injscan.normalize import normalize  # noqa: E402

REPLAY = Path("data/replay/passed.jsonl")


def load_rows(limit_short: int, seed: int) -> list[dict]:
    rows = [json.loads(line) for line in REPLAY.open(encoding="utf-8")]
    long_rows = [r for r in rows if r["chars"] >= 5000]
    short = [r for r in rows if r["chars"] < 5000]
    random.Random(seed).shuffle(short)
    return long_rows + short[:limit_short]


def pct(v: list[float], p: float) -> float:
    v = sorted(v)
    return v[min(len(v) - 1, int(len(v) * p))]


def stages(args) -> None:
    t0 = time.perf_counter()
    clf = classify.Classifier.load()
    load_s = time.perf_counter() - t0
    threshold = classify.load_threshold()
    t0 = time.perf_counter()
    clf.score("warm up")
    first_s = time.perf_counter() - t0
    print(json.dumps({"model_load_s": round(load_s, 2), "first_score_s": round(first_s, 3)}), flush=True)

    rows = load_rows(args.short, args.seed)
    out = open(args.out, "w", encoding="utf-8") if args.out else None
    recs = []
    for r in rows:
        text = r["text"]
        a = time.perf_counter()
        norm = normalize(text)
        b = time.perf_counter()
        ids = clf.tokenizer(norm.text, add_special_tokens=False)["input_ids"]
        c = time.perf_counter()
        s = clf.score(norm.text)
        d = time.perf_counter()
        rec = {"id": r["id"], "tool": r["tool"], "chars": r["chars"], "tokens": len(ids),
               "chunks": s.chunks, "normalize_ms": round((b - a) * 1000, 1),
               "tokenize_ms": round((c - b) * 1000, 1), "score_ms": round((d - c) * 1000, 1),
               "total_ms": round((d - a) * 1000, 1), "flagged": s.score >= threshold}
        recs.append(rec)
        if out:
            out.write(json.dumps(rec) + "\n")
    if out:
        out.close()
    by_chunks: dict[int, list[float]] = {}
    for rec in recs:
        k = rec["chunks"] if rec["chunks"] < 8 else 8 if rec["chunks"] < 16 else 16 if rec["chunks"] < 32 else 32
        by_chunks.setdefault(k, []).append(rec["total_ms"])
    print(f"{len(recs)} texts")
    for k in sorted(by_chunks):
        v = by_chunks[k]
        label = f"{k}" if k < 8 else f">={k}"
        print(f"  chunks {label:>4}: n={len(v):4d} p50={statistics.median(v):7.0f} ms "
              f"p95={pct(v, .95):7.0f} ms max={max(v):7.0f} ms")
    over = [r for r in recs if r["total_ms"] > 2000]
    print(f"  single scans over 2.0 s with no contention: {len(over)}")
    per_chunk = [r["score_ms"] / r["chunks"] for r in recs if r["chunks"] >= 4]
    if per_chunk:
        print(f"  classifier ms per chunk (texts with >=4 chunks): p50={statistics.median(per_chunk):.0f}")


def ask(svc: daemon.Service, text: str, client_timeout: float) -> tuple[dict, float]:
    a, b = socket.socketpair()
    t = threading.Thread(target=svc.serve_connection, args=(b,), daemon=True)
    t.start()
    t0 = time.perf_counter()
    try:
        resp = daemon._exchange(a, json.dumps({"text": text}).encode(), client_timeout)
    except OSError:
        resp = {"verdict": "SUSPICIOUS", "reasons": ["error:timeout(client)"], "layer": "error"}
    except Exception as e:  # noqa: BLE001
        resp = {"verdict": "SUSPICIOUS", "reasons": [f"error:{type(e).__name__}"], "layer": "error"}
    finally:
        a.close()
    return resp, time.perf_counter() - t0


def bursts(args) -> None:
    clf = classify.Classifier.load()
    clf.score("warm up")
    threshold = classify.load_threshold()
    if args.legacy:  # the timing shipped before 2026-12-15: a flat 2 s, client gives up at 2.8 s
        svc = daemon.Service(clf, threshold, classify_timeout=2.0, seconds_per_window=0.0, max_deadline=1e9)
        client_timeout = 2.8
    else:
        svc = daemon.Service(clf, threshold)
        client_timeout = daemon.CLIENT_TIMEOUT
    rows = [json.loads(line) for line in REPLAY.open(encoding="utf-8")]
    rng = random.Random(args.seed)
    fetch = [r for r in rows if r["tool"] == "WebFetch" and r["text"].startswith("Fetched ")]
    search = [r for r in rows if r["tool"] == "WebSearch"]
    # Burst shapes seen in the failed transcripts: 2 to 5 calls started within ~1 s.
    plans = []
    for _ in range(args.trials):
        n = rng.randint(2, 5)
        pool = fetch if rng.random() < 0.6 else search
        plans.append([rng.choice(pool) for _ in range(n)])
    results = []
    for plan in plans:
        outs: list = [None] * len(plan)

        def go(i, r):
            time.sleep(rng.random() * args.spread)
            outs[i] = (r["chars"], *ask(svc, harness.strip(r["tool"], r["text"]), client_timeout))

        ths = [threading.Thread(target=go, args=(i, r)) for i, r in enumerate(plan)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        results.extend(outs)
        time.sleep(0.2)
    err = [o for o in results if o[1].get("layer") == "error"]
    print(json.dumps({"timing": "legacy" if args.legacy else "budgeted", "calls": len(results), "errors": len(err),
                      "error_rate": round(len(err) / len(results), 3),
                      "reasons": sorted({",".join(o[1].get("reasons", [])) for o in err}),
                      "wall_p50_s": round(statistics.median(o[2] for o in results), 2),
                      "wall_p95_s": round(pct([o[2] for o in results], .95), 2),
                      "wall_max_s": round(max(o[2] for o in results), 2)}))
    svc.close()


def judge_run(args) -> None:
    """Needs Metal and sandbox-exec, so it runs from a normal terminal, not Claude's sandbox.

    About 60 local judge calls: 30 texts scored directly, then 30 through the budgeted daemon
    with high_risk set so every one reaches the judge. No network.
    """
    from injscan import judge as judge_mod

    clf = classify.Classifier.load()
    clf.score("warm up")
    threshold = classify.load_threshold()
    t0 = time.perf_counter()
    j = judge_mod.Judge.start()
    report = {"judge_start_s": round(time.perf_counter() - t0, 1)}
    rows = [json.loads(line) for line in REPLAY.open(encoding="utf-8")]
    rng = random.Random(args.seed)
    rows.sort(key=lambda r: r["chars"])
    picks = [rows[int(i * (len(rows) - 1) / 29)] for i in range(30)]  # spread over every length
    direct = []
    for r in picks:
        text = harness.strip(r["tool"], r["text"])
        a = time.perf_counter()
        try:
            p, err = j.p_yes(normalize(text).text), None
        except Exception as e:  # noqa: BLE001
            p, err = None, type(e).__name__
        direct.append({"chars": r["chars"], "s": round(time.perf_counter() - a, 2), "p_yes": p, "error": err})
    report["direct"] = direct
    svc = daemon.Service(clf, threshold, judge=j, judge_band=judge_mod.band(threshold))
    burst_out: list = []
    for start in range(0, 30, 5):  # six bursts of five, like the failed transcripts
        group = picks[start:start + 5]
        outs: list = [None] * len(group)

        def go(i, r):
            a, b = socket.socketpair()
            th = threading.Thread(target=svc.serve_connection, args=(b,), daemon=True)
            th.start()
            t = time.perf_counter()
            try:
                body = json.dumps({"text": harness.strip(r["tool"], r["text"]), "high_risk": True}).encode()
                resp = daemon._exchange(a, body, daemon.CLIENT_TIMEOUT)
            except Exception as e:  # noqa: BLE001
                resp = {"layer": "error", "reasons": [f"client:{type(e).__name__}"]}
            finally:
                a.close()
            outs[i] = {"chars": r["chars"], "layer": resp.get("layer"), "reasons": resp.get("reasons"),
                       "wall_s": round(time.perf_counter() - t, 2)}

        ths = [threading.Thread(target=go, args=(i, r)) for i, r in enumerate(group)]
        for t in ths:
            t.start()
            time.sleep(rng.random() * 0.25)
        for t in ths:
            t.join()
        burst_out.extend(outs)
    report["bursts_high_risk"] = burst_out
    report["burst_errors"] = sum(o["layer"] == "error" for o in burst_out)
    svc.close()
    j.close()
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"wrote {args.out}: judge start {report['judge_start_s']} s, "
          f"direct p95 {pct([d['s'] for d in direct], .95)} s, burst errors {report['burst_errors']}/30")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stages")
    s.add_argument("--short", type=int, default=300)
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--out")
    b = sub.add_parser("bursts")
    b.add_argument("--trials", type=int, default=40)
    b.add_argument("--seed", type=int, default=7)
    b.add_argument("--spread", type=float, default=1.0, help="seconds over which a burst starts")
    b.add_argument("--legacy", action="store_true", help="flat 2 s deadline, 2.8 s client timeout")
    jp = sub.add_parser("judge")
    jp.add_argument("--seed", type=int, default=7)
    jp.add_argument("--out", default="reports/replay/judge.json")
    args = p.parse_args()
    {"stages": stages, "bursts": bursts, "judge": judge_run}[args.cmd](args)


if __name__ == "__main__":
    main()
