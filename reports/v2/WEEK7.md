# AgentHub v2 | Weeks 6–7 broker decision

**Keep the pending-attempt index.** It doubled the highest qualifying rate on the tested grid from **40 to 80 submissions/s**. At 40/s median p95 fell only 4.15%, from 380.80 to 365.00 ms. The throughput improvement cleared the 25% target. At the common sustainable rate the latency improvement fell short of the separate 20% target.

The benchmark used actual loopback HTTP, SQLite, arithmetic workers and client polling. Named models were replayed separately against a virtual clock. The results describe this laptop, price schedule, worker delay and client behavior. They do not establish a ceiling above 80/s, live LLM throughput or networked cluster capacity.

| Offered per second | Implementation | Passing trials | Median useful results/s | Median p95 | Median broker CPU in 60 s |
|---:|---|---:|---:|---:|---:|
| 40 | Original | 4/5 | 40.00 | 381 ms | 33.05 s |
| 40 | Indexed | 5/5 | 40.00 | 365 ms | 15.67 s |
| 80 | Original | 0/5 | 7.28 | 1,346 ms | 52.36 s |
| 80 | Indexed | 4/5 | 80.00 | 393 ms | 31.48 s |

A rate qualifies when at least four of five trials pass. All 40/s answers were correct and observed on time. The original implementation failed one 40/s trial on backlog alone (+1.9 tasks). All 20 boundary trials passed generator and accounting checks. The [decision file](week7/decision.json) records the passing counts and performance decision. The [trial table](week7/load.csv) includes scheduling lag, utilization, resource measurements and operation timings.

## How the live comparison works

The [load configuration](../../configs/v2/load.toml) fixes loopback HTTP, a single SQLite writer, full WAL synchronization, a fresh database per trial and one logical processor on each of four physical cores (IDs 0, 2, 4, 6). The generator and multiplexed workers share one Python process. The broker runs in a second process. Both inherit the affinity mask, sampled every 200 ms. The laptop GPU is unused.

The generator schedules requests at fixed intervals independently of previous replies. It alternates sums and sorts over 32 integers, with worker sleeps of 20 and 40 ms respectively. Ten logical workers share 100 slots. Workers poll again immediately after receiving a task, pause 200 ms after an empty claim and renew 30 s leases every 10 s. The requester checks status every 100 ms. Credit supply is twice the number of submissions with a one-credit task cap. This isolates throughput from retries and budget exhaustion.

Each trial uses 10 s of warmup, 60 s of measurement and a bounded drain. The report counts a success only when the requester observes the right answer within 1 s of the **scheduled** submission. All scheduled tasks stay in the denominator. A request with no observed resolution contributes 1 s to latency percentiles. Late observations retain their actual latency. This convention makes percentiles during overload approximate. It does not hide misses from the success count.

A trial passes with at least 99% correct by deadline, p95 at most 500 ms, p95 send lag at most 25 ms, all submissions scheduled, a reconciled ledger and stable backlog. We sample unfinished database tasks once per second. The last ten samples may average at most one task above the first ten. This includes assigned work awaiting worker pickup. The separate queue measure counts tasks still waiting for assignment. Neither captures clients waiting for an HTTP connection.

The first screening sweep passed 5, 10, 20 and 40 submissions/s at 100% on-time correctness. Respective p95 latencies were 350, 356, 357 and 387 ms. At 80/s the initial 32 sending threads stalled behind outstanding HTTP calls, with 762 ms p95 send lag. We excluded this generator-limited trial from the decision. The repeated comparisons allow a sending thread for each arrival during the two-second HTTP timeout plus 16 spare threads. All other workload settings stayed fixed. We alternated which implementation ran first across five pairs at each tested boundary.

## Why the pending index helped

The original `pending` view joins historical attempts to feedback to find outstanding work. SQLite’s plan scanned the attempts table for expiry checks on each HTTP operation and timer tick. At 40/s in the screening run those checks took 18.15 s, compared with 3.11 s for dispatch. The [candidate](../../src/agenthub/service/indexed.py) keeps a temporary table of outstanding attempts indexed by expiry and worker. SQLite triggers update it within each issue, claim and feedback transaction. A restart reconstructs it from the original durable view.

At 80/s the median cumulative time in expiry checks fell from **30.01 s to 1.03 s**. Dispatch fell from 7.74 s to 3.88 s. Transaction acquisition p95 stayed near 0.05 ms for both. Commit or rollback time increased from 10.39 s to 14.79 s as the broker processed more work. These profiles span startup through drain and include nested timers, so they cannot be added together. The measured change keeps the original transport, pricing, Thompson sampling, transaction boundaries and durability settings.

