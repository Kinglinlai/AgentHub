# Week 7 | Broker reliability and recovery

**The broker passed the local demonstration targets.** All 600 submitted tasks reached one durable terminal outcome across three clean runs and three fault runs. Six deliberately incorrect responses were detected. The remaining 594 tasks returned the expected answer. The slowest complete demo took **11.859 seconds** and the largest sampled demo process tree used **176.49 MiB**.

## Live service

The requester submitted 50 summations and 50 sorting jobs in each run, in batches of up to ten. Three independent worker processes used loopback HTTP. Each run used a new SQLite database. Only the test harness used process pipes to pause workers and control exactly when to inject faults. A separate unattended worker test registered after its requester submitted and disconnected.

| Across three runs per condition | Clean | Faults injected |
|---|---:|---:|
| Unique task IDs and terminal outcomes | 300 | 300 |
| Verified correct results | 300 | 294 |
| Injected wrong answers correctly identified | 0 | 6 of 6 |
| Attempts, debits and feedback events, each | 300 | 306 |
| Credits spent / available | 300 / 300 | 306 / 306 |
| Duplicate terminal records or unresolved tasks | 0 | 0 |
| Per-task or global budget overruns | 0 | 0 |

The six extra charges correspond to six legitimate retries. Each timed-out attempt incurred one charge. After shutdown, the demo checked SQLite integrity and foreign keys, joined attempts to debits and feedback, and compared all task IDs and outcomes with receipts retrieved over HTTP.

### What failed and how it recovered

| Fault | Observations across the three fault runs |
|---|---|
| Broker killed after committing a charge and before delivery | All three original receipts survived. Each first attempt had no claim, timed out once and was followed by one successful retry. |
| Worker killed after claiming work | All three tasks succeeded on another worker. The original result was rejected with HTTP 409 when submitted after recovery. |
| Duplicate requests and replies | Nine duplicate submissions returned the original receipt. Nine duplicate replies returned the original resolution without further charges or feedback. |
| Conflicting request payload | All nine conflicting submissions returned HTTP 409. |
| Two simultaneous requests for one credit | In each of three separate race tests one succeeded and one was rejected. These six requests are outside the 600-task totals. |

A restart was initiated **after** waiting for the 1,500 ms attempt timeout to expire. This intentionally exercises recovery of overdue work. Restart time includes launching the replacement process, reopening storage, replaying feedback and answering the health check. Task recovery time includes the deliberate wait. A recovered service must be started externally. There is no automatic supervisor.

| Fault run | Broker restart | Interrupted task, submission to completion | Lost worker task, submission to completion | Median / p95 across 100 tasks |
|---|---:|---:|---:|---:|
| [1](demo/run1/fault.csv) | 485 ms | 2,024 ms | 1,535 ms | 48 / 83 ms |
| [2](demo/run2/fault.csv) | 467 ms | 2,002 ms | 1,535 ms | 44 / 65 ms |
| [3](demo/run3/fault.csv) | 507 ms | 2,044 ms | 1,555 ms | 56 / 127 ms |

Median and p95 do not show the two interrupted tasks in each run. The worst request took **2.044 seconds**. The wall-clock deadline for the live fault test was 20 seconds. A request with only 502 ms of slack would not survive this retry configuration. The 502 ms target belongs to the separate recorded-model benchmark.

## Resource checks

Windows 11, Python 3.12.2, psutil 7.0.0. The monitor restricted the process tree to logical processors 0 and 1 and checked every sampled process's affinity. No GPU, model endpoint or network download was used.

| Full demo | Total wall time | Peak combined RSS | Live broker peak working set | Live broker CPU time |
|---|---:|---:|---:|---:|
| [1](demo/run1/metrics.json) | 11.008 s | 176.17 MiB | 31.76 MiB | 1.39 s |
| [2](demo/run2/metrics.json) | 10.959 s | 176.44 MiB | 31.74 MiB | 1.45 s |
| [3](demo/run3/metrics.json) | 11.859 s | 176.49 MiB | 31.82 MiB | 1.28 s |
| Target | ≤60 s | ≤512 MiB | — | — |

The monitored interval begins immediately before launching the trial and includes service and worker startup, shutdown, the 100-task fault run, the last-credit test, 40 HTTP replay requests and a 10,000-arrival simulation under four policies. The parent monitor's own initial interpreter startup is outside this interval. Combined RSS includes the monitor and its children. RSS was sampled every 50 ms on average, with a longest gap of 132 ms. Brief spikes can be missed, and shared pages may be counted more than once. Live broker CPU time sums both broker processes just before stopping them. The broker working set is the larger Windows peak for those two processes.

The clean control only ran the 100 live tasks. Total time ranged from 3.408 to 3.460 seconds. Peak combined RSS was 176.63 MiB. Clean task p95 ranged from 71 to 105 ms. [Clean measurements](control/resources.json) · [Full demo measurements](demo/resources.json)

## Trained router and simulation checks

The broker served 40 cached development prompts per run through two replay workers. Across 120 requests, route, charge, reward, deadline status and virtual elapsed time matched standalone inference every time. Each run spent 64 credits, selected 12 premium calls and recorded 26 successes, eight wrong answers and six late responses. These are recorded model outcomes. Their 18.098 seconds of cumulative virtual time are separate from HTTP wall time. [Example replay trace](demo/run1/benchmark.csv)

The synthetic comparison used seed 7000 and four policies on the same 10,000 arrivals. All twelve policy runs reproduced the [week 5 ledger](../study/simulation.csv).

## Decision and limits

Proceed to packaging the local project. Keep the reliability claim limited to the tested failures. This service guarantees a single recorded outcome under its contract. Execution can repeat after a timeout, so tasks must be side-effect free. The harness did not measure sustained production load, power loss, storage corruption, or multiple broker writers. The service is intended for a trusted machine and exposes no authentication layer.

[Service contract and commands](../../SERVICE.md) · [Clean traces 1](control/run1/clean.csv) · [2](control/run2/clean.csv) · [3](control/run3/clean.csv)
