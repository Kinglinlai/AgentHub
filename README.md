# AgentHub | Routing under a deadline

**Can a router deliver more correct answers before the deadline when upgrades and worker slots are scarce?** AgentHub estimates the value of each upgrade, accounts for queued work and keeps a durable ledger of assignment, payment and recovery.

[Interactive offline case study](reports/v2/AgentHub.html) · [90-second walkthrough](WALKTHROUGH.md) · [Clean rebuild and limits](reports/v2/WEEK8.md) · [Service guide](SERVICE.md)

Download or open the HTML file locally. It contains the figures and a nine-scenario queue comparison. No server, network or API key is required.

## Try the scheduler in seconds

With Python 3.12 and the source checkout, the fixture uses only the standard library.

```powershell
Push-Location src
python -m agenthub fixture
Pop-Location
```

Ten synthetic arrivals exercise four named workers, a premium quota and delayed cancellation. Request 0 times out at 502 ms. Its worker remains occupied until 602 ms, when request 4 can start. The command checks every SQLite decision against offline replay. The fixture illustrates the mechanism. The study results below come from separate experiments.

## Evidence at a glance

| Experiment | Observed result | What it supports |
|---|---|---|
| [Recorded two-model test](reports/study/RESULTS.md) | **57.10% vs 55.74%** within 502 ms at equal spend across 30 orders of 2,150 held-out prompts. | A 1.36-point average gain against prompt length. Only one order reached the two-point target. |
| [Candidate pools](reports/v2/DECISION.md) | **74.97% with four** vs 68.90% for the selected pair on 523 validation prompts. Eight tied four. | Four was the smallest competitive planned pool. An earlier exploratory official replay slightly favored the pair. |
| [Uncached scoring](reports/v2/WEEK4.md) | **74.57% numeric vs 60.79% with MiniLM** on validation. | Retain numeric heads. A fresh CUDA run also favored numeric scoring. |
| [Simulated queues](reports/v2/WEEK5.md) | **58.12% vs 48.50%** for least-loaded routing. The paired 95% interval for the gain was +9.24 to +10.01 points. | At 10 arrivals/s and two slots per model, the queue-aware policy won all 30 new traffic pairs on previously seen prompts. |
| [Separate GSM8K transfer](reports/v2/week5/transfer.json) | **52.91% vs 33.15%** for Qwen–Llama on 500 unused prompts, unqueued at 5.942 s. | The candidate chose only Gemma and Llama. Standard-model choice mattered. |
| [Local HTTP capacity](reports/v2/WEEK7.md) | **40 → 80 arithmetic tasks/s** on four cores after indexing pending work. Four of five indexed trials passed at 80/s in each build. | Median broker CPU time fell 53% at 40/s. These were actual sums and sorts. |
| [Crash and replay checks](reports/v2/week7/parity.json) | **4,300 virtual routing decisions** matched offline. All charges reconciled in six separate HTTP fault trials. | Durable state and delayed release survived restart. Fourteen of 36 in-flight sort attempts timed out in the indexed trials. |

At 20 simulated model requests/s, on-time correctness fell to 29.73%. At 40 live arithmetic tasks/s, the index reduced p95 by only 4.15%. These results are conditional on their workloads. No live LLM inference, paid endpoints or cross-machine deployment were measured.

### How much do prompt predictions add?

**The trained router delivered about 77 more correct answers by the deadline per 2,150 requests than the strongest prompt-free rule.** We compared 13 simple rules on the original traffic and selected a lookup table that estimates how often each model answered correctly within the remaining time. On 30 fresh simulated traffic streams, the router beat it in all 30 pairs by **3.56 percentage points** on average (paired 95% interval **+3.17 to +3.94**). Mean spend differed by 0.40 credits under a 3,440-credit cap.

| Policy at 10 requests/s | Correct within 502 ms | Median routing time |
|---|---:|---:|
| Uniform random | 36.89% | 3 µs |
| Round robin | 41.58% | 5 µs |
| Shortest queue across affordable models | 43.87% | 5 µs |
| Original least-loaded with learned tier selection | 48.43% | 167 µs |
| Shortest expected completion with quota pacing | 49.71% | 11 µs |
| Historical deadline lookup | **54.57%** | **27 µs** |
| Trained queue-aware router | **58.13%** | **194 µs** |

The fresh runs reused the same recorded prompts, with two slots per model and 100 ms cancellation delay. Charging each rule its measured routing time instead of the shared allowance left a **3.49-point** lead. **The lookup won under heavier contention** by 1.42 points at 20 requests/s and 2.21 points with one slot per model. The original 9.62-point gain above remains specific to the week 5 least-loaded comparison.

[All 17 policies, confidence intervals and stress tests](reports/v2/BASELINES.md) · [Per-stream results](reports/v2/baselines/runs.csv)

## How it works

1. **Fit a model per worker.** [Numeric logistic heads](src/agenthub/experiments/pool_replay.py) predict the probability of a correct answer by several deadlines. Model parameters use 2,088 fit prompts. Validation selects the candidate pool and calibrates the upgrade cutoff.
2. **Schedule against remaining time.** The [scheduler](src/agenthub/experiments/queueing.py) estimates waits from visible queues, active slot ages and historical service times. It compares the best standard and premium predictions after accounting for queueing. Reserve credits on enqueue, release on expiry and debit once at issue.
3. **Reconcile live operations.** A [single SQLite writer](src/agenthub/service/broker.py) persists assignments, charges, outcomes and policy feedback. The [pending index](src/agenthub/service/indexed.py) rebuilds from committed state. [Worker sessions](src/agenthub/service/managed.py) keep timed-out work occupied until cancellation is acknowledged or a fresh registration replaces a lost worker.

