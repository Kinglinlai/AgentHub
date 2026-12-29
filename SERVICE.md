# Running the local broker

Use the Python 3.12 environment from the [project setup](README.md). All HTTP traffic stays on 127.0.0.1. Use a single server per database. The server and workers are for a trusted machine and pure tasks only.

## Reproduce the measurements

```powershell
.\.venv\Scripts\python.exe -m agenthub demo --offline --control --runs 3
.\.venv\Scripts\python.exe -m agenthub demo --offline --runs 3
```

The control uses original arithmetic fixtures and works without a benchmark download. The complete demo requires the local cache and router export created by `prepare` and `develop`. With no `--runs` argument the command runs once. Both modes are always offline. Each trial uses a disposable database separate from the interactive server. The harness forcibly stops only its own isolated service and worker processes during fault injection.

New runs write to `data/local/measurements/control` or `data/local/measurements/demo`. Read `resources.json` for the run count and process-tree samples. The numbered subdirectories contain `metrics.json` and CSV traces. A retried task has one row per issued attempt. Compare with the [recorded measurements](reports/broker/RESULTS.md).

## Interactive use

Start the server in one terminal and one worker per additional terminal. Use distinct worker IDs. The server creates its DB if missing. After stopping the server, run the same command to recover its queue, leases, ledger and policy history. Existing credits are retained. Use a fresh database path to start an independent experiment.

```powershell
.\.venv\Scripts\python.exe -m agenthub serve --port 8765 --db data/local/broker.sqlite --credits 1000 --attempt-ms 1500
```

```powershell
.\.venv\Scripts\python.exe -m agenthub worker alpha --port 8765
```

Send a task from PowerShell. Save the receipt, then retrieve its status at any time. Reuse the exact original request body when retrying submission.

```powershell
$base = 'http://127.0.0.1:8765'
$body = @{
    id = [guid]::NewGuid().ToString('N')
    kind = 'sort'
    payload = @(7, 2, 5)
    cap = 2
    deadline_ms = [DateTimeOffset]::UtcNow.AddSeconds(20).ToUnixTimeMilliseconds()
} | ConvertTo-Json -Compress
$receipt = Invoke-RestMethod -Uri "$base/tasks" -Method Post -ContentType 'application/json' -Body $body
Invoke-RestMethod -Uri ($base + $receipt.receipt)
```

A task can be `queued` or `assigned` while work is pending. Terminal states are `success`, `incorrect`, `rejected`, `expired` and `timeout`. A verified result is returned for success. The live broker supports `sum` and `sort` on lists of integers. Model replay has its own isolated benchmark server inside the demo.

## HTTP contract

| Route | JSON fields and behavior |
|---|---|
| POST /register | `worker`, `kinds`, `capacity`, `price`, `lease_ms`. An absolute lease end is returned. |
| POST /renew | `worker`. Refresh the lease. Expired workers are ineligible for new assignments until they renew or register. |
| POST /tasks | `id`, `kind`, `payload`, `cap`, `deadline_ms` in Unix milliseconds. Identical resubmissions return the original receipt. A different request under the same ID returns 409. |
| GET /tasks/{id} | Retrieve the stored outcome and attempts including worker, charge, expiry and timestamps. |
| POST /claim | `worker`. Receive an assignment for that worker or an empty object. The broker chooses before polling. |
| POST /result | `worker`, `attempt`, `result`. Matching repeats return the existing resolution. Stale or conflicting results return 409. |
| GET /health | Remaining global credits and committed feedback count. |

Each live worker has a rolling 50-outcome history per task class. Thompson sampling runs across leased workers with capacity and affordable prices. It uses verified success and failure, including timeouts. A queued request waits for capacity. One retry is allowed after expiry if time and spending caps permit. The brokerage contract charges once at issue, including attempts that time out before delivery. Exact-deadline replies count if the broker receives them on time.

SQLite WAL and full synchronization protect committed transactions. A single writer serializes request handling. Restart preserves absolute deadlines and rebuilds the policy from feedback in commit order. Store the database and its SQLite sidecar files together. Stop interactive processes with Ctrl+C.

## V2 worker sessions and delayed cancellation

Use `--sessions` on a fresh database. The session format has its own database identity. Restart with the same mode and configuration. The optional `--indexed` flag maintains a transactionally updated, connection-local index of pending attempts, rebuilt on restart. It can also be used alone with the original arithmetic broker. Both modes retain one SQLite writer and full WAL synchronization.

```powershell
.\.venv\Scripts\python.exe -m agenthub serve --sessions --indexed --port 8765 --db data/local/sessions.sqlite --credits 1000 --attempt-ms 700
```

Workers requesting cancellation tracking must supply a new, unique `session` ID on registration and repeat it with `worker` on every claim, renewal, result and cancellation message. A worker without this field keeps the legacy contract. The bundled interactive `worker` command uses the legacy contract. The [fault harness](src/agenthub/load/recovery.py) demonstrates the session protocol.

| Route | Behavior for a session worker |
|---|---|
| POST /register | A new generation takes over after lease expiry with no pending attempts. Confirm the old process has stopped before registering the replacement. Reusing the current live token preserves any capacity holds. Retired tokens cannot register again. |
| POST /cancellations | Return the IDs of claimed attempts that timed out and still occupy a slot. |
| POST /cancelled | Include `attempt` after work actually stops. A matching repeat returns the original release timestamp. A stale session, premature acknowledgment or late result cannot release a different attempt. |
| POST /renew | Only a current, unexpired session can extend its lease. If a worker disappears, its held slots remain quarantined across restarts until a fresh registration. |

Timing out an unclaimed attempt needs no confirmation. For a claimed attempt, the broker commits timeout feedback and retains its debit while waiting for cancellation confirmation. A paid retry uses a new attempt and needs another available slot. The affected client task becomes terminal after success, final failure, a binding budget limit or its deadline. The server trusts local workers to acknowledge only when work has stopped.

## V2 named replay and load experiments

Run `python -m agenthub replay-v2` from the checkout root after [week 5](reports/v2/WEEK5.md). The isolated HTTP harness supplies a replay position in readiness order. The broker selects a named model using the frozen scores, active slots and pending queues, reserves credits, and records a debit on issue. The worker emulator reveals the selected recorded outcome only at issue. Replay timestamps and the isolated `POST /advance` route use virtual microseconds. Advancing beyond the next unsubmitted decision is rejected. The regular arithmetic service continues to use Unix milliseconds.

Run `python -m agenthub faults-v2 --indexed --runs 3` for isolated cancellation and restart checks. Omit `--indexed` to exercise the session implementation without the index. The harness stops only its own child processes. Run the [throughput trials](reports/v2/WEEK7.md) separately, without other benchmarks competing for the same cores.
