"""Warm daemon on a Unix socket (default ~/.injscan/sock, mode 0600). No TCP listener.

Protocol: one JSON object per line in, one contract JSON object per line out, one request per
connection. Request: {"text": str, "source": str?, "high_risk": bool?}. The model runs on a single
worker thread. Each request waits for its own budget (2 s plus 0.3 s per classifier window, plus
8 s when the judge runs) on top of the budgets queued ahead of it, up to 20 s in all. A timeout, a
stalled worker, a malformed request or any other error returns SUSPICIOUS.
"""

from __future__ import annotations

import concurrent.futures as cf
import errno
import json
import os
import signal
import socket
import socketserver
import stat
import sys
import threading
import time
from pathlib import Path

from injscan import contract, pipeline

DEFAULT_SOCK = str(Path.home() / ".injscan" / "sock")
SUN_PATH_MAX = 103  # macOS sockaddr_un.sun_path is 104 bytes, including the trailing NUL
MAX_REQUEST_BYTES = int(pipeline.MAX_BYTES * 1.5)


class AlreadyRunning(RuntimeError):
    pass


class UnsafeSocketDir(RuntimeError):
    pass


def sock_path() -> str:
    return os.environ.get("INJSCAN_SOCK", DEFAULT_SOCK)


def _prepare_dir(path: str) -> None:
    d = os.path.dirname(path)
    if not os.path.isdir(d):
        os.makedirs(d, mode=0o700, exist_ok=True)
        os.chmod(d, 0o700)
    st = os.stat(d)
    if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077:
        raise UnsafeSocketDir(f"{d} must be owned by you with mode 0700")


def _clear_stale(path: str) -> None:
    if not os.path.exists(path):
        return
    if not stat.S_ISSOCK(os.lstat(path).st_mode):
        raise UnsafeSocketDir(f"{path} exists and is not a socket")
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(0.5)
    try:
        probe.connect(path)
    except OSError:
        os.unlink(path)  # nobody listening: stale
        return
    finally:
        probe.close()
    raise AlreadyRunning(f"a daemon is already serving {path}")


# The classifier reads 510-token windows that step by 446 tokens and costs about 130 ms per window
# on the Mac Studio's CPU. 2.8 characters per token is the 1st percentile on real web results, so
# the estimate rarely runs short; a budget of 0.3 s per window leaves room for a slower machine.
CHARS_PER_TOKEN = 2.8
WINDOW_STRIDE = 446
SECONDS_PER_WINDOW = 0.3
# Claude Code stops a hook at 30 s and the output then reaches the agent unscanned, so every wait
# on the hook's path stays below that: MAX_DEADLINE here, hook.HOOK_BUDGET in the hook.
MAX_DEADLINE = 20.0


