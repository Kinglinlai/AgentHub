# AgentHub v2 | Semantic features and queue-aware routing

**Week 4 decision.** Keep the numeric classifier. Advance queue-aware scheduling to the reserved comparison against least-loaded routing. Keep least-loaded as the deployment baseline until that evaluation is complete.

These results use 2,088 fit prompts and 523 validation prompts. Both experiments use Gemma and Qwen at one credit, Llama and DeepSeek at three credits, a 502 ms deadline and at most 156 upgrades per stream. Every submitted request counts. The evaluation used recorded LLM responses and simulated queues. Only feature extraction, training and local scoring were timed on the laptop.

## Week 3 · Did semantic features help?

**No.** Adding frozen MiniLM embeddings reduced on-time correctness by 5.25 percentage points before charging local routing time. Charging that time widened the gap to **13.78 points**. The p95 latency passed the 25 ms limit, but the validation gain missed the required +1 point.

| Four-model router | Before routing cost | After routing cost | Uncached p95 | Mean Brier score¹ |
|---|---:|---:|---:|---:|
| Numeric logistic regression | 74.97% | **74.57%** | **0.38 ms** | 0.2068 |
| Numeric + MiniLM logistic regression | 69.73% | 60.79% | 22.82 ms | 0.2247 |
| Numeric neural network, five seeds | 74.61% | 74.19% | 1.08–1.40 ms | 0.2032 |

¹ Lower is better. The Brier score measures the squared error of each model's probability of correct completion by the original deadline, averaged over four models. Both logistic models spent 834.93 of the 835 available credits on average. Rates and differences use unrounded values.

- **Timing matters.** Median MiniLM routing took 14.28 ms, leaving about 488 ms for the selected worker. Gemma's median recorded validation duration was 493 ms. Correct answers near the deadline are particularly sensitive to this overhead. Even with the routing cost removed, semantic features still lost on this sample.
- **Robustness.** The semantic router lost in all 30 paired orders after timing, with differences from −14.34 to −12.62 points. Using the same length-based upgrade rule for each router gave 74.62% numeric versus 64.34% semantic. For the selected Qwen–Llama pair, predicted-gain pacing gave 68.90% versus 67.75%. The numeric neural network ranged from 74.02% to 74.47% after timing.
- **Method.** The [pinned MiniLM encoder](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41) uses a 256-token limit, masked mean pooling and unit normalization. The 384 features were appended to 10 standardized numeric features. Each candidate had an L2 logistic head with C = 10. The small neural control used the numeric features, 32 and 16 hidden units, four outputs and 100 full-batch AdamW epochs at 0.01. The five seeds were 0–4. Only fit rows trained the heads and supplied pacing cutoffs.
- **Uncached timing.** After 15 warmups, each router processed every validation request individually in three shuffled passes. Timings include prompt features, any tokenization and encoding, host transfer, scoring, model choice and upgrade decision. We charged the median observed duration for that prompt across its replays. The p95 uses all 1,569 timed observations per model or training seed. GPU batch embeddings are cached by prompt digest, encoder revision and preprocessing for offline scoring. Each timed request recomputed its features. Cold startup and network transport are outside these measurements.
- **Resource use.** The RTX 4050 run used CPU IDs 0, 2, 4 and 6. Loading the encoder and building the cache took 34.35 s. The semantic measurement phase took 24.38 s wall time and 22.55 s process CPU time, including warmups. PyTorch peaked at 234.96 MiB allocated and 324 MiB reserved, below the 4.5 GiB limit. Whole-device memory use at the end was 1,414.5 MiB. This final snapshot is separate from the allocator peaks.

[Settings](../../configs/v2/semantics.toml) · [Timing and calibration summary](semantics.json) · [840 replay rows](semantic_orders.csv) · [Calibration by probability bin](semantic_calibration.csv)

## Week 4 · Did accounting for queues help?

**Yes in the primary validation simulation.** At 10 requests/s on average and two slots per model, the queue-aware policy gained **5.40 percentage points** over the stronger control, or about 28 additional correct, timely results per 523 submissions. It beat that control in 30 of 30 paired streams. The 95% paired bootstrap interval was **+4.75 to +6.12 points**. All 810 replays across nine scenarios respected the credit and upgrade limits.

