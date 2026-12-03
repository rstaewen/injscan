# Follow-ups

State on 2026-12-02: `make accept` passes, the PostToolUse hook is live through claude-root
pull request 33 (`platform/settings.darwin.json`), and the stdio MCP server is registered. The judge is
off: the hook starts `injscan daemon` without `--judge`.

## Worth doing before relying on it unattended

- **Off switch.** The hook fails closed. If the daemon cannot start (venv rebuilt, model folder
  moved, `threshold.json` missing), every WebFetch, WebSearch and Slack or mail MCP read is
  withheld. To turn it off, remove the `"hooks"` block from `~/.claude/platform/settings.darwin.json`
  in claude-root and run `python3 ~/.claude/install.py`. There is no environment switch for the
  hook itself; `INJSCAN_NO_AUTOSTART=1` only stops it starting the daemon. A per-session
  `INJSCAN_DISABLE` switch would be a small addition to `src/injscan/hook.py`.
- **No remote.** This repo has no git remote, so the model weights' training code, corpus
  builders and NOTES.md exist only on this disk. `models/` and `data/real` are gitignored.

## Measured gaps

- **Real-world false positives are estimated, not observed.** T3 is 0.64% on 623 web results,
  95% CI 0.25%-1.64%, and the benign training corpus is partly templated (NOTES, "Generalization").
  Expect the occasional benign page to be blocked. Each block names the tool, source and score.
- **The judge's false-positive rate is unmeasured.** Only matters if the daemon is started with
  `--judge`. Proposed measurement: val rows whose classifier score falls in the judge band.
- **One lone surrogate in text under 100 characters is over the 1% cap** and fails closed.
  Raising the floor (for example, always allow 1) is a one-line change in
  `src/injscan/normalize.py` (`too_many_lone_surrogates`).

## Scope left out on purpose

- **mail-sorter does not call injscan.** T17 shows its tests pass with injscan imported; wiring
  it into mail-sorter's message path is a change to mail-sorter, which this build was not allowed
  to make.
- **Browser tools are not in the hook matcher.** Claude in Chrome and the built-in browser return
  page text through their own tools (`get_page_text`, `read_page`); adding them means extending
  the matcher regex in claude-root and checking those tools' output shape in `hook.py`.
- **`review_t3.md` labels** (`data/real/v4/review_t3.md`, gitignored): the top-scored benign web
  results, for a human to mark real injections vs false positives. Only needed to tighten T3.

## Maintenance notes

- `judge_worker.py` reads logits through `llm._ctx`, a private attribute of llama-cpp-python.
  Pin 0.3.38 or recheck when upgrading.
- The classifier runs on CPU and was calibrated on CPU. Recalibrate before setting
  `INJSCAN_DEVICE=mps`.
- The derived weights fall under the Llama 4 Community License.
