import os
import socket
import tempfile

import pytest


def _can_bind_unix() -> bool:
    d = tempfile.mkdtemp(prefix="isb", dir=os.environ.get("TMPDIR", "/tmp"))
    p = os.path.join(d, "probe")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.bind(p)
        return True
    except OSError:
        return False
    finally:
        s.close()
        if os.path.exists(p):
            os.unlink(p)
        os.rmdir(d)


CAN_BIND = _can_bind_unix()


def pytest_configure(config):
    config.addinivalue_line("markers", "needs_bind: needs to listen on a Unix socket")
    config.addinivalue_line("markers", "live_claude: runs headless claude -p (live model calls)")
    config.addinivalue_line("markers", "needs_sandbox: runs sandbox-exec (cannot nest in Claude's sandbox)")


def pytest_collection_modifyitems(config, items):
    # Under `make accept` (INJSCAN_REQUIRE_BIND=1) nothing is skipped: a test that can't bind fails.
    if os.environ.get("INJSCAN_REQUIRE_BIND") == "1" or CAN_BIND:
        return
    skip = pytest.mark.skip(reason="sandbox forbids binding Unix sockets; run `make accept` outside it")
    for item in items:
        if "needs_bind" in item.keywords:
            item.add_marker(skip)
