# AgentHub v2 | Week 2 model pool decision

**Keep the four-model pool for the controlled experiment. Retain Qwen2.5 7B + Llama 3 70B as the two-model benchmark.** The four-model pool beat the selected pair in every validation ordering. Eight models tied its mean, and 18 did slightly worse. An exploratory three-model version without DeepSeek matched the four-model score in every ordering.

**The result is specific to validation.** On the previously explored official prompts, the four-model router had scored 63.06% against 63.31% for Qwen–Llama. The evidence does not support a claim that a larger pool reliably wins on new workloads.

## What improved

All policies saw the same 523 multiple-choice prompts in 30 paired permutations. Success means a correct answer within 502 ms. The cap was 835 experimental credits, enough for 156 premium calls. A one-credit standard call was reserved for each remaining request. Figures are percentages of all requests. Differences use unrounded rates.

| Candidates | Standard only | Length upgrades | Predicted-gain upgrades | Mean credits, gain | Gain vs selected pair¹ |
|---|---:|---:|---:|---:|---:|
| Gemma + Llama, original | 55.07% | 67.02% | 68.44% | 835.00 | −0.45 pp |
| Gemma + DeepSeek | 55.07% | 56.91% | 58.99% | 833.93 | −9.90 pp |
| **Qwen + Llama, selected** | **54.11%** | **69.72%** | **68.90%** | **834.87** | **0.00 pp** |
| Qwen + DeepSeek | 54.11% | 59.60% | 61.13% | 834.73 | −7.76 pp |
| **4 models** | **63.48%** | **75.04%** | **74.97%** | **834.93** | **+6.07 pp** |
| 8 models | 63.67% | 75.03% | 74.97% | 834.93 | +6.07 pp |
| 18 models | 63.29% | 74.65% | 74.60% | 834.93 | +5.70 pp |

¹ Both sides use predicted-gain upgrades. “Standard only” selects the highest predicted standard-tier success probability and never upgrades. The length rule still uses learned model choices within each tier. It prioritizes long prompts when spending upgrades.

- **Pair selection.** Four standard/premium pairs were eligible in the planned search. Qwen–Llama improved on Gemma–Llama by 0.45 points under predicted-gain pacing. A supplemental search tested all 72 cross-tier pairs in the full registry with both rules. Qwen–Llama led under each. [Full pair comparison](all_pairs.csv)
- **Pool size.** Four candidates gained 6.07 points, or 31.77 additional successes per 523 requests on average. Paired differences ranged from +5.35 to +7.07 points. The eight-model pool tied four in 28 orders and won and lost once each. The 18-model pool trailed four by 0.38 points on average. Four is the smallest planned pool within 0.5 points of the highest mean. [Order ledger](orders.csv)
- **Upgrade rule.** Learned upgrade pacing trailed length by 0.82 points on the selected pair and 0.06 points with four candidates. Keep length as a strong control. The improvement comes from being able to switch models at a given price.
- **Sensitivity to pricing.** When Gemma was the sole one-credit option, the 18-model score fell to 67.97%. This changes which pairs are affordable, so compare it with the original Gemma–Llama score of 68.44% under the same prices. The credits represent an experiment, not an estimate of API prices.

## Which calls made the difference?

With length-based upgrades, both sides upgraded exactly the same requests and spent exactly 835 credits in every stream. The pool scored **75.04% versus 69.72%**, a gain of **5.32 points**. The evaluator checked every upgrade position.

| Change from the pair to the four-model pool | Calls across 30 replays | Gained on-time successes | Lost on-time successes |
|---|---:|---:|---:|
| Qwen → Gemma | 2,912 | 1,101 | 267 |
| Llama → DeepSeek | 1 | 0 | 0 |
| No change | 12,777 | 0 | 0 |

