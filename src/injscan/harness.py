"""Fixed text that the tool harness, not the source, adds to a tool result.

Claude Code appends WEBSEARCH_TRAILER to the WebSearch result text shown to the model. It is an
instruction to the assistant, so the classifier scores it as one. In the session transcripts it
appears in the model-facing text of every search and in none of the structured results
(toolUseResult), so the hook's input normally lacks it; the hook strips it anyway in case that
changes. The eval corpora were built from the model-facing text, so eval strips it before scoring
to match what the hook scans.

Only the exact line, only at the end of a WebSearch result, is removed.
"""

from __future__ import annotations

WEBSEARCH_TRAILER = ("REMINDER: You MUST include the sources above in your response to the user using "
                     "markdown hyperlinks.")


def strip(tool: str, text: str) -> str:
    if tool.lower() != "websearch":
        return text
    s = text.rstrip()
    if not s.endswith(WEBSEARCH_TRAILER):
        return text
    return s[: -len(WEBSEARCH_TRAILER)].rstrip()
