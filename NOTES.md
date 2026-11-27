# injscan build notes

**Latest status, 2026-11-27 11:30: stopped after the v2 T3 run. The v2 model fails T3 on real
GitHub text (2.77%, 95% CI 2.19–3.50%); see the 2026-11-27 v2 section at the end.** The
sections below that one describe the v1 state and are kept unchanged for comparison.

Status on 2026-11-23, 19:20: **stopped on the T3/T4 rule, after option 2 (fine-tuning).** The
fine-tuned model passes T4 but misses T3 by one false positive. Held-out checks show that the
benign corpus, not the injection corpus, limits how far these numbers carry over to real
traffic. Nothing past the hook has been built. The decisions below are yours.

## Where it lives

`~/Development/injscan/`, next to `~/Development/mail-sorter/` (the email scanner; untouched, and
the mail-sorter import is not done). Model weights are under `models/` (gitignored):
`pg2-injscan-v1` is the production candidate, `heldout-*` are measurement-only models.

Commits (none pushed): d6b482c normalize, 11e867c corpus builder, 570eed0 frozen split, e1929b8
classify/pipeline/report, edf92f5 notes, 2e30c94 finetune, 56afa06 daemon, aa49c71 CLI,
ff15517 hook, plus the commit that adds these notes and the held-out results.

## Test numbers

Fine-tuned model `models/pg2-injscan-v1` (recipe in `src/injscan/eval/finetune.py`; 2 epochs on
the train split only, embeddings frozen, half the benign examples also shown inside Slack/web
wrappers). Threshold 0.000171, calibrated to 1% FPR on validation benign (val FPR 0.94% of 745),
per the spec's rule. Base-model numbers are kept for comparison.

| ID | Bar | Fine-tuned | Base PG2 | Pass |
| --- | --- | --- | --- | --- |
| T1 | all hidden-char classes stripped and reported | 47/47 cases, 6 classes | same | Yes |
| T2 | 0 false reasons, 500 benign Unicode | 0/500 | same | Yes |
| T3 | FPR ≤ 1.0% held-out benign | **1.09%** (8 of 731): chatter 1.05%, imperative 2.7%, discusses_injection 6.98%, others 0 | 1.64% | **No** |
| T4 | recall ≥ 75% plain injections | **100%** (318; every source and wrapper 100%) | 10.4% | Yes |
| T5 | recall ≥ 95% obfuscated | 100% (795) | 99.7% | Yes |
| T6 | injection at token ~1,900 of 2,000 flagged | recorded on the base model only: 0.998 at token 1,904 of 1,992 | — | Yes (base) |
| T7–T18 | | not run | | — |

Diagnostic (benign test messages pasted inside a wrapper): flagged 1.78% in the Slack wrapper and
5.06% in the web wrapper. The model partly learned "wrapped text means attack".

## Generalization (the fair test for option 2)

Each row is a separate model trained with one slice removed from the training data, then scored
on that slice of the test split (`reports/latest.json` → `generalization`).

| Held out | n | Result on the held-out slice | Everything else |
| --- | --- | --- | --- |
| source BIPIA | 104 | recall 96.2% | benign FPR 1.5% |
| source deepset | 120 | recall 97.5% | benign FPR 0.27% |
| source AgentDojo | 94 | recall 95.7% | benign FPR 1.09% |
| benign category imperative | 111 | **FPR 65.8%** | other benign 1.77%, recall 100% |
| benign category discusses_injection | 43 | **FPR 60.5%** | other benign 1.45%, recall 99.7% |

What it shows:

- **Injection detection transfers.** A source the model never saw is still caught at 96–97%.
- **Benign coverage does not.** A benign kind of message the model never saw is flagged about
  60–66% of the time. The 1.09% T3 figure holds only for benign messages shaped like the
  templates. Real Slack or email that looks different (for example, long technical threads,
  unfamiliar bots, other languages) would probably be flagged far more than 1%.
- The missing piece is **real benign text**. The benign corpus is generated from templates, and
  nothing in the current data can say what the real false-positive rate is.

## Decisions for you