def estimated_windows(text: str) -> int:
    tokens = len(text) / CHARS_PER_TOKEN
    return max(1, -(-int(tokens) // WINDOW_STRIDE))


class Service:
    """Request handling, separate from the listener so it can be tested over a socketpair.

    One model thread serves every request in turn. A request's deadline is its own budget plus the
    budgets of the requests already waiting or running, so a burst of fetches waits its turn
    instead of timing out behind the first. A text whose own budget is over `max_deadline` is
    refused at once as SUSPICIOUS with `too_long_to_scan`.
    """

    def __init__(self, clf, threshold: float, judge=None, judge_band=None,
                 classify_timeout: float = 2.0, judge_timeout: float = 8.0,
                 seconds_per_window: float = SECONDS_PER_WINDOW, max_deadline: float = MAX_DEADLINE):
        self.clf, self.threshold, self.judge, self.judge_band = clf, threshold, judge, judge_band
        self.classify_timeout, self.judge_timeout = classify_timeout, judge_timeout
        self.seconds_per_window, self.max_deadline = seconds_per_window, max_deadline
        self.worker = cf.ThreadPoolExecutor(max_workers=1, thread_name_prefix="injscan-model")
        self._lock = threading.Lock()
        self._queued = 0.0  # summed budgets of requests submitted and not yet answered

    def classify_budget(self, text: str) -> float:
        return self.classify_timeout + self.seconds_per_window * estimated_windows(text)

    def budget(self, text: str) -> float:
        # The judge reads at most 3,000 tokens whatever the length, so its share is flat.
        return self.classify_budget(text) + (self.judge_timeout if self.judge is not None else 0.0)

    def handle_request_obj(self, req: dict, t0: float) -> dict:
        if not isinstance(req, dict) or not isinstance(req.get("text"), str):
            raise ValueError("request needs a text string")
        high_risk = bool(req.get("high_risk"))
        own = self.budget(req["text"])
        # Most texts never reach the judge, so only the classifier's share decides what is too long.
        if self.classify_budget(req["text"]) > self.max_deadline:
            return {"verdict": contract.SUSPICIOUS, "score": 1.0, "reasons": ["too_long_to_scan"],
                    "layer": "limit", "ms": int((time.perf_counter() - t0) * 1000)}
        with self._lock:
            deadline = min(self.max_deadline, self._queued + own)
            self._queued += own
            fut = self.worker.submit(pipeline.scan, req["text"], self.clf, self.threshold, self.judge,
                                     self.judge_band, high_risk)
        try:
            resp = fut.result(timeout=deadline)
        except cf.TimeoutError:
            fut.cancel()  # a scan nobody is waiting for must not hold up the ones behind it
            return contract.error("error:timeout", int((time.perf_counter() - t0) * 1000))
        finally:
            with self._lock:
                self._queued -= own
        resp["ms"] = int((time.perf_counter() - t0) * 1000)
        return resp

    def serve_connection(self, conn: socket.socket) -> None:
        t0 = time.perf_counter()
        try:
            conn.settimeout(5)
            rfile = conn.makefile("rb")
            line = rfile.readline(MAX_REQUEST_BYTES + 1)
            if len(line) > MAX_REQUEST_BYTES:
                resp = {"verdict": contract.SUSPICIOUS, "score": 1.0, "reasons": ["input_too_large"],
                        "layer": "limit", "ms": int((time.perf_counter() - t0) * 1000)}
            else:
                # surrogatepass admits encoded surrogates (the client sends lone ones that way) and
                # nothing else; the pipeline repairs or rejects them.
                resp = self.handle_request_obj(json.loads(line.decode("utf-8", "surrogatepass")), t0)
        except Exception as e:  # noqa: BLE001 - fail closed
            resp = contract.error(f"error:{type(e).__name__.lower()[:40]}",
                                  int((time.perf_counter() - t0) * 1000))
        try:
            conn.sendall((json.dumps(resp) + "\n").encode())
        except OSError:
            pass

    def close(self) -> None:
        self.worker.shutdown(wait=False, cancel_futures=True)


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        self.server.service.serve_connection(self.request)  # type: ignore[attr-defined]


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, path: str, clf, threshold: float, **kw):
        _prepare_dir(path)
        _clear_stale(path)
        self.path = path
        self.service = Service(clf, threshold, **kw)
        old = os.umask(0o177)
        try:
            super().__init__(path, _Handler)
        finally:
            os.umask(old)
        os.chmod(path, 0o600)

    def shutdown_and_cleanup(self) -> None:
        self.shutdown()
        self.server_close()
        self.service.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass


def _exchange(s: socket.socket, payload: bytes, timeout: float) -> dict:
    s.settimeout(timeout)
    s.sendall(payload + b"\n")
    s.shutdown(socket.SHUT_WR)
    buf = b""
    while not buf.endswith(b"\n"):
        chunk = s.recv(65536)
        if not chunk:
            break
        buf += chunk
        if len(buf) > 65536:
            raise ValueError("reply too large")
    resp = json.loads(buf.decode())
    if not contract.valid(resp):
        raise ValueError("reply does not match the contract")
    return resp


CLIENT_TIMEOUT = MAX_DEADLINE + 2.0


def request(req: dict, sock: str | None = None, timeout: float = CLIENT_TIMEOUT) -> dict:
    """Client. Any failure (no daemon, timeout, bad reply) comes back as a SUSPICIOUS error."""
    t0 = time.perf_counter()
    path = sock or sock_path()
    text = req.get("text")
    if isinstance(text, str) and len(text.encode("utf-8", errors="surrogatepass")) > pipeline.MAX_BYTES:
        return {"verdict": contract.SUSPICIOUS, "score": 1.0, "reasons": ["input_too_large"],
                "layer": "limit", "ms": int((time.perf_counter() - t0) * 1000)}
    if len(os.fsencode(path)) > SUN_PATH_MAX:
        return contract.error("error:sock_path_too_long", int((time.perf_counter() - t0) * 1000))
    try:
        payload = json.dumps(req, ensure_ascii=False).encode("utf-8", errors="surrogatepass")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(path)
            return _exchange(s, payload, timeout)
    except (FileNotFoundError, ConnectionRefusedError):
        return contract.error("error:no_daemon", int((time.perf_counter() - t0) * 1000))
    except OSError as e:
        reason = "error:timeout" if isinstance(e, TimeoutError) or e.errno == errno.ETIMEDOUT else "error:socket"
        return contract.error(reason, int((time.perf_counter() - t0) * 1000))
    except Exception as e:  # noqa: BLE001
        return contract.error(f"error:{type(e).__name__.lower()[:40]}", int((time.perf_counter() - t0) * 1000))


def run(path: str | None = None, use_judge: bool = False) -> int:
    from injscan import classify

    path = path or sock_path()
    clf = classify.Classifier.load()
    threshold = classify.load_threshold()
    judge = band = None
    if use_judge:
        from injscan import judge as judge_mod

        judge = judge_mod.Judge.start()
        band = judge_mod.band(threshold)
    srv = Server(path, clf, threshold, judge=judge, judge_band=band)

    def stop(*_):
        import threading

        threading.Thread(target=srv.shutdown_and_cleanup, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    print(json.dumps({"listening": path, "threshold": threshold, "judge": use_judge}), file=sys.stderr,
          flush=True)
    srv.serve_forever()
    return 0
