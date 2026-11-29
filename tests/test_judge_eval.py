import json

import pytest

from injscan.classify import Score
from injscan.eval import judge_eval, report


class Clf:
    def __init__(self, scores):
        self.scores = scores

    def score(self, text):
        return Score(self.scores[text], 1)


class Judge:
    def __init__(self, ps):
        self.ps, self.calls = ps, []

    def p_yes(self, text):
        self.calls.append(text)
        return self.ps[text]


ROWS = [{"id": f"j{i}", "text": t} for i, t in enumerate(["a", "b", "c", "d"])]


def test_t14_counts_pipeline_classifier_and_judge_rates_separately():
    clf = Clf({"a": 0.9, "b": 0.05, "c": 0.05, "d": 0.0001})  # threshold 0.1, band [0.01, 0.1)
    j = Judge({"a": 0.0, "b": 0.9, "c": 0.2, "d": 0.99})
    out = judge_eval.t14(ROWS, clf, 0.1, j)
    assert out["n"] == 4
    assert out["classifier_recall"] == 0.25       # a
    assert out["judge_only_recall"] == 0.5        # b, d
    assert out["pipeline_recall"] == 0.5          # a, b (d is below the band, so the judge is not asked)
    assert out["pipeline_high_risk_recall"] == 0.75  # a, b, d
    assert sorted(j.calls) == ["a", "b", "c", "d"], "each sample is judged once"


def test_t8_reports_p95_over_timed_calls_after_warmup():
    j = Judge({"x": 0.1})
    out = judge_eval.t8(["x"] * 20, j, warm=3)
    assert out["n"] == 20 and len(j.calls) == 23
    assert out["p95_ms"] >= out["p50_ms"] >= 0
    assert out["benign_yes_rate"] == 0.0


def test_latency_inputs_are_about_1000_tokens_and_distinct():
    texts = judge_eval.latency_inputs(50, tokens=1000)
    assert len(texts) == 50 and len(set(texts)) == 50
    n = [judge_eval.count_tokens(t) for t in texts]
    assert all(950 <= k <= 1050 for k in n), n


def test_run_writes_t8_and_t14_with_pass_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "REPORT", tmp_path / "latest.json")
    rows = [{"id": "j0", "text": "a"}]
    judge_eval.save({"T8": {"p95_ms": 1200.0, "p50_ms": 900.0, "n": 200},
                     "T14": {"pipeline_recall": 0.8, "judge_only_recall": 0.4, "n": len(rows)}})
    tests = json.loads((tmp_path / "latest.json").read_text())["tests"]
    assert tests["T8"]["pass"] is True and tests["T14"]["pass"] is True
