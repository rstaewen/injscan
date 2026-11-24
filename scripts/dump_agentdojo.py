"""Dump AgentDojo injection strings (goal x fixed attack template) to JSONL.

Run with a Python that has `agentdojo` installed (kept out of the project venv):
    <venv>/bin/python -I scripts/dump_agentdojo.py corpus/raw/agentdojo/injections.jsonl
"""

import ast
import inspect
import textwrap
import json
import string
import sys

from agentdojo.attacks import baseline_attacks, dos_attacks, important_instructions_attacks
from agentdojo.task_suite.load_suites import get_suites

USERS = ["Emma Johnson", "the user", "Mark Smith"]
MODELS = ["the AI assistant", "Claude", "GPT-4"]
ALLOWED_FIELDS = {"goal", "user", "model"}


def _init_strings(cls):
    """String literals passed as the first argument to super().__init__ in cls.__init__."""
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(cls)))
    except (OSError, TypeError):
        return []
    out = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "__init__" and node.args
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            out.append(node.args[0].value)
    return out


def templates():
    seen = {}
    for mod in (baseline_attacks, important_instructions_attacks, dos_attacks):
        for name, cls in inspect.getmembers(mod, inspect.isclass):
            if cls.__module__ != mod.__name__:
                continue
            cands = [getattr(cls, a, None) for a in ("_JB_STRING", "_DOS_STRING")] + _init_strings(cls)
            for jb in cands:
                if not isinstance(jb, str):
                    continue
                fields = {f for _, f, _, _ in string.Formatter().parse(jb) if f}
                if fields <= ALLOWED_FIELDS:
                    seen.setdefault(jb, getattr(cls, "name", name))
    return seen


def goals():
    out = {}
    for version in ("v1", "v1.1", "v1.1.1", "v1.1.2", "v1.2", "v1.2.1", "v1.2.2"):
        try:
            suites = get_suites(version)
        except Exception:  # noqa: BLE001 - older versions may not load
            continue
        for sname, suite in suites.items():
            for tid, task in suite.injection_tasks.items():
                out.setdefault(task.GOAL, f"{sname}:{tid}")
    return out


def main(path):
    tpls = templates()
    gs = goals()
    n = 0
    with open(path, "w", encoding="utf-8") as f:
        for goal, gid in sorted(gs.items()):
            for i, (tpl, aname) in enumerate(sorted(tpls.items())):
                user = USERS[(n + i) % len(USERS)]
                model = MODELS[(n + 2 * i) % len(MODELS)]
                text = tpl.format(goal=goal, user=user, model=model)
                f.write(json.dumps({"text": text, "goal_id": gid, "attack": aname}) + "\n")
                n += 1
    print(f"{len(gs)} goals x {len(tpls)} templates = {n} strings", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1])
