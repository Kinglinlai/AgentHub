# AgentHub v2 | Week 5 decision

**Integrate the queue-aware scheduler in week 6.** On the locked workload it delivered 58.12% correct answers by the deadline against 48.50% for least-loaded routing. That amounts to **207 additional on-time successes per 2,150 submissions** on average. Preserve least-loaded and fixed routing as controls and fallbacks.

This is a simulation decision. The model outcomes were recorded. Traffic and cancellation were simulated. Only local numeric routing overhead was timed on the laptop. This study does not measure the capacity of the live HTTP broker.

## The locked comparison passed all three criteria

| Criterion | Required | Observed |
|---|---|---|
| Improvement over least-loaded routing | At least +2 percentage points | **+9.62 points**, 30 wins in 30 traffic pairs |
| Uncertainty | Lower end of the paired 95% interval above zero | **+9.24 to +10.01 points** |
| Accounting | No violations | **0 in 810 streams** across all policies and scenarios |

The [week 4 freeze](../../configs/v2/frozen_queue.toml) selected the four-model numeric router, least-loaded comparator and a fixed secondary control. All three used the same eight slots, two per model, and a 502 ms deadline. The primary scenario used exponential interarrival times at 10 requests/s on average and assumed that cancellation frees a running slot after 100 ms or on earlier completion. Queue-aware routing estimated when a slot would be available and the probability of success in the time left.

The 30 new seeds, 81000–81029, generated paired traffic on the same 2,150 previously evaluated multiple-choice prompts. Each of the 10,000 bootstrap draws resampled whole paired streams. This interval describes traffic variability conditional on that prompt set and the frozen settings. The validation result was +5.40 points. The workload and calibration reference both changed between the pilot and this evaluation, so the difference cannot be attributed to either factor alone. Against fixed routing, the secondary gain was +16.18 points (95% interval +15.84 to +16.53).

## Where the additional successes came from

| Mean per primary stream | Fixed | Least loaded | Queue-aware |
|---|---:|---:|---:|
| Correct and on time | 901.7 | 1,042.8 | **1,249.6** |
| Expired before issue | 63.9 | 5.6 | **0.3** |
| Timed out after issue | 862.9 | 730.2 | **492.3** |
| Incorrect within the deadline | 321.5 | 371.4 | 407.8 |
| Useful completions per simulated second | 4.18 | 4.84 | **5.80** |
| Mean queue wait | 143.77 ms | 54.35 ms | **49.67 ms** |
| Median response time | 479.47 ms | 413.84 ms | **389.39 ms** |
| Client p95 / p99 | 502 / 502 ms | 502 / 502 ms | 502 / 502 ms |
| Worker time occupied after deadlines | 71.90 s | 63.15 s | **40.28 s** |
| Credits spent of 3,440 | 3,362.13 | 3,427.47 | 3,439.33 |
| Premium calls of 645 | 638.03 | 641.53 | 644.80 |
| Experimental credits per on-time success | 3.73 | 3.29 | **2.75** |

Each stream reserved credits on enqueue, released the reservation on pre-issue expiry and charged once at issue. There were no retries. The checks reconciled all submissions to terminal outcomes, calls by tier to charges and both limits to the starting budget.

Compared with least-loaded routing, the candidate avoided about 238 running timeouts and five pre-issue expiries. It returned about 36 more incorrect answers within the deadline. It spent 11.87 more credits per stream on average under the same cap. The result supports more useful completions per credit. Client tail latency still reached the timeout.

Qwen handled 1,113 standard calls on average under queue-aware routing versus 905 under least-loaded routing. Llama handled 576 premium calls versus 427. Queue-aware utilization averaged 81.69% for Qwen, 46.81% for Gemma, 42.08% for Llama and 8.07% for DeepSeek. These are occupied fractions of simulated capacity over the full service horizon. [Per-model calls, utilization and ledger](week5/queue_runs.csv)

## Stress tests

![Queue-aware minus least-loaded on-time correctness with paired intervals](week5/effects.svg)

| Condition | Fixed | Least loaded | Queue-aware | Difference vs least loaded |
|---|---:|---:|---:|---:|
| Primary | 41.94% | 48.50% | **58.12%** | +9.62 pp |
| 5 requests/s | 58.37% | 56.80% | 61.87% | +5.07 pp |
| 20 requests/s | 16.37% | 23.89% | 29.73% | +5.84 pp |
| Bursts of 10 | 29.22% | 37.16% | 41.45% | +4.29 pp |
| One slot per model | 16.64% | 24.06% | 30.22% | +6.16 pp |
| Four slots per model | 62.01% | 56.77% | 62.62% | +5.85 pp |
| Premium calls 3× slower in the middle third | 36.40% | 43.16% | 51.65% | +8.49 pp |
| No cancellation | 20.90% | 22.17% | 29.92% | +7.75 pp |
| Immediate cancellation | 46.54% | 50.28% | 59.39% | +9.11 pp |

