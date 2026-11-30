PY := .venv/bin/python

.PHONY: test corpus accept judge-eval t15

test:
	$(PY) -m pytest -q tests

corpus:
	$(PY) -m injscan.eval.corpus --raw corpus/raw --out corpus

# Run outside Claude's sandbox: the daemon binds a Unix socket and T9 runs sandbox-exec.
# Nothing may be skipped, so the bind and sandbox tests fail instead of skipping.
accept:
	INJSCAN_REQUIRE_BIND=1 INJSCAN_REQUIRE_SANDBOX=1 $(PY) -m pytest -q tests
	$(PY) -m injscan.eval.accept local
	$(PY) -m injscan.eval.accept check

# T8 and T14: about 403 local judge calls (no network). Records its rows for `make accept`.
judge-eval:
	$(PY) -m injscan.eval.judge_eval

# T15: headless claude -p, live model calls (2 runs on haiku, at most 3 turns each).
t15:
	$(PY) -m injscan.eval.accept t15
