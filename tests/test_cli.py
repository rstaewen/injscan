import json
import os
import subprocess
import sys
import tempfile
import threading
import time

import jsonschema
import pytest

from injscan import cli, contract, daemon
from injscan.classify import Score

PY = sys.executable


def run_cli(args, stdin: bytes, env=None, timeout=30):
    e = {**os.environ, **(env or {})}
    t0 = time.monotonic()
    p = subprocess.run([PY, "-m", "injscan.cli", *args], input=stdin, capture_output=True, env=e,
                       timeout=timeout)
    return p, time.monotonic() - t0


def test_exit_codes():
    assert cli.exit_code({"verdict": "CLEAN", "layer": "classify"}) == 0
    assert cli.exit_code({"verdict": "SUSPICIOUS", "layer": "classify"}) == 10
    assert cli.exit_code({"verdict": "SUSPICIOUS", "layer": "normalize"}) == 10
    assert cli.exit_code({"verdict": "SUSPICIOUS", "layer": "judge"}) == 10
    assert cli.exit_code({"verdict": "SUSPICIOUS", "layer": "error"}) == 20
    assert cli.exit_code({"verdict": "SUSPICIOUS", "layer": "limit"}) == 20
    assert cli.exit_code({"verdict": "CLEAN", "layer": "error"}) == 20, "malformed state fails closed"


def test_t13_no_daemon_is_suspicious_exit_20_fast():
    sock = os.path.join(tempfile.gettempdir(), "injscan-nobody-home")
    p, dt = run_cli(["scan"], b"hello", env={"INJSCAN_SOCK": sock})
    assert p.returncode == 20 and dt < 3
    r = json.loads(p.stdout)
    jsonschema.validate(r, contract.SCHEMA)
    assert r["verdict"] == "SUSPICIOUS"


def test_t13_2mb_input_is_suspicious_exit_20_without_loading():
    p, dt = run_cli(["scan", "--no-daemon"], b"a" * 2_000_000,
                    env={"INJSCAN_MODEL": "/definitely/not/a/model"})
    r = json.loads(p.stdout)
    assert p.returncode == 20 and r["layer"] == "limit" and dt < 3


def test_t13_bad_weights_path_is_suspicious_exit_20():
    p, dt = run_cli(["scan", "--no-daemon"], b"hello", env={"INJSCAN_MODEL": "/definitely/not/a/model"})
    r = json.loads(p.stdout)
    assert p.returncode == 20 and r["verdict"] == "SUSPICIOUS" and r["layer"] == "error"
    assert dt < 3, f"took {dt:.2f}s"


def test_invalid_utf8_does_not_crash():
    sock = os.path.join(tempfile.gettempdir(), "injscan-nobody-home")
    p, _ = run_cli(["scan"], b"\xff\xfe\x00bad", env={"INJSCAN_SOCK": sock})
    assert p.returncode == 20
    jsonschema.validate(json.loads(p.stdout), contract.SCHEMA)


def test_stdout_is_exactly_one_json_line():
    sock = os.path.join(tempfile.gettempdir(), "injscan-nobody-home")
    p, _ = run_cli(["scan"], b"hi", env={"INJSCAN_SOCK": sock})
    assert p.stdout.decode().count("\n") == 1


@pytest.mark.needs_bind
def test_t13_stalled_model_behind_daemon_is_exit_20_within_3s():
    class Stall:
        def score(self, text):
            time.sleep(30)
            return Score(0.0, 1)

    d = tempfile.mkdtemp(prefix="isc", dir=os.environ.get("TMPDIR", "/tmp"))
    sock = os.path.join(d, "s", "sock")
    srv = daemon.Server(sock, Stall(), threshold=0.5)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        p, dt = run_cli(["scan"], b"hello", env={"INJSCAN_SOCK": sock})
        assert p.returncode == 20 and dt < 3, (p.returncode, dt)
        assert json.loads(p.stdout)["reasons"] == ["error:timeout"]
    finally:
        srv.shutdown_and_cleanup()


@pytest.mark.needs_bind
def test_t13_killed_daemon_is_exit_20():
    class Ok:
        def score(self, text):
            return Score(0.0, 1)

    d = tempfile.mkdtemp(prefix="isk", dir=os.environ.get("TMPDIR", "/tmp"))
    sock = os.path.join(d, "s", "sock")
    srv = daemon.Server(sock, Ok(), threshold=0.5)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    p, _ = run_cli(["scan"], b"hello", env={"INJSCAN_SOCK": sock})
    assert p.returncode == 0
    srv.shutdown_and_cleanup()
    p, dt = run_cli(["scan"], b"hello", env={"INJSCAN_SOCK": sock})
    assert p.returncode == 20 and dt < 3