The [original two-model case study](reports/AgentHub.html) includes a successful upgrade, a missed deadline and a controlled slowdown. Adaptive updates gained 2.90 points during the slowdown and lost 0.32 points on stable traces. The fixed router remains the default. [Original recovery traces](reports/broker/RESULTS.md) · [Original rebuild](reports/REPRODUCIBILITY.md)

## Run on Windows with Python 3.12

From the project root, create an environment once. The locked dependencies cover training, the service and tests. No CUDA, API keys or hosted model are needed.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
```

### Try it without benchmark data

```powershell
.\.venv\Scripts\python.exe -m agenthub report
.\.venv\Scripts\python.exe -m agenthub demo --offline --control
.\.venv\Scripts\python.exe -m pytest -q
```

`report` rebuilds the standalone case study and figures using the included ledgers and reference traces. The control starts local worker processes and runs 100 clean tasks. Tests that need a trained cache skip until development is complete.

### Reproduce the experiments

```powershell
.\.venv\Scripts\python.exe -m agenthub prepare
.\.venv\Scripts\python.exe -m agenthub pilot
.\.venv\Scripts\python.exe -m agenthub develop
.\.venv\Scripts\python.exe -m agenthub study --config configs/frozen.toml
.\.venv\Scripts\python.exe -m agenthub report --refresh-examples
.\.venv\Scripts\python.exe -m pytest -q
```

`prepare` downloads two pinned public files on first use. Use `prepare --offline` with cached files. The pilot and development commands use development outcomes only. The study verifies the frozen inputs before scoring official test outcomes and running the simulation. Allow several minutes. Platform-dependent numeric differences can cause the model checksum check to fail. Keep the original settings and results when investigating a mismatch.

### Run the full offline demo after development

```powershell
.\.venv\Scripts\python.exe -m agenthub demo --offline
```

The demo intentionally stops and restarts isolated processes, checks for double charges and stale replies, serves 40 cached requests and runs four policies on 10,000 simulated arrivals. New measurements go to `data/local/measurements/`, separate from the reference traces. The three reference demos took 10.96–11.86 seconds on two logical CPUs with a maximum sampled process-tree RSS of 176.49 MiB. [Service contract and commands](SERVICE.md)

### Reproduce v2 weeks 1–2

After preparation and development, run the following from the checkout root. The command checks original results against the included ledgers, then selects the pair and pool on validation. Add `--audit-only` to stop after the data and regression checks.

```powershell
.\.venv\Scripts\python.exe -m agenthub pools
```

The [v2 registry](configs/v2/pools.toml) defines candidate prices and the four CPU IDs used on the reference laptop. Results go to [reports/v2](reports/v2/) and local artifacts to `data/local/v2/`. The week 1 audit checks GSM8K test identities and coverage only. Week 5 opens the reserved outcomes.

### Reproduce v2 weeks 3–4

Use the [semantic and queue pilot instructions](reports/v2/WEEK4.md) after running `pools`. The `semantics` command uses a separate PyTorch interpreter and a pinned MiniLM encoder. The `queues` command uses the saved timing profile with the project environment, and checks serial parity and scheduling overhead. Both commands use development prompts only.

### Reproduce v2 week 5

After weeks 1–4, use the project environment to run the [frozen queue comparison](configs/v2/frozen_queue.toml) and [separate transfer protocol](configs/v2/week5.toml). The first run measures numeric overhead on the CPU. Repeat runs reuse the local timing cache. See the [decision memo](reports/v2/WEEK5.md) for inputs, uncertainty and limitations.

```powershell
.\.venv\Scripts\python.exe -m agenthub evaluate-v2
.\.venv\Scripts\python.exe -m pytest -q
```

### Reproduce the additional routing benchmarks

After `evaluate-v2`, run the following from the checkout root. The first command checks the 90 original primary results before generating any new traffic. It writes a separate [benchmark ledger](reports/v2/baselines/). The second refreshes the offline case study.

```powershell
.\.venv\Scripts\python.exe -m agenthub baselines
.\.venv\Scripts\python.exe -m agenthub showcase
```

### Reproduce v2 weeks 6–7

See the [live study](reports/v2/WEEK7.md) for the full commands, trial lengths and acceptance criteria. Use the [service guide](SERVICE.md) for the new worker sessions. These short checks use temporary local databases and stop only their own test processes. Named replay needs the week 5 cache. The arithmetic checks need no model data.

```powershell
.\.venv\Scripts\python.exe -m agenthub replay-v2
.\.venv\Scripts\python.exe -m agenthub faults-v2 --indexed --runs 3
.\.venv\Scripts\python.exe -m agenthub.load.run paired --rates 5 --smoke
```

### Reproduce v2 week 8

```powershell
.\.venv\Scripts\python.exe -m agenthub fixture
.\.venv\Scripts\python.exe -m agenthub showcase
.\.venv\Scripts\python.exe scripts/release.py --archive
```

The showcase regenerates five SVGs and the interactive report using the included aggregate results. The [release instructions](reports/v2/WEEK8.md) also cover the clean training and replay build, fresh five-rate sweep and isolated archive check.

## Evidence and implementation

- [Data provenance and exclusions](data/README.md) · [Input audit](reports/audit.json) · [Feasibility](reports/FEASIBILITY.md)
- [Model selection](reports/development/DECISION.md) · [Test protocol](configs/study.toml) · [Calibration](reports/study/calibration.svg)
- [Static runs](reports/study/static.csv) · [Online runs](reports/study/online.csv) · [Synthetic runs](reports/study/simulation.csv)
- [Fault injection](src/agenthub/demo/scenarios.py) · [Resource monitoring](src/agenthub/demo/monitor.py) · [Tests](tests/)