| Median per 80/s trial | Original | Indexed |
|---|---:|---:|
| Scheduled submissions in 60 s | 4,800 | 4,800 |
| Submission receipts observed | 4,006 | 4,800 |
| Correct results in SQLite | 563 | 4,800 |
| Correct by deadline at the client | 437 | 4,800 |
| Client p95 / p99 | 1,346 / 1,471 ms | 393 / 414 ms |
| Send lag p95 | 1.59 ms | 2.08 ms |
| Maximum sampled unfinished tasks | 61 | 19 |
| Post-window client drain | 2.02 s | 0.26 s |
| Broker CPU time during measurement | 52.36 s | 31.48 s |
| Generator and worker CPU time | 19.73 s | 31.34 s |
| Peak combined working set | 97.50 MiB | 97.98 MiB |
| Peak thread count across both processes | 238 | 112 |
| Peak SQLite files including WAL and shared memory | 5.64 MiB | 6.34 MiB |
| Growth from end of warmup to peak | 1.30 MiB | 1.99 MiB |
| Worker slot occupancy | 44.1% | 13.1% |

CPU seconds are summed across threads. The median total across both processes was 71.48 CPU seconds for the original and 63.42 for the indexed implementation in a 60 s window, about 30% and 26% of the four-core budget. Column medians are computed separately. Peak simultaneous RSS across all five indexed runs was **98.50 MiB**. Worker occupancy measures time from issue through resolution, including pickup and HTTP delays. The original broker kept slots occupied longer under overload while delivering fewer useful answers.

The indexed broker delivered all 24,000 measured answers on time at 80/s. One trial still failed the backlog criterion, with an increase of 1.4 tasks. The other four passed. P95 ranged from 386 to 395 ms. The original broker failed all five, with 8.69% to 24.58% on-time correctness. Timeout errors, failed polls and stale result conflicts all remain visible in the [per-trial diagnostics](week7/trials.json).

## Worker identities at fixed capacity

At 40 submissions/s we kept 100 active slots and changed how many logical identities shared them. The generator multiplexed each identity in a polling thread and shared a bounded pool for replies. There were two processes throughout. The ten-identity row reports medians from the five boundary trials per implementation. Each other count had one full trial per implementation. These single-trial results are descriptive.

| Identities | Slots each | Original p95 | Indexed p95 | Indexed registrations, mean | Indexed claims, mean | Indexed renewals, mean | Indexed peak threads |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 4 | 25 | 377 ms | 357 ms | 2.62 ms | 9.89 ms | 12.07 ms | 53 |
| 10 | 10 | 381 ms | 365 ms | 3.74 ms | 10.84 ms | 12.34 ms | 51 |
| 25 | 4 | 388 ms | 365 ms | 4.74 ms | 11.87 ms | 12.69 ms | 73 |
| 50 | 2 | 435 ms | 375 ms | 3.42 ms | 13.23 ms | 15.90 ms | 97 |
| 100 | 1 | 1,097 ms | 389 ms | 5.02 ms | 16.60 ms | 25.01 ms | 167 |

The indexed broker passed every registry check. At 100 identities the original returned **83.29%** correctly on time, with 340 failed claim calls and 64 submission timeouts across the full trial. It also missed the backlog rule at 50 identities. The indexed broker delivered **100%** on time at both counts. Its claim requests rose from 3,958 at four identities to 33,554 at 100. At 100 identities it used 97.17 MiB peak RSS across both processes. The setup measures registration, matching and polling costs with a fixed supply of slots. It does not model 100 concurrent LLMs or 100 physical worker nodes.

The [CSV](week7/load.csv) includes dispatch time and every operation count. The dispatch timer includes empty checks, so more frequent polling can reduce its per-call percentiles even if total work goes up. The timing table above measures request round trips and includes waiting for the server.

## HTTP replay of the queue-aware model router

The [named-model bridge](../../src/agenthub/service/benchmark.py) supplies the same four model IDs, scores, fit histories and measured routing costs used in week 5. The [HTTP replay broker](../../src/agenthub/service/virtual.py) runs its own transactional event loop. It reserves quota on enqueue, debits at issue and keeps the slot occupied through late work. A request can expire in the queue without a debit. The scheduler sees only active issue times, deadlines, visible queues, predictions and available budget. It cannot read future completion times.

The client submitted tasks in readiness order for week 5 seed 81000, using the original 502 ms model deadline. The test forcibly stopped and restarted the broker after 1,076 submissions in each scenario, then resubmitted the last request. The database restored queue order, reservations, tie-breaking state, occupied slots and past feedback. The [parity checker](../../src/agenthub/load/parity.py) compared each decision and visible queue snapshot with an instrumented offline run. It also checked the selected model, issue, finish and release times, status, debit and terminal counts. There were **zero discrepancies across 4,300 tasks**.

| Scenario | Slots occupied at restart | Issued | Expired in queue | Released after timeout | Correct on time | Credits of 3,440 |
|---|---:|---:|---:|---:|---:|---:|
| Primary | 4 | 2,150 | 0 | 479 | 1,256 | 3,438 |
| Bursts | 6 | 1,950 | 200 | 853 | 897 | 3,240 |

Both runs drained to zero pending attempts and occupied slots. The 4,100 attempts each had a single debit and feedback record. The [parity results](week7/parity.json) include example snapshots. This checks the fidelity of the scheduling and accounting implementation. It does not time real model inference.

## Recovery under load

The [session-aware broker](../../src/agenthub/service/managed.py) tracks worker occupancy separately from client resolution. A claimed attempt that times out creates a durable hold. Only a matching acknowledgment after cancellation or a fresh generation after lease expiry can release that capacity. Old generations cannot renew or clear the replacement’s slots. The original service remains available for legacy workers.

