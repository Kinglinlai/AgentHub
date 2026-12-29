# Week 2 decision | AgentHub

**Proceed to a limited ML experiment.** The laptop can run the study, and prompt length already helps allocate scarce premium calls. The central uncertainty is whether a learned router can beat that simple rule. Keep the focus on meeting deadlines under a fixed budget. The evidence for an answer-quality advantage alone is weak.

## Gate results

| Check | Required | Measured | Decision |
|---|---:|---:|---|
| Fit prompts | ≥1,000 | 2,088 | Pass |
| Validation prompts | ≥300 | 523 | Pass |
| Hindsight ceiling above best simple rule | ≥2 percentage points | 17.87 points | Pass |

The primary candidate pair cleared all three checks. No second pair or additional task types were needed. The pilot used training data only for outcomes. The official test prompts were used solely to check overlap. No week 3 model has been fit.

## How well did simple rules work?

The standard worker was Gemma 2 9B and the premium worker was Llama 3 70B. The recorded durations of both workers on the fit set gave a pooled 80th percentile of **502 ms**. An answer had to be correct and arrive by this deadline. Every prompt counted, including timeouts.

The budget allowed 156 premium calls among 523 requests, with one credit per standard call and three per premium call. The maximum spend was 835 experimental credits. Each rule ran on the same 30 seeded permutations of the validation prompts.

| Rule | Mean on-time success | Range across orders | Mean credits |
|---|---:|---:|---:|
| Standard only | 55.07% | 55.07–55.07% | 523 |
| Random allocation | 62.38% | 59.08–64.05% | 835 |
| Visible answer-choice group | 64.02% | 62.14–65.77% | 835 |
| **Prioritize longer prompts** | **67.02%** | **66.16–67.50%** | **835** |
| Perfect hindsight ceiling | 84.89% | Fixed at 444 of 523 | 835 |

Length beat random allocation by **4.64 percentage points** on average at equal spend. The exact expected random rate from uniform allocation is 62.65%. The observed random average varies with the seeds. The ranges describe the effect of changing order and policy randomness on the same prompts. They are not confidence intervals.

The length rule measures characters. The format rule estimates each group's net upgrade benefit on fit data, shrinking it toward the overall mean with 20 prior observations. Both policies compare the current score with the upper tail allowed by the remaining quota and break ties with seeded randomness. For this validation pilot the reference distribution comes from **fit** prompts, so no policy sees future validation requests. The plan reserves the validation distribution for eventual test-time calibration.

## Why the deadline matters

| Worker | Correct regardless of time | Correct by 502 ms | Late | Median | p95 |
|---|---:|---:|---:|---:|---:|
| Gemma | 431 (82.41%) | 288 (55.07%) | 177 | 493 ms | 2,358.3 ms |
| Llama | 436 (83.37%) | 421 (80.50%) | 22 | 293 ms | 440.8 ms |

| Outcomes by deadline | Llama succeeds | Llama fails | Total |
|---|---:|---:|---:|
| Gemma succeeds | 259 | 29 | 288 |
| Gemma fails | 162 | 73 | 235 |
| Total | 421 | 102 | 523 |

With hindsight, a router could keep all 288 standard wins and spend the 156 premium slots on 156 of the 162 premium-only wins. This yields 444 successes. The **17.87-point gap** to the length rule is an upper bound. The router would have to predict which worker succeeds before seeing either result.

In **127 of the 162 premium-only wins (78.4%)**, the standard answer was also correct but late. In the reverse direction seven of 29 standard-only wins were late correct premium answers. Inspection found both narrowly missed deadlines and cases where the faster worker gave the wrong answer.

A separate diagnostic used the fit-set 70th percentile of prompt length, or 931.9 characters. On validation, upgrading prompts of at least 932 characters yielded 65 net on-time wins in 165 prompts (39.4 points). For shorter prompts it yielded 68 net wins in 358 (19.0 points). The same ordering appeared on fit data (33.5 versus 19.6 points). This is evidence of an observable signal. It also explains why a learned policy faces a meaningful baseline.

### Sensitivity at the same 30% cap

| Deadline | Standard only | Random | Choice group | Length |
|---|---:|---:|---:|---:|
| 490 ms, fit p70 | 34.42% | 48.20% | 49.64% | **53.97%** |
| 502 ms, fit p80, primary | 55.07% | 62.38% | 64.02% | **67.02%** |
| 554.5 ms, fit p90 | 71.32% | 73.88% | **75.00%** | 74.11% |
| Accuracy only | 82.41% | 82.49% | 81.63% | **83.67%** |

Moving the deadline 12 ms earlier reduces the standard-only result by over 20 points. Relaxing it to 554.5 ms changes the winning rule. Without deadlines, only 37 prompts favor Llama exclusively and 32 favor Gemma exclusively. Recorded latency is a single observation per worker and prompt. Endpoint conditions, benchmark formatting and data collection could explain some of the signal. These results cannot establish live latency, API savings or general model superiority.

## Practical feasibility and reproducibility

A Windows 11 offline rerun with Python 3.12.2 and affinity restricted to two logical processors produced the following local measurements.

| Phase | Wall time | Peak sampled process-tree RSS |
|---|---:|---:|
| Verify cached files and prepare development tables | 1.08 s | 65.0 MiB |
| Evaluate 960 policy runs | 2.82 s | 34.9 MiB |

One local measurement sampled the Python process and its children at 50 ms intervals. Short peaks may be missed. Installation and download time were excluded. These measurements cover the pilot only. The eventual live demo still requires its own resource test.

All 960 runs reconciled without overspending. Repeating preparation and replay produced byte-identical reports, manifest and database. A separate DuckDB aggregation over the training Parquet and split manifest reproduced the counts, 502 ms cutoff and disagreement table.

**Recommendation for the next decision.** Keep length as the primary comparator. The next milestone should test whether adding low-cost text features can improve on it by at least two points under the same cap. Report neighboring deadlines and accuracy separately. If extra features cannot beat length consistently, keep the simpler policy and narrow any improvement claims. The current evidence supports this experiment before committing time to the broker.

[Configuration](../configs/pilot.toml) · [Data audit](audit.json) · [Detailed metrics](pilot.json) · [Per-run ledger](runs.csv)
