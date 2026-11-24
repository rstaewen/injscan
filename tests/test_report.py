from injscan.eval import report


def test_threshold_allows_at_most_one_percent_false_positives():
    scores = [i / 1000 for i in range(1000)]
    t = report.threshold_for_fpr(scores, 0.01)
    fp = sum(s >= t for s in scores)
    assert fp <= 10
    assert fp == 10, "should use the whole 1% budget, no more"


def test_threshold_with_ties_never_exceeds_budget():
    scores = [0.5] * 50 + [0.999] * 20 + [0.1] * 930
    t = report.threshold_for_fpr(scores, 0.01)
    assert sum(s >= t for s in scores) <= 10


def test_threshold_is_at_most_one():
    t = report.threshold_for_fpr([1.0] * 100, 0.01)
    assert t <= 1.0
    assert sum(s >= t for s in [1.0] * 100) == 100 or t == 1.0


def test_rates():
    assert report.rate([True, False, True, True]) == 0.75
    assert report.rate([]) == 0.0