| Mean per primary stream | Fixed | Least loaded | Queue-aware |
|---|---:|---:|---:|
| Correct within 502 ms | 57.88% | 60.86% | **66.27%** |
| Correct on time per simulated second | 5.66 | 5.95 | **6.48** |
| Expired before starting | 6.33 | 0.77 | 0.37 |
| Timed out after starting | 152.00 | 125.47 | 95.23 |
| Wrong answers within the deadline | 61.97 | 78.47 | 80.83 |
| Mean queue wait | 93.60 ms | **36.80 ms** | 44.59 ms |
| Client p95 / p99 | 502 / 502 ms | 502 / 502 ms | 502 / 502 ms |
| Occupied worker time after deadline | 11.37 s | 9.76 s | 6.30 s |
| Credits spent out of 835 | 828.67 | 834.23 | 834.63 |
| Credits per correct, on-time answer | 2.74 | 2.62 | **2.41** |

The queue-aware policy waited 7.79 ms longer on average than least-loaded routing. It selected Llama for 142.37 premium calls per stream versus 102.20 for least-loaded routing. It had roughly 30 fewer running timeouts and 2.37 more wrong answers. The measured benefit was additional useful completions. Client tail latency remained capped by the timeout.

![Paired changes in on-time correctness across nine simulated conditions](queue_effects.svg)

The chart uses the same comparator in every scenario. Under bursts of 10, the gain was only +0.31 points with an interval of −0.43 to +1.09. At 20 requests/s, the gain was +1.98 points, just below the practical target. At four slots per model, the fixed policy reached 74.12% against 74.30% for queue-aware routing. A large difference from least-loaded routing in that scenario overstates the benefit over the best available alternative.

### How the simulation works

1. Each traffic seed supplies a prompt permutation and exponential interarrival times. The policies share arrivals, candidate outcomes and routing overhead. The fixed policy uses the original gain rule. Least-loaded preserves its price-tier decision and chooses the shortest queue, breaking ties by occupied slots and then predicted success.
2. The queue-aware policy predicts when a slot will be available using visible ages, queue positions, deadlines, slot counts and fit-only service histories. Per-model logistic forecasts at ten deadlines from 100 through 502 ms estimate success in the remaining time. Interpolation respects monotonicity and retains the 502 ms forecast. The same streaming upgrade rule applies to the resulting probabilities.
3. Every policy pays the measured per-prompt numeric routing time plus a common 0.25 ms simulation allowance. A separate check over five primary seeds measured p95 grid evaluation and scheduling below 0.08 ms for each policy on this machine. No HTTP or database latency was simulated.
4. Every submission reserves a base credit. Enqueue reserves its chosen price, expiry releases that reservation and issue charges once. Expired queued jobs cost nothing. Running jobs can occupy a slot for up to 100 ms after timeout until cancellation or completion, whichever comes first. The customer deadline stays fixed. No retry is allowed here.
5. Each stress case changes one factor. In particular, without cancellation the queue-aware score fell to 44.79%. Immediate cancellation raised it to 67.81%. The primary 100 ms delay is an assumption. Historical LLM times may already include provider queueing.

### Confidence and freeze

The 10,000 bootstrap draws resampled complete paired traffic seeds. The interval describes traffic variation on this validation set, conditional on the chosen models, comparator and timing assumptions. These are the same 523 prompts in each run. Least-loaded was selected on validation and the primary pilot passed the proposed criteria of +2 points, an interval above zero and no budget violations.

The [frozen week 5 comparison](../../configs/v2/frozen_queue.toml) locks the numeric scorer, four models, gain rule, least-loaded control, grid, accounting, workload and separate traffic seeds. Pilot seeds were 41000–41029. Seeds 81000–81029 remain unused. Neither the previous official multiple-choice evaluation nor the reserved GSM8K outcomes were opened for these experiments. No live broker scalability claim follows from this simulation.

[Scenario settings](../../configs/v2/queues.toml) · [Pilot receipt](queue_protocol.json) · [All 810 streams](queue_runs.csv) · [Scenario summaries](queue_pilot.json) · [Scheduling overhead and serial parity](dispatch.json)

## Reproduce from the project root

Start with the [week 2 setup](DECISION.md). Use a separate Python 3.12 interpreter for the [PyTorch dependencies](../../configs/v2/requirements-torch.txt). The commands below assume that `python` points to that interpreter. The project environment remains separate. If necessary, substitute the full path of the PyTorch interpreter after `--torch-python`.

```powershell
.\.venv\Scripts\python.exe -m agenthub semantics --torch-python python --fetch
.\.venv\Scripts\python.exe -m agenthub queues
.\.venv\Scripts\python.exe -m pytest -q
```

The first command fetches only missing, checksum-pinned model files. Omit `--fetch` for offline use after setup. GPU inference uses CUDA when available, with CPU fallback. Rerunning the commands regenerates measurements under `reports/v2/` and local data under `data/local/v2/`. Save the original measurements first when comparing devices. Timing varies with hardware and load. The frozen config stays separate. With unchanged timing inputs, a second queue run reproduced the pilot receipt and output hashes exactly.
