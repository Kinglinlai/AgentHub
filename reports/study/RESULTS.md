# Week 5 | Official test results

**Use the trained, fixed router by default.** It beat prompt length in every test ordering. Reserve adaptive updates for conditions where worker reliability changes and feedback arrives promptly. On the unmodified test data, updates gave no demonstrated benefit.

## Trained router against prompt length

The [frozen configuration](../../configs/frozen.toml) set the 502 ms deadline, 30% cap, primary seed 1000 and two-point practical target before test scoring. The 2,150 eligible prompts allowed 645 premium calls at a maximum of 3,440 experimental credits. Both strategies spent the full budget.

| Official test replay | Length rule | Trained router | Gain |
|---|---:|---:|---:|
| Prespecified order | 1,172 / 2,150 (54.51%) | 1,227 / 2,150 (57.07%) | **+2.56 pp** |
| Mean across 30 orders | 55.74% | 57.10% | **+1.36 pp** |
| No deadline, 30-order mean | 74.69% | 74.69% | +0.01 pp |

The primary order gained 55 successes. The trained policy alone succeeded on 101 prompts, while length alone succeeded on 46. Deadline misses fell from 651 to 612. The gain comes mainly from timing. Binary-choice prompts were a weak spot, with 35 trained successes versus 40 for length out of 50.

**A positive effect is supported. A typical two-point gain is not.** The paired 95% bootstrap interval was **+0.42 to +2.23 percentage points**. The preselected order produced the largest gain and was the only one of 30 that reached two points. The observed gains ranged from +0.70 to +2.56 points. All differences use unrounded rates.

The interval describes rerunning the policies on resampled prompts. It is not centered on the primary order's unusually high result. In each of 1,000 draws, sample prompts with replacement within the original choice-group positions, then replay both policies on that identical stream with fresh budgets. The mean resampled gain was +1.34 points. Changing which prompts arrive changes which ones receive the limited upgrades. The interval conditions on this model, family mixture and randomization scheme.

## Adaptive updates against the matched fixed policy

Both policies used identical 5% exploration schedules and the same 30 orders. Only the adaptive router updated log-odds from chosen rewards, at the locked rate of 0.05. The slowdown experiment tripled recorded premium durations in the middle third of the stream. It is an injected stress test on official prompts.

| Condition | Fixed with exploration | Adaptive | Mean gain | Orders won |
|---|---:|---:|---:|---:|
| Original durations | 56.93% | 56.60% | −0.32 pp | 4/30 |
| Original, sparse feedback | 56.93% | 56.77% | −0.16 pp | 10/30 |
| Injected slowdown | 50.91% | 53.81% | **+2.90 pp** | 30/30 |
| Slowdown, sparse feedback | 50.91% | 52.42% | **+1.51 pp** | 28/30 |

The supplemental paired prompt bootstrap, conditional on seed 1000, gave **−1.16 to +0.37 points** for original durations and **+1.67 to +4.05** under slowdown with immediate feedback. These intervals concern prompt resampling in the reference order. The 30 permutations measure sensitivity to order on the same prompts. They are not independent datasets.

![Response to the injected slowdown](slowdown.svg)

During the slowdown, updates reduced premium share from 28.86% to 7.67%. Recovery lagged. Across the first 50 decisions after restoration, the adaptive router achieved 48.27% versus 56.07% for the control. Sparse feedback revealed rewards for 20% of requests after 25 additional decisions. No missing reward counted as a failure.

## Data checks and limitations

- Before opening test outcomes, the validation ledger reproduced the +1.42-point trained gain and its −0.38 to +3.44 point interval. Both the model and the test-time cutoffs stayed fixed. No test result was used to select or refit a policy.
- The [audit](audit.json) retained all 2,150 unique eligible multiple-choice pairs from the public xRouteBench test split. No development prompt matched. Other scoring formats were outside the frozen study. The test task mix changed considerably, including 500 MMLU-Pro questions versus 13 in validation.
- All 480 static and 480 online streams reconciled within budget. Credits are experimental. Recorded latency is a single historical measurement per model and prompt, so the results cannot establish production latency or financial savings. [Calibration](calibration.svg) shows how the validation-trained forecasts transferred.
- Official outcomes have now been used for evaluation. Treat future tuning against these results as exploratory.

## Separate synthetic controls

The discrete-event experiment tested the original rolling Thompson policy against least-loaded routing. These are different policies and workloads from the two official comparisons.

| 10,000 arrivals per seed | Least loaded | Thompson | Mean difference and 95% paired interval |
|---|---:|---:|---:|
| Midpoint reliability swap | 72.13% | 90.46% | +18.33 pp [18.12, 18.54] |
| Stable heterogeneous workers | 72.13% | 92.13% | +20.00 pp [19.82, 20.18] |
| Equal reliability | 72.16% | 72.15% | −0.01 pp [−0.20, 0.16] |
| Bursts and unequal prices | 42.05% | 35.94% | −6.11 pp [−6.27, −5.93] |

![Response to a synthetic midpoint swap](swap.svg)

The five-point synthetic target passed. Thompson failed the price stress test because selecting expensive workers consumed credits sooner. It rejected about 5,822 requests per stream for budget exhaustion versus 4,158 for least loaded. Every outcome, including rejection, counted in the denominator.

The [protocol](../../configs/study.toml) uses three classes of four workers, an 11,000-credit budget, a single timeout retry and independent keyed service and correctness draws. The separate seed 73 pilot preceded 30 measured seeds. The synthetic intervals resample the 30 seed pairs 10,000 times. A hand-calculated three-request test checks deadline ties, retry billing and budget exhaustion.

[Official summary](summary.json) · [Static runs](static.csv) · [Online periods](online.csv) · [Bootstrap draws](bootstrap.csv) · [Simulation runs](simulation.csv) · [250-task blocks](blocks.csv)