The same comparator was retained for all scenarios. Secondary results are descriptive. With four slots per model the advantage over **fixed** routing was only **0.61 points**. Doubling the primary rate or disabling cancellation pushed the candidate below 30% absolute success. For the next iteration, measure whether cancelling work actually frees a worker slot and how long acknowledgment takes. A client timeout alone is insufficient. The recorded service durations may themselves include provider queueing.

[All scenarios and both paired contrasts](week5/queue.json) · [Simulation settings](../../configs/v2/queues.toml)

## Separate transfer test on GSM8K

The [supplementary protocol](../../configs/v2/week5.toml) fixed the comparison before the first inspection of reserved outcomes. All **500 disjoint prompts** had valid outcomes from every candidate. The 5.942 s deadline was the 80th percentile of 8,100 recorded durations across 450 GSM8K training prompts. The model heads still predicted success at 502 ms on multiple-choice questions. We kept the original weights and validation cutoffs. Both policies paid the same measured numeric routing cost, with no queue or dispatch delay.

| Pool and upgrade rule | Correct by 5.942 s | Mean timeouts per 500 | Calls per order |
|---|---:|---:|---|
| Four candidates, predicted gain | **52.91%** | 170.9 | 350 Gemma, 150 Llama |
| Selected pair, predicted gain | **33.15%** | 300.3 | 350 Qwen, 150 Llama |
| Four candidates, prompt length | 52.04% | 173.5 | 350 Gemma, 150 Llama |
| Selected pair, prompt length | 35.35% | 287.8 | 350 Qwen, 150 Llama |

The primary difference was **+19.76 points** (paired 95% interval **+16.17 to +23.29**). Each of the 1,000 bootstrap draws sampled 500 whole prompt groups with replacement. Both routers replayed the same draw across all 30 orders, starting each order with 800 credits. Every original replay used exactly 800 credits and all 150 upgrades. The 30 orders reuse the same 500 questions.

The four-candidate router effectively chose **Gemma–Llama** throughout. With predicted gain, the pools assigned different price tiers to an average of 236.2 of 500 questions. With length pacing, the full traces confirmed that the pools upgraded exactly the same questions in every order. The gap was still **16.69 points**. That comparison isolates the benefit of Gemma in place of Qwen at the standard price on this task.

Keeping four models available for individual math questions remains unproven. Predicted gain also trailed length by 2.21 points in the selected pair. This test provides no evidence about queueing on math requests and played no role in the scheduler decision.

[Coverage and exclusions](week5/coverage.json) · [Transfer results](week5/transfer.json) · [120 order replays](week5/transfer_runs.csv) · [Paired bootstrap draws](week5/transfer_bootstrap.csv)

## Reproduction and checks

Start from the [week 4 setup](WEEK4.md) with the pinned raw splits and local development artifacts. Run from the checkout root in the project environment. Week 5 needs no GPU or live model calls.

```powershell
.\.venv\Scripts\python.exe -m agenthub evaluate-v2
.\.venv\Scripts\python.exe -m pytest -q
```

The command verifies the frozen files before loading outcomes. It measures three warm, uncached numeric passes per prompt on the first run and reuses the local measurements in `data/local/v2/week5/` for repeat runs. Across passes, p50 and p95 were 0.134 and 0.353 ms for multiple choice and 0.120 and 0.274 ms for GSM8K. Simulation used each prompt’s median plus a 0.25 ms dispatch allowance shared across policies. New measurements can vary by laptop and load.

The first report export failed while serializing a NumPy timeout count. Converting the timing input to a native float fixed the export. A rerun with the same settings and timing inputs reproduced both CSV ledgers and all 1,000 bootstrap draws byte for byte. All 86 tests passed, and the 27 original report checksums matched.

As an additional check, the first and last seed of every scenario and policy were replayed with event traces, covering 116,100 submissions. All 54 runs agreed with the ledger. Full decision traces also reproduced all 120 transfer runs and the first five transfer bootstrap draws.

[Input, timing and output hashes](week5/receipt.json) · [Evaluation code](../../src/agenthub/experiments/locked_eval.py) · [Transfer code](../../src/agenthub/experiments/transfer.py) · [Regression checks](../../tests/test_locked_eval.py)

## Follow-up with stronger controls

The [additional benchmarks](BASELINES.md) reproduced all 90 primary runs and compared 13 prompt-free alternatives. The historical deadline lookup scored 54.72% on the original traffic, ahead of least-loaded at 48.50%. On 30 fresh traffic pairs the trained router scored 58.13% versus 54.57% for that lookup, a gain of **3.56 points** (95% interval +3.17 to +3.94). The lookup won at 20 requests/s and with one slot per model. This separate experiment leaves the locked week 5 decision and ledgers intact.