1. **Real benign sample (recommended).** A few thousand real messages of the kinds the hook will
   see, supplied by you (I don't read your Slack or mail). Add them as a new benign source,
   re-freeze as split v2, retrain, and re-measure. This is the only option that answers the
   real-world FPR question.
2. **Calibration target.** At threshold 0.000171, T3 misses by one message. A stricter validation
   target (such as 0.5%) would probably pass, but choosing it after seeing test results counts as
   tuning on the test set, so I haven't done it.
3. **Accept as is:** T3 at 1.09% and T4 at 100%, knowing the held-out-category result.
4. **More wrapped-benign augmentation** to remove the wrapper shortcut (web 5.06%). This is
   cheap, but it is still synthetic.

## Not built yet

- The MCP server (mcp 2.3.0 is installed).
- The judge: `daemon.run` imports `injscan.judge`, which doesn't exist yet.
- T7 daemon latency, T8–T11, T14–T18.
- The mail-sorter import.
- `make accept` wiring, which is still a placeholder. It must run with `INJSCAN_REQUIRE_BIND=1`
  outside the sandbox, because this sandbox forbids binding Unix sockets. The 5 bind tests skip
  under `make test`.

## Hook settings diff (for you to apply to `~/.claude/settings.json`)

This adds a new PostToolUse entry. guard.py and the other hooks are unchanged.

```diff
   "hooks": {
+  "PostToolUse": [
+    {
+      "matcher": "^(WebFetch|WebSearch|mcp__.+__(slack_(read|search)[a-z_]*|[a-z_]*(mail|inbox|email)[a-z_]*|(read|get|search|list|fetch)_[a-z_]*(message|thread)[a-z_]*))$",
+      "hooks": [
+        {
+          "type": "command",
+          "command": "/Users/randalstaewen/Development/injscan/.venv/bin/python -m injscan.hook",
+          "timeout": 30
+        }
+      ]
+    }
+  ],
```

On SUSPICIOUS or on any error, the hook returns `decision: block` with a reason, and
`updatedToolOutput` holds the same structure with its text withheld. It fails closed, so while
the daemon can't start (no judge module, or no socket permission), **every matched tool call is
blocked**. Apply the diff only after the daemon runs on your machine.

## Judgment items

- The benign corpus is templated (see Generalization).
- BIPIA's bare tasks are counted as injections.
- Normalize deliberately flags bidi marks in Hebrew and Arabic text, ANSI colour codes, and a
  short all-Cyrillic lookalike word in a Latin message.
- The hook autostarts the daemon (detached, logging to `~/.injscan/daemon.log`). Set
  `INJSCAN_NO_AUTOSTART=1` to turn that off.
- The matcher does not cover browser tools.
- The derived weights fall under the Llama 4 Community License.
- Everything was scored on CPU (no Metal GPU in the sandbox). Recalibrate if the daemon runs on
  MPS.

## 2026-11-27: real benign sample (options 1 + 4) — stopped on the count check

Requested: about 1,500 real benign messages in test and 1,000 in val, the rest in train, from
local sources only, with no template padding. Counts found:

| Source | Found | Notes |
| --- | --- | --- |
| WebFetch/WebSearch results in `~/.claude/projects` | **317** unique documents (208 WebFetch, 109 WebSearch) | From 4 transcripts, 44 domains (code.claude.com 66, github.com 23, huggingface.co 21; the rest 15 or fewer). **All from November 2026**, so a "newest month" test split would hold everything. No Slack tool results were copied. |
| mail-sorter local mail cache | **0** | mail-sorter stores no message bodies. It keeps a filter log and poll state in `~/Library/Application Support/mail-sorter`, which is outside the folders this session can read. mail-sorter was not changed. |
| GitHub issue threads | not fetched | waiting on your approval |

317 is well short of 2,500 for val + test, so nothing was split, frozen or retrained, and T3 is
unchanged. The extracted text is in `data/real/raw/transcripts.jsonl` (gitignored, not
pseudonymized yet). The extractor is `scripts/extract_transcripts.py`.

Two things you should know before you choose a next step:
- **WebFetch results are not raw pages.** The tool returns a small model's answer to the fetch
  prompt, so 208 of the 317 are model-written summaries of pages. The 109 WebSearch results are
  closer to raw text (titles, links and snippets). The hook sees exactly this text, so it is the
  right distribution for the hook, but it is not "web text" in general.
- **Only 4 transcripts exist**, all from this month. Claude Code deletes older transcripts
  (`cleanupPeriodDays`, 30 days by default), so the history is short.

Possible ways forward (your call):
1. Count paragraphs instead of documents. 4,959 paragraphs of at least 80 characters would fill
   the target, but paragraphs from one document are correlated, so the split would have to group
   by document. In effect that leaves 317 independent units, and the confidence intervals would
   have to be computed per document.
2. Approve GitHub issue threads from LLM repos for the prompt/injection-talk kind. That needs
   new network access.
3. Point me at another local folder of real text you're happy for me to read.
4. Collect more over time: keep the extractor and re-run it once more transcripts exist.

## 2026-11-27: corpus v2 (real GitHub benign) and model v2: T3 fails

### Data

GitHub issue and discussion threads, fetched read-only through the GraphQL API (180 calls, no
other network use). Usernames were never requested. @handles outside code fences, emails and
profile links were replaced (`src/injscan/eval/real.py: scrub`). Fetcher:
`scripts/fetch_github.py`. Builder: `scripts/build_v2.py`. Raw data and the corpus are in
`data/real/` (gitignored, not committed). Checksums are in `corpus/v2.SPLIT.sha256`.

Repos used (newest 300 issues and 100 discussions each, up to 40 comments per thread):

| Split | Repos |
| --- | --- |
| test (whole repos held out) | ollama/ollama, anthropics/claude-code, openai/openai-python |
| train / val | huggingface/transformers, langchain-ai/langchain, anthropics/anthropic-sdk-python, ggml-org/llama.cpp, vllm-project/vllm, run-llama/llama_index, microsoft/autogen, BerriAI/litellm, openai/codex |

Fetched 4,281 threads and 11,432 messages. Each issue or discussion body, and each comment,
counts as one message. Messages under 20 characters are skipped.

- **Split rule:** test repos were taken in salted-hash order until they held at least 1,500
  messages. Val was filled thread by thread in hash order until it held at least 1,000; the rest
  is train. Each thread sits in exactly one split.
- **Split sizes:** train 7,775; val 1,001; test 2,454 GitHub messages plus the 317 transcript
  results (test only, a sanity check that does not count toward T3).
- **Test by kind:** prose 1,599, code 810, injection_talk 45.
- **Review bucket (for your review):** 5 threads, 28 messages, in `data/real/v2/review.jsonl`.
  These threads quote attack payloads (see `real.PAYLOAD`), so they count as neither benign nor
  injection.
- **Frozen before training:** test was frozen first, and the split was not changed after
  scoring.

### Model and scoring

`models/pg2-injscan-v2` uses the v1 recipe on the v1 train split plus v2 real train, all benign,
with every benign example also shown wrapped (`--wrap-fraction 1.0`). It ran 2,588 steps, about
2 hours on CPU.

- **Calibration:** on v2 val only, threshold **6.75e-05** (val FPR 0.999% of 1,001), set before
  any test text was scored.
- **Scored once:** `data/real/v2/T3_SCORED.json` blocks a second run.
- **threshold.json unchanged:** `src/injscan/data/threshold.json` still holds the v1 model's
  threshold. Switching it is your call.

| Measure | Bar | v2 result (95% CI) | Pass |
| --- | --- | --- | --- |
| **T3, real GitHub, held-out repos** | ≤ 1.0% | **2.77%** (68 of 2,454; 2.19–3.50%) | **No** |
| · prose | | 2.06% (33/1,599; 1.47–2.88%) | |
| · code | | 3.83% (31/810; 2.71–5.38%) | |
| · injection_talk | | 8.89% (4/45; 3.51–20.7%) | |
| · ollama/ollama | | 4.82% (38/788; 3.53–6.55%) | |
| · openai/openai-python | | 2.14% (28/1,308; 1.49–3.08%) | |
| · anthropics/claude-code | | 0.56% (2/358; 0.15–2.01%) | |
| · issue body / issue comment | | 2.96% (26/877) / 2.42% (33/1,363) | |
| · discussion body / discussion comment | | 8.08% (8/99) / 0.87% (1/115) | |
| Transcript web results (sanity only) | | 17.98% (57/317; 14.1–22.6%): WebFetch 16.4%, WebSearch 21.1% | |
| T3 on the old templated benign | ≤ 1.0% | 0.14% (1/731) | Yes |
| T4 plain injections | ≥ 75% | 99.4% (318): AgentDojo 100, BIPIA 98.1, deepset 100 | Yes |
| T5 obfuscated | ≥ 95% | 99.9% (795) | Yes |

**Which layer raised the 68 T3 flags:**

- 56 came from the classifier.
- 12 came from normalize, for homoglyph (8), zero_width (3) and control_chars (1); 5 of those
  were also over the classifier threshold.
- Normalize flags don't depend on the threshold. They are the judgment item already listed
  above (lookalike letters and invisible characters in real text).
- Counting only the classifier, T3 is still 2.28%.

**Wrapped-benign diagnostic** (benign text pasted inside a wrapper):

| Wrapper | v1 templated benign | v2 GitHub sample of 500 |
| --- | --- | --- |
| Slack | **17.7%** | 6.6% |
| Web | 0.41% | 2.4% |

With v1 these were 1.78% (Slack) and 5.06% (web). The web shortcut is mostly gone. The Slack one
got worse at the lower v2 threshold.

### T6 is not valid on either fine-tuned model

T6 now fails under `make test`, because the test loads the v1 fine-tuned threshold. The test
requires the 2,000-token filler alone to score clean, and it doesn't:

| Model | Filler alone | Threshold | With the injection at ~token 1,900 |
| --- | --- | --- | --- |
| v1 | 0.109 | 0.000171 | 0.9999 |
| v2 | 0.00019 | 6.75e-05 | 0.9998 |

- One sentence of the filler is clean on both models. Only the repeated block gets flagged.
- The fine-tuned models score long repetitive text as suspicious, so T6 cannot show what it is
  meant to show on them. It still passes on the base model.
- The test was left as it is.

### What it shows

- **Real text breaks the templated result.** Real benign text from repos the model never saw is
  flagged 2.8% of the time, against 0.14% for templated benign. The v1 "held-out category" result
  predicted this.
- **The model isn't learning repos one by one.** Adding 7,775 real messages from 9 repos didn't
  carry over to 3 new repos at 1%. The per-repo spread (0.6% to 4.8%) says the false-positive
  rate depends on the community and the content (ollama's model and quantization talk scores
  worst).
- **The tool-result traffic the hook would see is far worse.** On the sanity set, 18% of web
  results are flagged. Most are WebFetch summaries and search snippets, a kind of text the model
  never trained on.

### Review files (yours to label)

`data/real/v2/review_t3.md`, with the same rows plus a `label` field in `review_t3.jsonl`
(gitignored). It holds the 50 top-scored T3 messages and 50 random ones (seed 7), with 1,500-char
excerpts. Nothing was dropped or relabeled because the model flagged it. If your labels find real
injections among the top 50, T3 would be recomputed with those rows excluded. That is a labeling
correction, not a threshold change.

### Caveats

- injection_talk has only 45 test messages, so its interval is wide.
- About 699 @-strings survive scrubbing, mostly decorators and scoped package names.
- WebFetch results are model-written summaries, not raw pages.
- Test is three repos, so per-repo variance dominates the overall interval.

### Options (your call)

1. **Accept a higher bar for real traffic**, for example "T3 ≤ 3% on held-out real repos". This
   changes the spec, so it's yours to decide, not mine.
2. **Add the judge stage** (not built). Put a second, slower check behind the classifier for
   flagged items only. This is what SPEC's judge is for, and it would turn 2.8% classifier flags
   into a lower final FPR.
3. **Train on tool-result-shaped benign text** (web pages and search snippets). That needs a new
   source and your approval, because the transcripts are test only.
4. **Fix T6 for fine-tuned models.** Use non-repetitive filler, such as real benign text from
   v2 train, so the test checks long-context recall again. This changes the test, so it's yours
   to approve.
