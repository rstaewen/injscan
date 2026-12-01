"""Warm daemon on a Unix socket (default ~/.injscan/sock, mode 0600). No TCP listener.

Protocol: one JSON object per line in, one contract JSON object per line out, one request per
connection. Request: {"text": str, "source": str?, "high_risk": bool?}. The model runs on a single
worker thread; each request waits at most `classify_timeout` (2 s) or, when the judge runs,
`classify_timeout + judge_timeout` (8 s more). A timeout, a stalled worker, a malformed request or
any other error returns SUSPICIOUS.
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


class Service:
    """Request handling, separate from the listener so it can be tested over a socketpair."""

    def __init__(self, clf, threshold: float, judge=None, judge_band=None,
                 classify_timeout: float = 2.0, judge_timeout: float = 8.0):
        self.clf, self.threshold, self.judge, self.judge_band = clf, threshold, judge, judge_band
        self.classify_timeout, self.judge_timeout = classify_timeout, judge_timeout
        self.worker = cf.ThreadPoolExecutor(max_workers=1, thread_name_prefix="injscan-model")

    def handle_request_obj(self, req: dict, t0: float) -> dict:
        if not isinstance(req, dict) or not isinstance(req.get("text"), str):
            raise ValueError("request needs a text string")
        high_risk = bool(req.get("high_risk"))
        deadline = self.classify_timeout + (self.judge_timeout if self.judge is not None else 0.0)
        fut = self.worker.submit(pipeline.scan, req["text"], self.clf, self.threshold, self.judge,
                                 self.judge_band, high_risk)
        try:
            resp = fut.result(timeout=deadline)
        except cf.TimeoutError:
            return contract.error("error:timeout", int((time.perf_counter() - t0) * 1000))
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


def request(req: dict, sock: str | None = None, timeout: float = 2.8) -> dict:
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
