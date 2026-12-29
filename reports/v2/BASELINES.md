# Can a simple rule match the trained router?

**At 10 simulated requests/s the trained router scored 58.13%, compared with 54.57% for a historical lookup.** The trained router won every fresh traffic pair. Its gain of **3.56 percentage points** cleared the two-point target, with a paired 95% interval of **+3.17 to +3.94** and no accounting failures. The lookup made decisions about seven times faster and won under two forms of severe contention.

The original [week 5 comparison](WEEK5.md) found a 9.62-point gain over least-loaded routing. That control already uses trained scores to choose a price tier and break ties. It was a useful comparison for scheduling, but it left open how well a system could do without reading the prompt.

## What changed with a stronger baseline?

We first ranked 13 prompt-free rules on the original 30 traffic streams. The lookup narrowly led the independence approximation, 54.72% to 54.69%. We [recorded that selection](baselines/selection.json) before generating 30 new streams. Only the comparison against the selected rule at the primary load determines the follow-up result.

| Mean per fresh stream | Historical lookup | Trained router |
|---|---:|---:|
| Correct within 502 ms | 1,173.2 | 1,249.8 |
| Wrong within 502 ms | 454.0 | 411.4 |
| Timed out after dispatch | 522.4 | 488.6 |
| Expired before dispatch | 0.4 | 0.2 |
| Mean wait | 19.2 ms | 49.4 ms |
| Premium calls out of 645 | 644.77 | 644.87 |
| Credits out of 3,440 | 3,439.13 | 3,439.53 |

The trained router waited longer on average. It still returned about **77 more correct answers** per stream because it had 42.6 fewer wrong answers, 33.8 fewer running timeouts and 0.2 fewer expiries. Both policies used almost all the premium quota.

## All policies at the primary load

The first two score columns give the percentage of all submissions answered correctly by the deadline under the same processing allowance. The margin is the trained queue-aware score minus each row on fresh traffic, in percentage points. Differences use unrounded means. Times are measured local routing costs in microseconds. The last column replays the fresh traffic with those policy-specific costs.

| Policy | Original | Fresh | Margin [95% interval] | Mean credits | p50 / p95 µs | Own cost |
|---|---:|---:|---:|---:|---:|---:|
| **Trained queue-aware** | 58.12% | **58.13%** | — | 3,439.53 | 193.6 / 444.4 | **58.14%** |
| **Historical lookup** | 54.72% | **54.57%** | +3.56 [+3.17, +3.94] | 3,439.13 | 26.5 / 57.3 | **54.65%** |
| Independent accuracy and timing | 54.69% | 54.50% | +3.63 [+3.25, +4.02] | 3,438.30 | 28.4 / 63.6 | 54.52% |
| Historical scores on the trained grid | 53.35% | 53.17% | +4.96 [+4.56, +5.36] | 3,436.60 | 25.4 / 47.0 | 53.18% |
| Paced shortest expected completion | 49.57% | 49.71% | +8.42 [+7.93, +8.88] | 3,434.43 | 11.4 / 24.4 | 49.72% |
| Original least-loaded | 48.50% | 48.43% | +9.70 [+9.34, +10.07] | 3,427.77 | 167.3 / 387.6 | 48.45% |
| Paced shortest queue | 46.62% | 46.35% | +11.78 [+11.48, +12.08] | 3,436.13 | 6.2 / 12.9 | 46.38% |
| Paced weighted round robin | 46.24% | 45.93% | +12.20 [+11.83, +12.58] | 3,437.93 | 7.4 / 15.4 | 45.94% |
| Shortest queue | 44.35% | 43.87% | +14.26 [+13.90, +14.60] | 3,428.40 | 4.7 / 8.2 | 43.81% |
| Paced round robin | 42.86% | 42.95% | +15.18 [+14.85, +15.52] | 3,437.73 | 6.8 / 14.4 | 42.94% |
| Weighted round robin | 42.98% | 42.52% | +15.61 [+15.18, +16.04] | 3,432.63 | 5.6 / 11.5 | 42.52% |
| Fixed trained router | 41.94% | 41.95% | +16.19 [+15.79, +16.59] | 3,363.43 | 169.1 / 411.8 | 41.95% |
| Round robin | 41.65% | 41.58% | +16.56 [+16.22, +16.90] | 3,433.33 | 4.8 / 8.1 | 41.56% |
| Paced random | 40.32% | 40.31% | +17.82 [+17.44, +18.22] | 3,415.40 | 5.2 / 10.8 | 40.31% |
| Uniform random | 37.67% | 36.89% | +21.24 [+20.87, +21.60] | 3,396.80 | 3.2 / 6.0 | 36.90% |
| Shortest expected completion | 35.93% | 35.47% | +22.66 [+22.20, +23.12] | 3,420.63 | 15.0 / 31.8 | 35.53% |
| Standard tier only | 29.87% | 29.63% | +28.51 [+28.00, +29.03] | 2,123.10 | 4.1 / 6.7 | 29.62% |

