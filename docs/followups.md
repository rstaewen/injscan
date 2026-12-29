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
- **With the judge on, a burst that holds a long page runs close to the 20 s cap.** Run on
  2026-12-16 in Randal's terminal, with every request marked high-risk so each one reached the
  judge: 0 errors in 30 calls, but the slowest took 18.6 s. That burst held a 49,375-character page,
  which took 4.6 s in the judge on top of its classifier time. The hook does not mark requests
  high-risk, so in normal use only scores in the judge band reach the judge.
- **The judge flagged 1 of 30 real results that had passed** (805 characters, p_yes 0.68). This
  is the first measurement of the judge's false-positive rate. One result in 30 is too few to give
  a rate.
- **About 4% of full-page WebFetch results may be flagged once they stop timing out.** Of 69
  replayed results in the newer full-page format, 3 came back SUSPICIOUS (2 `classifier`, 1
  `control_chars`). Those were real pages that passed, so these are likely false positives. 69 is
  too few to set a rate on, and the timeouts were hiding this.

- **An injection inside a long page may be missed more often than one on its own.** On 2026-12-28,
  29 injections from the test split were planted in real pages or 5,000-character excerpts, and
  the scan missed 4. The 14 planted in full pages were also scored on their own: all 14 were
  flagged, and 3 were missed once inside the page. T4 and T5 score short texts, so they do not
  show this. 29 is too few to set a rate on. Scoring in 128-token windows is not a fix by itself:
  at the current threshold it flagged 2 of 5 real pages that had passed earlier. Measure it with the planted set in
  `docs/cut-flagged-passages.md`, Phase 4.
- **The live hook runs from the working checkout.** The install is editable and the settings entry
  points at this folder, so switching branches or saving a half-finished edit changes what every
  Claude Code session runs. A hook that crashes lets the output through unscanned. Fix direction: a
  second checkout that only ever holds released `main`, with the claude-root entry pointing there.
- **Loose Greek lookalikes at the edges of words lower the catch rate a little.** On 2026-12-28, 96
  validation injections were rewritten with a Greek letter at the start and end of each word. With
  the letters in `CONFUSABLES` the classifier still caught 94, the same as the plain text. With
  ε, η, χ, ω and γ added, which `CONFUSABLES` does not map, it caught 90. Fix direction: map those
  five for the classifier only, without letting them set the `homoglyph` reason.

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