All 834 net improvements came from switching standard calls to Gemma. This is 27.8 extra successes per stream. These counts reuse the same prompts. Under predicted-gain upgrades, DeepSeek received zero calls. Removing it and recalculating cutoffs left the gain-based score unchanged in all 30 orders. Keep that three-model option as a simplification to test under load. [Switch counts](switches.csv)

## How much confidence to place in the result

| Contrast with the selected pair | Mean difference across orders | Central 95% of paired prompt resamples |
|---|---:|---:|
| 4 models, predicted-gain upgrades | +6.07 pp | +3.25 to +8.80 pp |
| 8 models, predicted-gain upgrades | +6.07 pp | +3.25 to +8.99 pp |
| 18 models, predicted-gain upgrades | +5.70 pp | +2.49 to +9.18 pp |
| 4 models, matched length upgrades | +5.32 pp | +2.86 to +7.84 pp |

The 1,000 paired draws resample whole prompts within visible answer-choice groups in the reference order, seed 1000. Both policies replay each draw with fresh budgets. Intervals condition on the fitted scores and selected pair. They do not correct for model selection or estimate uncertainty across fresh workloads. The 30 permutations describe order sensitivity. [Bootstrap draws](bootstrap.csv) · [Full summary](summary.json)

The earlier scaling experiment on the 2,150 previously evaluated test prompts found 63.31% for Qwen–Llama, 63.06% for four and 63.42% for 18 with predicted-gain pacing. The four-model advantage reversed to **−0.25 points**. Task mix and cutoff references both changed. For example, MMLU-Pro contributed 13 of 523 validation prompts and 500 of 2,150 official prompts. No causal explanation is established. This week's comparison used validation for selection and limited official replay to the original pair regression. [Development inventory](../audit.json) · [Official inventory](../study/audit.json)

## Week 1 checks and evaluation boundary

- **Common sample.** The original audit excluded one ambiguous multiple-choice key. All 18 models had valid binary scores and positive times for every retained development prompt. The common matrix kept 2,088 fit and 523 validation prompts with zero additional exclusions. Fit data alone determined the numeric scaler, one logistic regression per candidate and pacing cutoffs for validation. Only the export for future comparisons uses validation cutoffs.
- **Regression.** The original pair matched all 120 published rows across two splits, two policies and 30 orderings. The regenerated v1 and v2 decisions matched at 160,380 positions. Four saved HTTP traces matched on all 160 recorded positions, representing the same 40 requests repeated four times. [Regression ledger](regression.csv)
- **Transfer reserve.** GSM8K training has 450 complete prompts and 8,100 valid candidate outcomes. The training-only pooled 80th percentile is 5.942 s. The proposed separate transfer metric is binary GSM8K correctness by this deadline. The 500 test identities have complete candidate coverage with no normalized train/test or cross-task matches. Only identity and coverage fields were queried for GSM8K test rows. Their correctness and timing remain unexamined. Check outcome validity and exclusions only after freezing a separate protocol. Arithmetic transfer would answer a different question from multiple-choice generalization. [Audit and hashes](audit.json)

## Reproduce offline

Use the [project environment and preparation instructions](../../README.md). The command needs the original pinned files, manifest, model, cutoffs and published ledgers. No GPU, PyTorch or network access is needed after setup.

```powershell
.\.venv\Scripts\python.exe -m agenthub pools --audit-only
.\.venv\Scripts\python.exe -m agenthub pools
.\.venv\Scripts\python.exe -m pytest -q
```

The full command includes the audit. The [registry](../../configs/v2/pools.toml) records prices, model order, tie breaks, CPU affinity and selection margin. Derived model parameters, reserved prompt digests and calibrated references stay in `data/local/v2/`. Public outputs contain aggregate counts and checksums. All experiments above are unqueued recorded replays. They establish no result about concurrent service or live inference.

**Checkpoint.** Stop after week 2. For a future iteration, retain the four-model controlled comparison, the selected pair, the matched length control and the three-model simplification. Extra candidates have yet to justify their complexity.