Each [fault trial](../../src/agenthub/load/recovery.py) used a separate database, real worker and broker process termination, 115 task IDs and 115 credits. We killed the broker with twelve paid, unclaimed sort assignments and one claimed sum assignment. Two waves of 48 additional sorts ran alongside cancellation, duplicate delivery, a paid retry and a worker crash during cancellation. A second broker restart tested quarantine. A final two-client race for one credit ended in one success and one rejection in every trial. Task deadlines were 1 s, with a 700 ms attempt limit so a retry could be exercised. The original 20 s demo remains separate.

| Three trials per implementation | Session broker | Session broker with index |
|---|---:|---:|
| First restart, median to server ready | 548 ms | 555 ms |
| Restart with quarantined worker, median | 575 ms | 589 ms |
| Initial sort tasks recovered successfully | 17/36 | 22/36 |
| Initial sort tasks timed out | 19/36 | 14/36 |
| Correct post-restart background tasks | 288/288 | 288/288 |
| Attempt debits / feedback records | 345 / 345 | 345 / 345 |
| Unresolved tasks or early slot reuses | 0 | 0 |

**Durable recovery passed. Deadline continuity remains a limitation.** The indexed broker missed 11, 1 and 2 of the twelve original sort deadlines in its three trials. Restart consumed most of the attempt window. With only three trials and high variation, there is insufficient evidence to attribute better crash recovery to the index. The one-credit sorts could not retry. The separately budgeted retry succeeded in all six runs. The first managed slot stayed occupied for a further 192–204 ms after its expiry in the indexed trials. This includes a deliberate 120 ms wait before acknowledgment.

The first exploratory crash harness expected every paid result to arrive in time and stopped on a stale reply. The revised harness accepts that rejection only after verifying a terminal timeout, acknowledges the stopped work and counts the missed deadline. The deadlines and budget did not change. The six complete runs checked every terminal receipt against SQLite, all per-task charges, foreign keys, database integrity, session releases, duplicate receipts and stale replies. All 690 submitted IDs reconciled, including six rejected race losers. One extra paid retry per trial explains the equal number of attempts and submitted IDs.

[Session trial records](week7/recovery.json) · [Indexed session records and release timelines](week7/recovery_indexed.json) · [Service protocol](../../SERVICE.md)

The capacity experiment changed only the pending index on the original arithmetic service. The fault experiment added session tracking. An 80/s guarantee for workers using the full cancellation protocol would require its own repeated capacity study.

## Checkpoint

Retain the indexed path as an explicit option and keep the original service available. The [load report](week7/trials.json) covers 33 full trials including the excluded screening run. All 33 databases reconciled. The regression suite passed 108 tests. The remaining reliability risk is the small recovery window for short-lived tasks. The 80/s result applies to the arithmetic service under the declared conditions. Week 8 packaging and release work remain pending.

## Reproduce the measurements

Start in the checkout root with the [project environment](../../README.md) and week 5 local artifacts for model replay. The live arithmetic tests use no external network, GPU or model downloads. Close competing load tests. The full sequence below takes roughly 40–45 minutes on the reference laptop, mostly due to the fixed trial windows. Use fresh names for new runs. The command refuses to overwrite an existing trial directory. The aggregate report commands regenerate the published JSON and CSV files.

```powershell
.\.venv\Scripts\python.exe -m agenthub.load.run baseline --name scan2
.\.venv\Scripts\python.exe -m agenthub.load.run paired --rates 80 40 --rounds 5 --name boundary2
.\.venv\Scripts\python.exe -m agenthub faults-v2 --indexed --runs 3
.\.venv\Scripts\python.exe -m agenthub faults-v2 --runs 3
.\.venv\Scripts\python.exe -m agenthub replay-v2
.\.venv\Scripts\python.exe -m agenthub.load.run paired --rates 40 --workers 4 25 50 100 --name registry2
.\.venv\Scripts\python.exe -m agenthub.load.report scan2 boundary2 registry2 --paired boundary2
.\.venv\Scripts\python.exe -m pytest -q
```

The initial automatic sweep stops at the first missed criterion. The current generator includes the sender-capacity correction, so the original generator-limited observation is historical. The explicit rates reproduce the decision grid independently of where a new screening run stops. The report checks SQLite integrity, per-task budgets, receipts, valid answers, recovery invariants and the complete paired trial set before publishing a decision. Hardware, scheduling and filesystem load can change these results.

For the existing local trials, use `python -m agenthub.load.report scan boundary registry --paired boundary`. Raw client observations and isolated databases stay in `data/local/v2/load/`. For a quick installation check, run `python -m agenthub.load.run paired --rates 5 --smoke`. The short test is excluded from the analysis.

[Generator](../../src/agenthub/load/driver.py) · [Timing instrumentation](../../src/agenthub/load/profile.py) · [Scoring](../../src/agenthub/load/metrics.py) · [Aggregation](../../src/agenthub/load/report.py) · [Trial records](week7/trials.json)
