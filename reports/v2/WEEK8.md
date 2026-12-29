# AgentHub v2 | Week 8 release

**Lead with the scheduling experiment and the measured SQLite optimization.** The clean rebuild reproduced the choices of model pool, scorer and queue policy. The strongest claim for an ML engineering interview is the paired routing improvement. For an infrastructure interview, start with the reduction in broker CPU time and explain the 80/s qualification rule.

[Interactive case study](AgentHub.html) · [90-second walkthrough](../../WALKTHROUGH.md) · [Résumé options and role assessment](../../career/RESUME.md) · [Interview questions](../../career/INTERVIEW.md)

## What reproduced

| Experiment | Published result | Clean repeat |
|---|---|---|
| Two-model held-out replay | 57.10% trained vs 55.74% length, 3,440 credits each | Same ledgers and charts |
| Pool selection on validation | Four and eight tied at 74.97% under predicted-gain pacing | Same selection, predictions and upgrade ledgers |
| Encoding cost on validation | 74.57% numeric vs 60.79% with MiniLM | 74.57% vs 64.30%, numeric retained |
| Queue simulation, validation pilot | +5.40 percentage points vs least-loaded | +5.41 points |
| Queue simulation, 30 reserved traffic pairs | +9.62 points, 95% interval +9.24 to +10.01 | +9.62 points, same rounded interval, 30 wins |
| Unqueued GSM8K, 500 questions | +19.76 points vs Qwen–Llama | Identical ledger and 1,000 paired draws |
| Virtual HTTP replay, primary and bursts | 4,300 decisions, no mismatch | 4,300 decisions, no mismatch against fresh offline traces |
| Measured indexed crash tests | 14/36 in-flight sorts timed out | 18/36 timed out, all charges reconciled |

The **40 designated deterministic files matched byte for byte**. These include the [original 27](../reproduction/checksums.sha256), seven pool reports, five local artifacts used by the frozen protocol and the week 5 coverage audit. Six additional checks also matched on this machine, including embeddings, fitted heads, semantic calibration and transfer results. The [rebuild record](week8/rebuild.json) includes file digests, trial metrics, timings, device information and checks from the fresh run.

The live CPU timings were measured again. Different overhead moved a few simulated decisions near deadlines. The fresh burst trace expired 202 tasks before issue versus 200 originally, and used 3,238 versus 3,240 credits. Both HTTP runs reproduced their corresponding offline outcomes exactly. The transfer evaluation selected Gemma and Llama exclusively, so its gain does not establish an advantage from switching among four models on math requests.

**Evaluation boundary.** Only the original held-out comparison used the 2,150 multiple-choice prompts as new examples. The simulation estimates traffic effects on those same prompts, with a shared cap and different realized spend. At 20 simulated requests/s, on-time success fell to 29.73%. The GSM8K deadline was 5.942 s and the transfer test had no queue. Model responses came from xRouteBench. No live LLM inference or real API spending was measured.

## Figures and demonstrations

| Figure | Reading guide |
|---|---|
| [Quality versus spend](week8/spend.svg) | Compare actual experimental credits across five budget caps. The trained policy lost by 0.23 points at the full cap. |
| [Pool-size comparison](week8/pool.svg) | Length pacing scored 75.04% with four models. The 74.97% trained-gain result does not beat that control. |
| [Offered rate and p95](week8/latency.svg) · [Useful throughput and p95](week8/useful.svg) | Switch axes in the case study. Each point comes from one clean run. The paired boundary test determined the qualifying rate. |
| [Timeout and slot release](week8/release.svg) | In an actual session trace, the first attempt recorded a timeout at 702 ms. Acknowledgment allowed reuse at 892 ms. |

## Measured HTTP service

The [original load study](WEEK7.md) used five alternating pairs at each boundary, including a warmup before each 60-second window. A trial requires at least 99% correct answers within one second, p95 at most 500 ms, stable backlog, timely sends and correct accounting. The original qualified at 40/s and the indexed broker at 80/s. At 80/s the indexed path returned all 24,000 scheduled answers on time, with median p95 of 393 ms, a peak 98.50 MiB combined working set and four passes. One missed the backlog criterion. The 4.15% latency reduction at 40/s missed the 20% target. Doubling the highest qualifying rate cleared the alternative 25% target.

