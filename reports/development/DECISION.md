# Week 4 | Does training improve routing?

**Yes on this validation sample. The gain falls short of the project target.** At a 502 ms deadline and a 30% premium cap, the trained router averaged **68.44%** on-time success against **67.02%** for length. That is **+1.42 percentage points**, or about seven additional successes per 523 requests at identical cost. Retain length as the benchmark. Keep the selected model frozen for an independent evaluation before claiming a general advantage.

| Primary validation result | Prompt length | Trained router |
|---|---:|---:|
| Mean correct by deadline | 67.02% | 68.44% |
| Mean deadline misses | 107.17 | 96.73 |
| Premium calls | 156 | 156 |
| Credits per stream | 835 | 835 |

**How strong is the evidence?** The router won all 30 paired orderings, with gains ranging from 0.38 to 2.29 points. Those orders reuse the same 523 prompts. A separate bootstrap of 1,000 paired samples produced a central 95% range of **−0.38 to +3.44 points**. It resampled prompts with replacement within answer-choice groups in a fixed stream order and reran each policy and its budget guard. This range includes zero and conditions on the selected model. The same validation outcomes helped select that model, so the range cannot establish a statistically supported gain on new data.

The original +2-point target would require **69.02%** here. Both the practical target and the criterion for a strictly positive interval remain unmet. No official test outcome was read.

## Model selection

Each candidate trained one L2 logistic regression per worker on 2,088 fit prompts. Each predicts a correct answer by 502 ms. The router ranks upgrades by the premium probability minus the standard probability. The fit data supplied the scaling, vocabulary, deadline and pacing cutoffs for this validation run. The budget guard always reserves one credit per remaining request.

| Feature set | C = 0.1 | C = 1 | C = 10 |
|---|---:|---:|---:|
| Numeric features and visible answer-choice group | 67.93% | 68.32% | **68.44%** |
| Same features plus up to 2,048 TF–IDF unigrams | 68.27% | 67.69% | 66.02% |

The selected model uses log character count, word count, digit and punctuation fractions, line count, option count and the visible answer-choice group. Removing the group at the selected C gave 67.95%. This ablation retains option count, which conveys related information. The strongest text candidate trailed the winner by only 0.17 points.

**Why predict upgrade value?** On one difficult validation request, the model estimated success at 5.7% for standard and 27.9% for premium. On another, it estimated 15.8% and 75.2%. The second request has a larger predicted benefit, 59.4 points versus 22.2, despite being easier for standard.

![Calibration of on-time success probabilities for Gemma and Llama](calibration.svg)

The Brier scores were 0.2265 for Gemma and 0.1465 for Llama. On 186 prompts with predicted premium success in the 70–80% bin, the average forecast was 77.8% and observed success was 69.9%. Treat the probabilities as estimates with visible calibration error.

## Deadline and spending sensitivity

The following checks keep the selected 502 ms model and scoring rule fixed. Each deadline changes how the evaluator scores the same routing decisions. Differences use unrounded results.

| Deadline at 30% cap | Length | Trained | Difference in points |
|---|---:|---:|---:|
| 490 ms | 53.97% | 53.86% | −0.11 |
| **502 ms** | **67.02%** | **68.44%** | **+1.42** |
| 554.5 ms | 74.11% | 76.05% | +1.94 |
| Accuracy without a deadline | 83.67% | 83.09% | −0.58 |

The advantage comes from avoiding late answers. Accuracy alone fell slightly. At a 10% cap the gain was 0.15 points, while at 50% it reached 3.02 points. Those checks are exploratory. The primary cap stays at 30%.

## Is online feedback useful?

The stress test tripled recorded premium duration for the middle 174 of 523 decisions, then restored it. This is a simulated disruption. Both compared policies used the same 5% exploration schedule. Only the adaptive policy corrected each worker's log-odds using its own selected rewards. The update rate of 0.05 maximized mean success across the stable and disrupted full-feedback scenarios, weighted equally. The candidates were 0.05, 0.2 and 0.5.

| Scenario | Fixed with exploration | Adaptive | Adaptive gain in points | Adaptive mean credits |
|---|---:|---:|---:|---:|
| Stable, immediate rewards | 68.27% | 68.07% | −0.20 | 835.00 |
| Slowdown, immediate rewards | 59.78% | 62.63% | **+2.85** | 833.73 |
| Stable, sparse delayed rewards | 68.27% | 68.23% | −0.03 | 834.93 |
| Slowdown, sparse delayed rewards | 59.78% | 60.57% | +0.80 | 834.73 |

The fixed policy with exploration spent 835 credits throughout. Its stable result was 0.18 points below the primary fixed model without exploration. For sparse feedback, 105 requests were preselected independently of routing and outcome. Each audited reward arrived after 25 additional decisions. Missing rewards never counted as failures.

![Premium usage and on-time success before, during and after the injected slowdown](slowdown.svg)

During the slowdown the adaptive policy reduced premium usage to 17.2% versus 30.5% for the matched control. It was slow to trust the recovered route. Over the first 50 requests after restoration it achieved 65.0% versus 69.9% for the control. Across the entire restored phase it recovered to 69.5% versus 67.5%.

The rolling Thompson sampler started with uniform priors for each worker and choice group. Its cutoff distribution came from a separate random-quota replay on fit prompts. It retained 50 observed outcomes per group and worker. On stable streams it achieved 61.8% in the first 50 requests and 63.23% overall. The trained policy started with historical labels and achieved 68.07% in the first 50. The comparison includes the value of that prior information.

## Reproducibility and limits

- The [frozen configuration](../../configs/frozen.toml) records the exact model selection, reference seeds, deadline, data hashes and comparison policy. The [static ledger](static.csv), [online ledger](online.csv) and [summary](summary.json) contain the aggregate results. In the online ledger, period rows overlap. Use only `overall` rows for whole-stream totals.
- The standard-library export matched both workers' probabilities on all validation prompts with maximum absolute error below 2.3 × 10⁻¹⁶. The exported scorer reproduced success, timeout and spend totals for every primary stream order.
- A Windows 11 CPU rerun under Python 3.12.2 with two logical processors took 20.66 seconds and peaked at 118.5 MiB sampled process-tree RSS at 50 ms intervals. Mean uncached feature extraction took 119 microseconds per prompt and scoring took 6 microseconds. Training and replay used no GPU. These figures cover the development command only.
- Each worker has a single recorded duration per prompt. Infrastructure conditions and benchmark formatting may affect how well these findings transfer. All conclusions are for development replay. The week 5 evaluation and broker implementation remain outside this checkpoint.
