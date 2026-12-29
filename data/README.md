# Data card for the development pilot

The source is [ulab-ai/xRouteBench, pinned revision](https://huggingface.co/datasets/ulab-ai/xRouteBench/tree/ea4b6e1b29d9a734f55f0a637baf326bad6aa681/llmrouter_generic). See the authors' [schema and citation](https://huggingface.co/datasets/ulab-ai/xRouteBench). The dataset metadata inspected at this revision did not declare a license. This project publishes aggregate statistics and original fixtures. Keep the benchmark files, derived prompts and split manifest local. Review the source terms before redistributing any benchmark material.

| File | SHA-256 |
|---|---|
| train.parquet | `6ae53d6b619396271e345a242bd32c253fc9796a45a75d3c122ad74843f8a7ef` |
| test.parquet | `cc7f33f03298c734c1f4b3c380d8d9b84dc8723eb0d08f850de033d2645778f4` |

## Data flow

1. From the repository root, `python -m agenthub prepare` checks both file digests and downloads only missing files into `data/raw/`. For a corrupt file, move the bad copy aside before running again. The offline mode never fetches data.
2. DuckDB uses one thread and a 128 MB memory limit. Preparation queries only the prompt column of the official test file. It computes 3,729 unique test prompt digests for overlap detection. The downloaded file contains outcomes. Neither the pilot nor the preparation query reads test outcome columns.
3. The training file has 80,802 rows across 13 tasks and 18 models. Select seven multiple-choice tasks scored by `em_mc`. Pair rows on task name, nullable task ID and SHA-256 of the NFKC-normalized, case-folded prompt with whitespace collapsed. The training source is fixed, so the split is implicit in the join. Many IDs are absent. Never pair on an ID alone.
4. Exclude official test prompt matches first, then ambiguous keys, missing candidates, invalid binary scores or nonpositive/nonfinite times. Choose the first complete representative, ordered by task, ID and text, for duplicate normalized prompts across tasks. Reject ambiguous repeats within a key even if one result appears usable. No matching development prompts remained in the official test index. The check detects normalized text matches, not paraphrases.
5. Within each task, sort by the normalized digest of `42/<prompt digest>` and assign the first rounded 20% to validation. Keep source task names and prompt digests out of policy inputs. Derive a visible format group from answer labels in the prompt alone, with groups for two, three or four, and five or more choices. Unrecognized formats use a separate fallback.
6. The local SQLite cache contains a request table, a separate table of selected candidates' recorded scores and times, and audit metadata. The local manifest stores digest, task and split. The cached pilot only loads paired development examples after checking the data configuration. This separation prevents accidental leakage during replay. It is not an access control boundary.

The source contains one repeated ARC key with two records per candidate. Both executions were excluded for each worker. The remaining paired multiple-choice data have no missing candidates, invalid scores or invalid times. See [audit.json](../reports/audit.json) for the full inventory. No missing-execution sensitivity run was needed.

## Official evaluation

The week 5 study reads the official test outcomes separately after verifying the frozen model, thresholds, manifest, and source file checksums. It applies the same eligibility checks, rejects development overlap and keeps test outcomes out of the development cache. All 2,150 eligible pairs passed. See the [test audit](../reports/study/audit.json) and [results](../reports/study/RESULTS.md).
