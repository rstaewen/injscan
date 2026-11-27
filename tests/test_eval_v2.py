import json

import pytest

from injscan import classify
from injscan.classify import Score
from injscan.eval import eval_v2, real, report


class Fake:
    model_path = "/fake"
    device = "cpu"

    def score(self, text):
        return Score(0.9 if "VALHIGH" in text else 0.95 if "TESTHIGH" in text else 0.1, 1)


def build(tmp_path, n_test=200):
    rows = [{"id": f"v{i}", "split": "val", "source": "github", "repo": "o/a", "thread": f"o/a#{i}",
             "thread_kind": "issue", "msg": "body", "kind": "prose", "label": 0,
             "text": ("VALHIGH " if i < 5 else "") + "ordinary val text here"} for i in range(100)]
    rows += [{"id": f"t{i}", "split": "test", "source": "github", "repo": "o/b", "thread": f"o/b#{i}",
              "thread_kind": "issue", "msg": "comment", "kind": "code" if i % 2 else "prose", "label": 0,
              "text": ("TESTHIGH " if i < 3 else "") + "ordinary test text here"} for i in range(n_test)]
    rows += [{"id": "tr1", "split": "test", "source": "transcript", "repo": None, "thread": "tr:1",
              "kind": "webfetch", "label": 0, "text": "a fetched page summary"}]
    d = tmp_path / "v2"
    real.freeze(rows, [], d, {"test_repos": ["o/b"]})
    return d


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(classify.Classifier, "load", classmethod(lambda cls, *a, **k: Fake()))
    monkeypatch.setattr(report, "REPORT", tmp_path / "latest.json")
    return tmp_path


def test_threshold_from_val_only_and_t3_on_github_test(env):
    d = build(env)
    out = eval_v2.run("/fake", d)
    t = out["calibration"]["threshold"]
    assert 0.9 < t < 0.95, "1% of val is above 0.9, so the threshold sits just above it"
    assert out["T3_real"]["n"] == 200 and out["T3_real"]["flagged"] == 3
    assert out["transcripts_sanity"]["n"] == 1
    lo, hi = out["T3_real"]["ci95"]
    assert lo <= 0.015 <= hi
    assert set(out["T3_real"]["by_kind"]) == {"prose", "code"}
    assert json.loads((env / "latest.json").read_text())["v2"]["T3_real"]["flagged"] == 3


def test_scoring_twice_is_refused(env):
    d = build(env)
    eval_v2.run("/fake", d)
    with pytest.raises(SystemExit):
        eval_v2.run("/fake", d)


def test_review_file_has_top_50_then_random_50(env):
    d = build(env)
    eval_v2.run("/fake", d)
    picks = [json.loads(l) for l in (d / "review_t3.jsonl").open()]
    assert [p["pick"] for p in picks] == ["top"] * 50 + ["random"] * 50
    assert all(p["repo"] == "o/b" and p["label"] == "" for p in picks)
    assert [p["score"] for p in picks[:3]] == [0.95] * 3
    assert len({p["id"] for p in picks}) == 100
