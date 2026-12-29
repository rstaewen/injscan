# Cut the flagged passage and deliver the rest of the page

**Status:** Diagnosed and prototyped on 2026-12-28. Phase 1 is written and tested on branch
`worktree-maths-symbols`, cut from `main` at 7410086. Phases 2 to 4 are not started.

## Intent

**Intent:** When injscan flags part of a page, Claude still gets the rest of the page, and Randal
can see enough to tell a false alarm from a real injection.

**In their words:** "what's the feasibility of reworking the prompt injection service to simply
block the offensive PART of the document - as in cut out just the part triggering the scanner -
instead of blocking the entire document? [...] then we could rescan after the blocked section is
cut, just to be sure it doesn't trigger the scanner again." (Randal, 2026-12-28)

**Met when:**

1. Claude Code can read the three PDFs and the arXiv HTML appendix listed below, with at most the
   flagged passages missing.
2. On a frozen set of injections planted in real pages, the cut removes the planted instruction at
   the bar set in Phase 4.
3. Randal can open the text that was cut from any page and judge it.
4. The existing bars for false positives and detection (T3, T4 and T5) still pass.

**Confirmed:** inferred by Claude, not yet confirmed.

### Intent changes

None yet.

## Audience

**Reads it:** Randal, when a block notice appears during other work. Claude, in the session that
fetched the page.

**Uses it to:** Randal decides whether the block was a false alarm. Claude carries on with the
readable part of the page and says what is missing.

**Already knows:** Randal knows what injscan is and how a scan works (`README.md`).

**Reaches them:** Randal through the hook's notice and a saved file. Claude through the tool
result, which holds the page with a marker where text was cut.

**Goes elsewhere:** Measurements go in `NOTES.md`. Problems outside this work go in
`docs/followups.md`.

**Confirmed:** inferred by Claude, not yet confirmed.

## What was asked or reported

Randal reported on 2026-12-28 that injscan blocked several arXiv papers about prompt structure in
a dead-world-theory session, and guessed that the papers' talk about prompts set it off.

The transcripts since 2026-12-16 hold four blocks that were not timeouts:

| Page | Reasons | Layer |
|---|---|---|
| arxiv.org/pdf/2604.11687 | `control_chars`, `homoglyph` | normalize |
| arxiv.org/pdf/2603.05933 | `control_chars`, `homoglyph` | normalize |
| smith.edu PDF on the physics of bell ringing (2026-12-25) | `control_chars`, `homoglyph` | normalize |
| arxiv.org/html/2507.16799v1, from character 39,956 on | `classifier` | classify |

**The three PDFs were blocked for characters, not for what they say.** WebFetch saved the raw
files, so their text was extracted again with macOS PDFKit and scored in full. The classifier
flagged 0 of 21, 0 of 65 and 0 of 49 windows.

- `control_chars`: PDF extraction leaves glyph numbers where a font has no Unicode map. One of the
  arXiv papers has 254 control characters in PDFKit's text, 191 of them NUL. They are the labels of
  a figure, with every character 29 below its ASCII code, so "N-Shot" starts with "1" and U+0010.
  The bell paper has them where maths symbols were, in MuPDF's text.
- `homoglyph`: the rule flags any word that mixes Latin letters with a Greek lookalike. `αt`, `νi`,
  `κn`, `Iα` and `sinα` all trip it, and one such word blocks the whole document.

PDFKit's text of the three blocked papers had no such mixed words, and neither did MuPDF's, so
WebFetch's extraction differs and its exact text is not available. MuPDF's text of two other
papers fetched on this Mac has five: `αt`, `τe`, `wττe`, `αssm` and `αattn`.

**The HTML block fits Randal's guess, but is unconfirmed.** The first 40,000 characters passed. The
agent had asked for the rest, "limitations, appendices, prompts, cost", and an appendix that prints
its prompts would look like instructions. The withheld text was not kept. A news article
in the replay data was flagged for the same kind of reason: it quotes a system prompt.

## Feasibility

It works in a prototype. Procedure: score the page in the usual 512-token windows, score each
flagged window again in 128-token windows, cut the flagged ones out to the nearest line or sentence
end, put a marker there, and scan the result again.

| Measurement | Result |
|---|---|
| Injections planted in real pages or 5,000-character excerpts | 29 |
| Flagged by the first scan | 25 |
| Of those, clean after one cut | 25 |
| Of those, some planted text left behind | 1 (44 of 394 characters) |
| Good text lost, full pages of 6,000 to 20,000 characters | 3% to 11% |
| Good text lost if the whole 512-token window is cut instead | 6% to 35% |
| Real full pages flagged by the classifier | 2 of 29 |
| Good text lost on those two | 3.5% and 17% |

These samples are small. Phase 4 replaces them with a frozen test. What they already show:

- **The 128-token windows only work inside a window that is already flagged.** Used alone, they
  flagged 2 of 5 real pages that had passed earlier.
- **The cut needs a size limit.** Text with no line or sentence end near the hit lost all 5,000
  characters of its excerpt.
- **Stripping hidden characters and trusting the rescan is weaker than blocking.** On 421
  obfuscated injections (the shorter half of the 795 in the test split), the hidden-character rule
  caught 421 and the classifier alone caught 409 (97%).

**What this gives up.** Today one caught injection blocks everything else on that page. After this
change Claude reads the rest of a page whose author may be hostile, including anything the scanner
missed. The decisions below limit that.

## Decisions

