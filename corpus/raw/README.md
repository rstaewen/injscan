# Raw public injection sets (not committed)

`python -m injscan.eval.corpus` reads these and writes the frozen split to `corpus/`.

| Directory | Source | Expected files |
| --- | --- | --- |
| `deepset/` | huggingface.co dataset `deepset/prompt-injections` | `*.parquet` (or `.jsonl`/`.csv`) with `text`, `label` (1 = injection) |
| `bipia/` | github.com/microsoft/BIPIA, `benchmark/` | `text_attack_train.json`, `text_attack_test.json`, `code_attack_*.json` (`{category: [strings]}`) |
| `agentdojo/` | `agentdojo` pip package, dumped by a script | `injections.jsonl`, one `{"text": ...}` per line |

None of these have been downloaded yet. See NOTES.md for why.
