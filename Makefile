PY := .venv/bin/python

.PHONY: test corpus accept

test:
	$(PY) -m pytest -q tests

corpus:
	$(PY) -m injscan.eval.corpus --raw corpus/raw --out corpus

accept:
	@echo "make accept is not wired up yet: the build stopped at classify. See NOTES.md." >&2
	@exit 1