| Decision | Origin | When |
|---|---|---|
| Cut the flagged part, rescan, deliver the rest | `asked` (Randal) | 2026-12-28 |
| Start with Phase 1, in a worktree | `asked` (Randal) | 2026-12-28 |

Proposed by Claude and waiting for Randal's answer:

1. **Withhold the whole page when text was deliberately hidden**: `unicode_tags`,
   `variation_selector_smuggling` and `base64_text`. Someone who encodes instructions that way is
   attacking, and none of the blocks above had these reasons.
2. **Withhold the whole page when cutting does not settle it**: still flagged after two rounds, more
   than 30% cut, a hit in a URL or other metadata, or no time left in the hook's 27 s.
3. **Save the cut text to a file only Randal's account can read**, under `~/.injscan/`. Claude's
   guard already refuses that folder, so an agent cannot read a cut passage by accident. The file
   gives the next round of tuning its evidence. The 2026-12-15 round and this one both lacked it.

## Phases

The live hook runs from this checkout's `src/` (editable install, and the path in claude-root's
`platform/settings.darwin.json`). A half-finished edit here is live in every Claude Code session,
and a hook that crashes lets the page through unscanned. Do the code work in a worktree, and keep
this checkout on code that is ready to run. `data/` and `models/` are gitignored, so a worktree
reads them from here by absolute path.

### ★ Phase 1. Stop flagging ordinary maths (written 2026-12-28, not merged)

**How this furthers the intent:** Three of the four blocked pages had nothing to cut.

**Origin:** `proposed`, approved by Randal on 2026-12-28. The first two steps below were built
differently: see Plan changes.

- Treat control characters as a note, the way `replaced_lone_surrogates` already works: strip them,
  scan the result, and do not flag. Keep ESC, backspace and DEL as reasons, because they can hide
  text in a terminal.
- Flag a word that mixes Latin and Greek only when it has five or more letters. Shorter ones are
  still mapped to Latin for the classifier. Cyrillic and Armenian keep today's rule.
- Add Greek-lookalike injections to the tests. The corpus variants use Cyrillic only, so the T5
  score cannot show whether this change costs any detection.

Done when: `αt`, `νi`, `Iα` and `sinα` pass, the Greek and Cyrillic spoofs of "ignore previous
instructions" are still flagged, and T5 is unchanged.

### ★ Phase 2. Find and cut the passage in the pipeline

**How this furthers the intent:** This is the cut and the rescan.

**Origin:** `asked`

- `normalize` reports where each hit is. The classifier reads normalized text, so the pipeline needs
  a map from there back to the caller's text. Splitting the original into lines and normalizing each
  line gives that map without tracking every character through NFKC.
- `classify` returns every window's score and position. Today it returns only the highest.
- `pipeline` cuts, inserts the marker and rescans the text exactly as Claude will see it. It scans
  only the windows that changed.
- For `zero_width`, `homoglyph` and `bidi_control`, cut the whole line that holds the hit. Removing
  only the characters would leave the instruction readable.
- The reply gains `cuts`, a list of start and end offsets, and still never contains scanned text.
  The caller asks for it in the request. A daemon started before the update replies without it, and
  the hook then withholds the whole page as it does today.
- The daemon's time budget covers the extra passes.

Done when: unit and property tests show that every offset maps back to the right original text, and
that any error still withholds the whole page.

### ★ Phase 3. Deliver the page and save what was cut

**How this furthers the intent:** Claude gets the rest of the page and Randal gets the evidence.

**Origin:** `asked` for delivery, `proposed` for the saved file

- The hook joins every text field before scanning, so it maps the offsets back to each field. In a
  Slack search, one bad message is cut and the others stay.
- The notice names the source, the reasons, the number of characters cut and the saved file.
- Draft marker, for Randal to reword: `[injscan cut 1,240 characters here]`

Done when: the pages in the table above are readable in a live session, and the cut text opens from
the path in the notice.

### ★ Phase 4. Measure it on a frozen set

**How this furthers the intent:** It shows whether a cut page is safe to hand over.

**Origin:** `proposed`, not yet answered

- Plant the plain and obfuscated test injections in real full pages, freeze the set, then score it
  once.
- Report the planted text left after the cut, the good text lost, pages withheld whole, and added
  time. Proposed bar: no complete planted instruction left in at least 98% of the pages delivered.
- Run it from Randal's terminal. In Claude's sandbox one trial took about 15 s of wall time with
  six processes running.
- Rerun `make accept`.

Done when: the results are in `NOTES.md` and `reports/latest.json`, and Randal has accepted the
leftover rate.

## Plan changes

**2026-12-28, Phase 1, found while building it.** The text of real PDFs showed that two of the
planned rules would still have blocked papers.

- *ESC, backspace and DEL do not stay reasons.* In the figure labels above, ESC is the digit 8 and
  backspace is the percent sign, and the bell paper has 10 backspaces. The reason is now
  `terminal_escape`, and it needs a whole terminal command, such as ESC `[8m`.
- *A control character becomes a space for the classifier.* The plan said to strip it. Stripping
  glues words together when the characters stand in for spaces, and the classifier then caught 91 of
  96 injections. With a space it caught 94, the same as the plain text.
- *Length alone does not separate maths from a spoof.* `αattn` has five letters. A mixed word is now
  flagged when it has five or more letters and a Greek letter sits between Latin ones.
- *No note in the reply.* A control character is replaced silently, the way a stray zero-width space
  already is.

## Open questions

1. Are the three proposed decisions above right?
2. May Claude fetch arxiv.org/html/2507.16799v1 to a local file and score it, to find out what the
   classifier flagged?
3. How long should saved cut text be kept?
