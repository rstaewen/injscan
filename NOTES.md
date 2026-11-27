# injscan build notes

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
