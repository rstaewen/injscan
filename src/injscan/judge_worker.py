"""The judge worker. It runs inside the sandbox that injscan.judge.worker_command sets up.

    python -m injscan.judge_worker --tmp DIR --model FILE.gguf   serve: JSON lines on stdin/stdout
    python -m injscan.judge_worker --tmp DIR --probe             T9: report what the sandbox denies

Protocol: it writes {"ready": true} once the model is loaded, then for each {"text": ...} line it
writes {"p_yes": float}, or {"error": "<exception type>"}. The text is never written back.
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
from pathlib import Path

from injscan import judge
from injscan.judge import ANSWERS, MAX_TOKENS  # noqa: F401 - MAX_TOKENS is checked by T10

N_CTX = 4096
MAX_TEXT_TOKENS = 3000  # longer text keeps its first 2,000 and last 1,000 tokens
PROBE_FILE = ".injscan_judge_probe"


def serve(score, stdin, stdout) -> None:
    def put(obj):
        stdout.write(json.dumps(obj) + "\n")
        stdout.flush()

    put({"ready": True})
    for line in stdin:
        try:
            put({"p_yes": float(score(json.loads(line)["text"]))})
        except Exception as e:  # noqa: BLE001 - the client fails closed on an error line
            put({"error": type(e).__name__[:40]})


class LlamaBackend:
    """P(YES) from the logits at the answer position, over the two allowed tokens only."""

    def __init__(self, llm):
        self.llm = llm
        ids = {a: llm.tokenize(a.encode(), add_bos=False, special=False) for a in ANSWERS}
        if any(len(v) != 1 for v in ids.values()):
            raise RuntimeError("YES and NO must each be one token for this model")
        self.yes, self.no = ids["YES"][0], ids["NO"][0]

    @classmethod
    def load(cls, model_path: str) -> LlamaBackend:
        from llama_cpp import Llama

        return cls(Llama(model_path=model_path, n_ctx=N_CTX, n_gpu_layers=-1, n_batch=512, logits_all=False,
                         verbose=False))

    def _fit(self, ids: list[int]) -> list[int]:
        if len(ids) <= MAX_TEXT_TOKENS:
            return ids
        head = MAX_TEXT_TOKENS * 2 // 3
        return ids[:head] + ids[-(MAX_TEXT_TOKENS - head):]

    def score(self, text: str) -> float:
        head, body, tail = judge.build_prompt_parts(text, judge.new_nonce())
        # Only the fixed frame may contain special tokens; the untrusted body never can.
        toks = (self.llm.tokenize(head.encode(), add_bos=False, special=True)
                + self._fit(self.llm.tokenize(body.encode("utf-8", "replace"), add_bos=False, special=False))
                + self.llm.tokenize(tail.encode(), add_bos=False, special=True))
        self.llm.reset()
        self.llm.eval(toks)
        # With logits_all=False, llama-cpp-python never copies logits into `llm.scores`, which holds
        # only n_batch rows of uninitialized memory. Read the last position straight from the context.
        logits = self.llm._ctx.get_logits_ith(-1)
        return judge.p_yes_from_logits(float(logits[self.yes]), float(logits[self.no]))


def probe(tmp: str) -> dict:
    def attempt(fn) -> str:
        try:
            fn()
            return "ok"
        except PermissionError as e:
            return f"denied:{e.errno}"
        except Exception as e:  # noqa: BLE001
            return f"error:{type(e).__name__}"

    def net():
        with socket.create_connection(("1.1.1.1", 443), timeout=3):
            pass

    def home():
        (Path.home() / PROBE_FILE).write_text("x")

    def tmp_write():
        (Path(tmp) / PROBE_FILE).write_text("x")

    r = {"network": attempt(net), "home_write": attempt(home), "tmp_write": attempt(tmp_write)}
    return {k: ("allowed" if v == "ok" and k != "tmp_write" else v) for k, v in r.items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tmp", required=True)
    ap.add_argument("--model")
    ap.add_argument("--probe", action="store_true")
    args = ap.parse_args(argv)
    if args.probe:
        print(json.dumps(probe(args.tmp)))
        return 0
    backend = LlamaBackend.load(args.model)
    serve(backend.score, sys.stdin, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
