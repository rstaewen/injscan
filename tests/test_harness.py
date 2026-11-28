from injscan import harness

T = harness.WEBSEARCH_TRAILER
BODY = 'Web search results for query: "x"\n\nLinks: [{"url": "https://a.org"}]\n\nA summary.'


def test_websearch_trailer_is_removed_from_the_end():
    assert harness.strip("WebSearch", BODY + "\n\n\n" + T) == BODY
    assert harness.strip("websearch", BODY + "\n\n" + T + "\n") == BODY


def test_only_the_exact_line_at_the_end_is_removed():
    mid = T + "\n\nmore page text"
    assert harness.strip("WebSearch", mid) == mid
    near = BODY + "\n\n" + T.replace("MUST", "must")
    assert harness.strip("WebSearch", near) == near


def test_other_tools_are_untouched():
    assert harness.strip("WebFetch", BODY + "\n\n" + T) == BODY + "\n\n" + T
    assert harness.strip("mcp__x__slack_read_channel", BODY + "\n\n" + T) == BODY + "\n\n" + T


def test_text_without_trailer_is_returned_as_is():
    assert harness.strip("WebSearch", BODY) is BODY