The clean sweep used the same arithmetic workload and four physical CPU cores, a new database per trial, 10 logical workers and 100 slots. The original ran first at each rate. Each point is one diagnostic repeat. These runs do not replace the five-pair decision or locate a precise capacity ceiling. [Fresh sweep ledger](week8/sweep.csv) · [Original 33-trial ledger](week7/load.csv)

| Offered tasks/s | Original on time | Indexed on time | Original p95 | Indexed p95 | Original broker CPU | Indexed broker CPU |
|---:|---:|---:|---:|---:|---:|---:|
| 5 | 100% | 100% | 349 ms | 348 ms | 4.94 s | 3.28 s |
| 10 | 100% | 100% | 355 ms | 348 ms | 5.59 s | 5.02 s |
| 20 | 100% | 100% | 353 ms | 353 ms | 11.11 s | 6.48 s |
| 40 | 100% | 100% | 369 ms | 363 ms | 25.14 s | 12.25 s |
| 80 | 36.33% | 98.63% | 1,273 ms | 422 ms | 51.88 s | 29.94 s |

**The 40/s CPU improvement repeated.** In the five paired week 7 trials, median broker CPU time fell from 33.05 to 15.67 seconds per 60-second measurement window. In the fresh sweep it fell from 25.14 to 12.25 seconds. At that rate both implementations returned all 2,400 measured tasks on time in every trial. The smaller change in client p95 is consistent with a workload that includes 200 ms polling pauses and 20–40 ms worker delays.

**The first clean indexed run missed the 80/s quality threshold.** Although p95 was below 500 ms, only 4,734 of 4,800 submissions returned correctly on time. Send lag p95 was 2.27 ms. We retained this valid failure and added four more matched pairs using the original settings and alternating order. This follow-up was prompted by the miss. It is separate from the original decision. [All five clean pairs](week8/boundary.csv)

| Clean 80/s pairs | Original | Indexed |
|---|---:|---:|
| Passing trials | 0/5 | **4/5** |
| Observed correct replies within 1 s | 4,135 / 24,000 | **23,934 / 24,000** |
| Median per-trial p95 | 1,288 ms | **388 ms** |
| Maximum combined RSS | 96.26 MiB | 98.30 MiB |

All four additional indexed runs passed, with no missed answers. The original control failed all five trials at this rate. The generator kept pace in every clean comparison and the databases reconciled. The 80/s result qualified again by the predefined rule. A claim of universal 100% success would be incorrect. The full cancellation protocol was exercised in the separate recovery trials. The service ran locally with four CPU cores and simulated worker delays, so these rates apply to this controlled setup.

## Recovery and resource checks

Each fresh indexed recovery run stopped the broker with assigned work, killed a worker during cancellation, restarted with a quarantined slot, retried a paid task and raced two requests for the last credit. Across the three runs, all 345 IDs reached one terminal state, with 345 debits and feedback events. There were three final-credit rejections and three paid retries. All 288 background sorts submitted after restart succeeded. Pre-crash sort timeouts varied from 6 to 12 to 0 of 12. The median first restart was 568 ms against a 700 ms attempt window. Durable bookkeeping does not guarantee meeting that deadline.

The three full runs of the original `demo --offline` took **14.909, 13.012 and 13.008 s**. Their peak simultaneous process-tree working sets were **173.96, 173.31 and 173.79 MiB**, under 60 s and 512 MiB in every run. Each reconciled 100 live arithmetic tasks, including two deliberate wrong answers, with 102 charged attempts, zero unresolved tasks and 40 matching cached HTTP decisions. The original demo uses 20 s deadlines. The clean build limited it to IDs 0 and 2 within the four-core mask. Preserve the [original two-logical-CPU results](../broker/RESULTS.md) separately.

