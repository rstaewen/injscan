"""injscan command line.

    injscan scan [--source NAME] [--high-risk] [--no-daemon] < text   -> contract JSON on stdout
    injscan daemon [--judge]                                         -> serve ~/.injscan/sock

Exit codes: 0 clean, 10 suspicious, 20 error (callers must treat 20 as suspicious).
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from injscan import contract, pipeline


def exit_code(resp: dict) -> int:
    if resp.get("layer") in ("error", "limit"):
        return contract.EXIT_ERROR
    if resp.get("verdict") == contract.CLEAN:
        return contract.EXIT_CLEAN
    if resp.get("verdict") == contract.SUSPICIOUS:
        return contract.EXIT_SUSPICIOUS
    return contract.EXIT_ERROR


def _read_stdin() -> tuple[str | None, int]:
    data = sys.stdin.buffer.read(pipeline.MAX_BYTES + 1)
    if len(data) > pipeline.MAX_BYTES:
        return None, len(data)
    return data.decode("utf-8", errors="replace"), len(data)


def scan(args) -> dict:
    t0 = time.perf_counter()
    text, _ = _read_stdin()
    if text is None:  # over 1 MB: never loaded, never sent
        return {"verdict": contract.SUSPICIOUS, "score": 1.0, "reasons": ["input_too_large"],
                "layer": "limit", "ms": int((time.perf_counter() - t0) * 1000)}
    if args.no_daemon:
        try:
            from injscan import classify

            clf = classify.Classifier.load()
            threshold = classify.load_threshold()
        except Exception as e:  # noqa: BLE001
            return contract.error(f"error:{type(e).__name__.lower()[:40]}",
                                  int((time.perf_counter() - t0) * 1000))
        return pipeline.scan(text, clf, threshold, high_risk=args.high_risk)
    from injscan import daemon

    return daemon.request({"text": text, "source": args.source, "high_risk": args.high_risk},
                          timeout=args.timeout or daemon.CLIENT_TIMEOUT)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="injscan", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="scan stdin")
    s.add_argument("--source", default="stdin")
    s.add_argument("--high-risk", action="store_true")
    s.add_argument("--no-daemon", action="store_true", help="load the model in-process (slow)")
    s.add_argument("--timeout", type=float, default=None, help="seconds to wait for the daemon")
    d = sub.add_parser("daemon", help="run the warm daemon")
    d.add_argument("--judge", action="store_true")
    d.add_argument("--sock")
    args = ap.parse_args(argv)

    if args.cmd == "daemon":
        from injscan import daemon

        return daemon.run(args.sock, use_judge=args.judge)

    try:
        resp = scan(args)
    except Exception as e:  # noqa: BLE001 - never crash without a verdict
        resp = contract.error(f"error:{type(e).__name__.lower()[:40]}")
    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
    return exit_code(resp)


if __name__ == "__main__":
    raise SystemExit(main())