**Budget pacing matters.** Both shortest-completion variants averaged 645 premium calls, all on Llama. Spreading upgrades across the stream raised on-time correctness from 35.47% to 49.71% and reduced mean waiting from 143 to 59 ms. This simple paced rule also beat the original least-loaded control.

**What do prompt features contribute?** We replaced the trained predictions with historical success frequencies at each of the same ten deadlines. The scheduler, interpolation, queue state estimator and upgrade cutoffs stayed fixed. Performance fell from 58.13% to 53.17%. This isolates the scoring change within this implementation. Giving the lookup its own calibration and exact time resolution narrowed the gap to 3.56 points.

## When the lookup wins

The following checks vary one condition at a time. The same 30 fresh seeds were reused across conditions. Each margin compares the trained router to the lookup selected before the fresh runs.

| Change from primary | Trained | Lookup | Margin in points [95% interval] | Trained wins / 30 |
|---|---:|---:|---:|---:|
| 5 requests/s | 61.85% | 54.64% | +7.21 [+6.91, +7.52] | 30 |
| 20 requests/s | 29.50% | **30.92%** | −1.42 [−1.80, −1.03] | 1 |
| Bursts of ten | 41.65% | 41.50% | +0.15 [−0.09, +0.40] | 15 |
| One slot per model | 30.25% | **32.46%** | −2.21 [−2.62, −1.80] | 0 |
| Four slots per model | 62.58% | 54.51% | +8.07 [+7.81, +8.34] | 30 |
| Premium models 3× slower in middle third | 51.84% | 48.30% | +3.54 [+3.22, +3.87] | 30 |
| No cancellation | 30.24% | 29.60% | +0.64 [+0.05, +1.26] | 16 |
| Immediate cancellation | 59.33% | 54.84% | +4.50 [+4.09, +4.91] | 30 |

At 20 requests/s, the trained router let about 102 fewer requests expire in the queue but incurred 194 more timeouts after dispatch. It spent 102 more credits and delivered about 31 fewer correct answers per stream. With one slot per model it lost every pair. An automatic policy switch at high load would need a separate evaluation.

## Benchmark design

- **Traffic.** Each stream permutes the same 2,150 previously evaluated multiple-choice prompts with recorded xRouteBench outcomes. Mean arrival rate was 10/s with exponential gaps, two slots per model, a 502 ms deadline and a 100 ms cancellation delay. Every policy faced the same model pool, arrivals, outcomes and credit limits. No live LLM calls were made.
- **Simple controls.** Random, round robin, weighted round robin, shortest queue and shortest expected completion consider all affordable models. Their paced versions first draw the tier using remaining upgrade slots divided by remaining submissions. Weighted rotation uses inverse mean service time. Shortest queue breaks ties by active count then random draw. The cheapest rule uses that ordering on standard models only. Shortest expected completion minimizes estimated wait plus mean service time.
- **Two deadline rules.** Subtract estimated wait from the remaining deadline for each model. The lookup counts fit examples both correct and fast enough, divided by all fit examples. The independence approximation multiplies the historical accuracy and the fraction fast enough. Both use the same wait estimator as the trained router. Each calibrates premium gains under random quota pacing on 30 validation streams. Only the 2,088 fit requests supply service histories and accuracy. Calibration uses 523 validation prompts. Neither rule reads prompt features.
- **Selection and inference.** Pilot seeds 41000–41029 supply calibration. Seeds 81000–81029 select the strongest prompt-free control. The three original policies reproduced all 90 primary rows. Seeds 121000–121029 supply fresh traffic. We resample 30 whole paired streams 10,000 times and take the central 95% interval. The primary criterion requires a gain of at least two points, a positive lower bound and reconciled accounting. Other intervals are descriptive, with no multiplicity correction. They capture traffic variation on this prompt set. New prompts or providers could change the ranking.
- **Timing.** The main comparison charges the same week 5 per-prompt numeric scoring time plus 0.25 ms to each router. We separately timed three uncached routing passes on original traffic, including feature extraction for trained policies and excluding the simulator. The sensitivity run replaces the shared charge with each policy’s median time for that prompt, rounded to microseconds. The trained lead was **+3.49 points** (95% interval +3.15 to +3.84). Laptop timings can vary.
- **Accounting.** Each of the 2,730 policy runs reconciled terminal outcomes, calls, credits and upgrades. The ledger includes 17 policies on the original, fresh and measured-cost primary runs and five policies in eight fresh stress conditions. These runs reuse prompts and traffic across policies.

After [week 5 setup](../../README.md#reproduce-v2-week-5), run `python -m agenthub baselines` from the root. Run `python -m agenthub showcase` to refresh the offline case study.

[Protocol](../../configs/v2/baselines.toml) · [Controls](../../src/agenthub/experiments/baselines.py) · [Experiment](../../src/agenthub/experiments/benchmark.py) · [Per-stream ledger](baselines/runs.csv) · [Aggregates](baselines/results.json) · [Checks](../../tests/test_baselines.py)