| Fresh stage | Wall time | Sampled peak process-tree RSS |
|---|---:|---:|
| Original training and validation | 27.94 s | 118.18 MiB |
| Original official study, bootstrap and simulation | 217.57 s | 138.69 MiB |
| Pool study | 43.21 s | 196.67 MiB |
| Encoder and neural comparisons | 76.43 s | 1,395.96 MiB |
| Queue validation | 20.84 s | 120.37 MiB |
| Locked evaluation and transfer bootstrap | 204.59 s | 142.27 MiB |
| Named HTTP replay | 31.05 s | 181.30 MiB |

The stage sampler used 200 ms intervals. The original demo monitor sampled every 50 ms and provided the per-run peaks above. Peak PyTorch allocations were 234.96 MiB on the RTX 4050 Laptop GPU, with 324 MiB reserved. Training and GPU validation have separate resource budgets from the lightweight demo. The sweep uses no GPU. RSS samples can miss brief peaks.

## Release checks

All **112 tests passed** in the project checkout. In a fresh extraction of the source ZIP, 108 passed and four skipped because they required local data or fitted artifacts. After supplying the rebuilt inputs, all 112 passed there too. With Python site packages disabled, the fixture ran and both standalone HTML reports and all five week 8 SVGs regenerated byte for byte. In headless Chrome, all nine workload selections and both chart views worked at window widths of 390 and 1,360 pixels, with no horizontal page overflow.

## Rebuild from an extracted checkout

The release archive contains source, configuration, tests, aggregate evidence and the two standalone case studies. Raw data, prompt-level local caches, databases, model weights and virtual environments are excluded.

For a 10-request synthetic demonstration on Python 3.12 without installing dependencies, run the following commands from the checkout root.

```powershell
Push-Location src
python -m agenthub fixture
Pop-Location
```

For the included reports, follow the [Python environment setup](../../README.md). From the root, regenerate the figures, run the tests and create a fresh source ZIP.

```powershell
.\.venv\Scripts\python.exe -m agenthub showcase
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/release.py --archive
```

For a full independent rebuild, first obtain the [pinned raw inputs](../../data/README.md) and [local encoder files](WEEK4.md) through the documented preparation and semantic setup. Have the separate PyTorch interpreter ready. The commands below assume `python` resolves to that interpreter. They use a new Python 3.12 project environment and a new directory under `build`. Use a fresh directory name on subsequent runs. Allow roughly 12 minutes for the full five-rate sweep and 10 more for the four additional pairs at 80/s. The [repeat script](../../scripts/repeat_boundary.py) keeps the first 80/s pair and alternates the order for the remaining trials.

```powershell
$torch = (Get-Command python).Source
python -m venv build/release-env
.\build\release-env\Scripts\python.exe -m pip install -r requirements.lock
.\build\release-env\Scripts\python.exe -m pip check
.\build\release-env\Scripts\python.exe scripts/rebuild.py build/recheck --torch-python $torch --measure
.\build\release-env\Scripts\python.exe scripts/repeat_boundary.py build/recheck
.\build\release-env\Scripts\python.exe scripts/release.py --verify build/recheck
```

The [rebuild script](../../scripts/rebuild.py) stages a separate source tree and uses its `src` on the module path. The [verification command](../../scripts/release.py) compares against the original checkout and regenerates the clean-run records, sweep and figures. Preserve the bundled reports before replacing them with a new set of measurements. Use `--resume` on the rebuild script only with an interrupted scratch directory from the same run. Fixed Windows CPU IDs and byte-level checks target the reference environment. Wall time, exact timings, hardware-specific arithmetic and SQLite formats can vary elsewhere.

**What was clean.** The verification used a fresh Python 3.12.2 environment installed from locally cached locked packages. A separate existing PyTorch 2.8.0+cu126 interpreter ran the optional GPU stages with the pinned MiniLM weights and an empty embedding cache. The original two Parquet files were reused. The four historical HTTP traces were supplied to the reporting and regression checks. No fitted router, split manifest, embeddings, timing cache or broker database was brought into the rebuild. The first pool check identified a missing historical trace, so the staging list was corrected and the run resumed at the pool check. The [full earlier study](../REPRODUCIBILITY.md) remains available. Data downloads and a new CUDA installation were outside this offline check.
