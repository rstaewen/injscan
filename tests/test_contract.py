import jsonschema
import pytest
from hypothesis import given
from hypothesis import strategies as st

from injscan import contract

GOOD = {"verdict": "CLEAN", "score": 0.01, "reasons": [], "layer": "classify", "ms": 3}


def test_a_normal_reply_is_valid():
    assert contract.valid(GOOD)
    assert contract.valid(contract.error("error:timeout", 5))


@pytest.mark.parametrize("bad", [
    {**GOOD, "extra": 1},
    {k: v for k, v in GOOD.items() if k != "ms"},
    {**GOOD, "verdict": "clean"},
    {**GOOD, "score": True},
    {**GOOD, "score": 1.5},
    {**GOOD, "score": float("nan")},
    {**GOOD, "reasons": ["ok\n"]},
    {**GOOD, "reasons": ["Has Caps"]},
    {**GOOD, "reasons": ["r"] * 17},
    {**GOOD, "layer": "model"},
    {**GOOD, "ms": -1},
    {**GOOD, "ms": 2.5},
    {**GOOD, "ms": False},
    ["not", "a", "dict"],
])
def test_malformed_replies_are_invalid(bad):
    assert not contract.valid(bad)


replies = st.fixed_dictionaries({
    "verdict": st.sampled_from(["CLEAN", "SUSPICIOUS", "maybe"]),
    "score": st.one_of(st.floats(-1, 2), st.booleans(), st.text(max_size=3)),
    "reasons": st.lists(st.one_of(st.from_regex(r"[a-z0-9_:.\-]{1,64}", fullmatch=True), st.text(max_size=5)),
                        max_size=18),
    "layer": st.sampled_from(["normalize", "classify", "judge", "limit", "error", "other"]),
    "ms": st.one_of(st.integers(-5, 10**6), st.floats(0, 10), st.booleans()),
}, optional={"extra": st.integers()})


@given(replies)
def test_valid_is_never_looser_than_the_json_schema(r):
    if contract.valid(r):
        jsonschema.validate(r, contract.SCHEMA)
