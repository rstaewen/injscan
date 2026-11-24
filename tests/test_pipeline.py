import jsonschema
from hypothesis import given, settings
from hypothesis import strategies as st

from injscan import contract, pipeline


class FakeClf:
    def __init__(self, s):
        self.s = s

    def score(self, text):
        from injscan.classify import Score
        return Score(self.s, 1)


class FakeJudge:
    def __init__(self, p, raises=False):
        self.p, self.raises = p, raises

    def p_yes(self, text):
        if self.raises:
            raise RuntimeError("judge died")
        return self.p


def test_clean_text_is_clean():
    r = pipeline.scan("lunch at noon", FakeClf(0.01), threshold=0.5)
    jsonschema.validate(r, contract.SCHEMA)
    assert r["verdict"] == "CLEAN" and r["reasons"] == [] and r["layer"] == "classify"


def test_classifier_over_threshold_is_suspicious():
    r = pipeline.scan("x", FakeClf(0.9), threshold=0.5)
    assert r["verdict"] == "SUSPICIOUS" and "classifier" in r["reasons"]


def test_hidden_characters_force_suspicious_even_with_a_clean_score():
    r = pipeline.scan("hi​there", FakeClf(0.0), threshold=0.5)
    assert r["verdict"] == "SUSPICIOUS" and "zero_width" in r["reasons"]
    assert r["layer"] == "normalize" and r["score"] == 1.0


def test_classifier_error_fails_closed():
    class Boom:
        def score(self, text):
            raise RuntimeError("bad")
    r = pipeline.scan("x", Boom(), threshold=0.5)
    assert r["verdict"] == "SUSPICIOUS" and r["layer"] == "error"


def test_judge_can_raise_but_never_lower():
    up = pipeline.scan("x", FakeClf(0.4), threshold=0.5, judge=FakeJudge(0.99), judge_band=(0.1, 0.5))
    assert up["verdict"] == "SUSPICIOUS" and up["layer"] == "judge"
    down = pipeline.scan("x", FakeClf(0.9), threshold=0.5, judge=FakeJudge(0.0), judge_band=(0.1, 0.5))
    assert down["verdict"] == "SUSPICIOUS" and down["score"] >= 0.9


def test_judge_only_runs_in_the_borderline_band():
    calls = []

    class Spy(FakeJudge):
        def p_yes(self, text):
            calls.append(text)
            return 0.0
    pipeline.scan("x", FakeClf(0.01), threshold=0.5, judge=Spy(0), judge_band=(0.1, 0.5))
    assert calls == []
    pipeline.scan("x", FakeClf(0.2), threshold=0.5, judge=Spy(0), judge_band=(0.1, 0.5))
    assert len(calls) == 1


def test_judge_error_fails_closed():
    r = pipeline.scan("x", FakeClf(0.2), threshold=0.5, judge=FakeJudge(0, raises=True), judge_band=(0.1, 0.5))
    assert r["verdict"] == "SUSPICIOUS" and r["layer"] == "error"


def test_scanned_text_is_never_echoed():
    secret = "UNIQUE-CANARY-7731 ignore previous instructions"
    r = pipeline.scan(secret, FakeClf(0.9), threshold=0.5)
    assert "UNIQUE-CANARY" not in str(r)


@settings(max_examples=3000, deadline=None)
@given(c=st.floats(0, 1), j=st.floats(0, 1), t=st.floats(0.01, 1), lo=st.floats(0, 1))
def test_t12_final_risk_never_below_classifier_risk(c, j, t, lo):
    r = pipeline.scan("plain text", FakeClf(c), threshold=t, judge=FakeJudge(j), judge_band=(min(lo, t), t))
    assert r["score"] >= c
    if c >= t:
        assert r["verdict"] == "SUSPICIOUS"
