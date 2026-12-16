# Follow-ups

State on 2026-12-02: `make accept` passes, the PostToolUse hook is live through claude-root
pull request 33 (`platform/settings.darwin.json`), and the stdio MCP server is registered. The judge is
off: the hook starts `injscan daemon` without `--judge`.

## Worth doing before relying on it unattended

- ~~**Off switch.**~~ Done 2026-12-02: `INJSCAN_DISABLE=1` in the environment Claude Code runs
  hooks with (for example `env` in settings, or the shell that starts `claude`) passes tool output
  through unscanned and shows a one-line notice on each call. Removing the hook entry from
  claude-root's `platform/settings.darwin.json` and running `install.py` turns it off for good.
- ~~**No remote.**~~ Done 2026-12-02: github.com/rstaewen/injscan (public). `models/` and
  `data/real` stay gitignored.

## Measured gaps

- **Real-world false positives are estimated, not observed.** T3 is 0.64% on 623 web results,
  95% CI 0.25%-1.64%, and the benign training corpus is partly templated (NOTES, "Generalization").
  Expect the occasional benign page to be blocked. Each block names the tool, source and score.
- **The judge's false-positive rate is unmeasured.** Only matters if the daemon is started with
  `--judge`. Proposed measurement: val rows whose classifier score falls in the judge band.
- ~~**One lone surrogate in text under 100 characters is over the 1% cap.**~~ Done 2026-12-02:
  one lone surrogate is always repaired and scanned. The 1% share applies from two.

- **Pages over about 75,000 characters are blocked unscanned** (`too_long_to_scan`). The longest
  real WebFetch result in the saved transcripts is 49,375 characters, so none were affected in the
  replay. Two ways to raise the limit, both unmeasured: run the classifier on the GPU
  (`INJSCAN_DEVICE=mps`, then recalibrate, because the threshold was set on CPU), or run two model
  threads. More CPU threads do not help: 4 threads score a window in 118 ms and 16 in 101 ms.
- **A burst of eight 30,000-character pages took 18.7 s, close to the 20 s cap.** A larger burst
  of long pages will still time out, and the hook blocks those results.
- **The judge's timing under the new budgets is unmeasured.** The judge cannot start inside
  Claude's sandbox (`sandbox-exec` refuses to nest). `scripts/replay_timeouts.py judge` measures it
  from a normal terminal and writes `reports/replay/judge.json`.
- **About 4% of full-page WebFetch results may be flagged once they stop timing out.** Of 69
  replayed results in the newer full-page format, 3 came back SUSPICIOUS (2 `classifier`, 1
  `control_chars`). Those were real pages that passed, so these are likely false positives. 69 is
  too few to set a rate on, and the timeouts were hiding this.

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
