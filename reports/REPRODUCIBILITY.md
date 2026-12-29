# Reproducing AgentHub

**The fresh build matched 27 files byte for byte.** The final suite passed all 55 tests. A separate live run recovered both interrupted tasks and met the 60-second and 512 MiB demo limits.

## What was rebuilt

On Windows 11 with Python 3.12.2, a separate source directory and new virtual environment were created. Dependencies were installed from [requirements.lock](../requirements.lock) and checked with `pip check`. The only benchmark inputs copied in were the two cached [pinned Parquet files](../data/README.md). The source download was not retested. No fitted model, split manifest, database or prior result was used to train or rescore the benchmark.

The [README](../README.md) gives the command sequence. This check used `prepare --offline`, followed by `pilot`, `develop` and `study --config configs/frozen.toml`. The test evaluation used the previously locked settings. Reproduction reuses the same prompts and cannot establish generalization to a new population.

| Files checked against the original run | Exact matches |
|---|---:|
| Audit, pilot summary and baseline runs | 3/3 |
| Development summaries, ledgers and figures | 5/5 |
| Official evaluation, bootstrap, simulation and figures | 11/11 |
| Local router, cutoff scores, split manifest and SQLite cache | 4/4 |
| Spending comparison CSV and SVG, example decisions and HTML | 4/4 |

After evaluation, the reference broker traces were supplied as fixed report inputs. The final `report --refresh-examples` regenerated the two decisions from the freshly fitted scorer. The reference traces themselves are excluded from the match count. Automated tests checked HTML structure, internal links, figure markup, measured values and reconciliation of attempt records. Browser rendering was not visually reviewed.

[SHA-256 values for all 27 files](reproduction/checksums.sha256) · [Frozen protocol](../configs/frozen.toml)

To verify identical files from the project root on Windows after the full rebuild, run the following. A different OS, numerical library, database version or line ending can affect byte equality.

```powershell
foreach ($entry in Get-Content reports/reproduction/checksums.sha256) {
    $expected, $path = $entry -split '  ', 2
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $path -ErrorAction Stop).Hash -ne $expected) {
        throw "Mismatch in $path"
    }
}
```

## Separate live verification

One fresh `demo --offline` run used two logical CPUs and no GPU. This trial is separate from the [six reference service runs](broker/RESULTS.md) cited in the case study.

| Observation | Fresh trial |
|---|---:|
| Full demo wall time | 11.91 s |
| Peak sampled process-tree RSS | 176.75 MiB |
| Live submissions / unresolved | 100 / 0 |
| Verified results / deliberately wrong answers caught | 98 / 2 |
| Recovered jobs / interruptions | 2 / 2 |
| Attempts / charges / feedback records | 102 / 102 / 102 |
| Cached HTTP requests matching standalone routing | 40 / 40 |

Times and memory are observations that can vary by run. Exact equality is required for the deterministic comparisons above. Broker checks instead reconcile task IDs, outcomes, debits and policy feedback.

[Resource samples summary](reproduction/resources.json) · [Run metrics](reproduction/run1/metrics.json) · [Live attempts](reproduction/run1/fault.csv) · [Recorded HTTP requests](reproduction/run1/benchmark.csv)

## Archive check without benchmark data

In a separate extraction of the source archive, the report rebuilt with only the Python standard library. With the locked dependencies available, the 100-task clean control passed. The extracted suite passed 52 tests and skipped three that require a local trained scorer or replay inputs. The 55-test result above includes those three checks with the rebuilt cache.
