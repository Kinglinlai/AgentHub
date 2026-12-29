# AgentHub | Budgeted routing for AI workers

**Implementation plan · CPU-only · 8 weeks at 10–12 hours per week**

**Final status.** All eight weeks are complete. This document preserves the original design and targets. See the [project overview](README.md), [reproduction record](reports/REPRODUCIBILITY.md) and [walkthrough](WALKTHROUGH.md) for the implemented scope and measured results.

**Portfolio goal.** Show that you can make a measurable ML decision under a spending constraint, evaluate it fairly, and run the same decision logic in a service that survives failures. Target ML engineering, applied AI and ML systems roles.

**The decision.** A service can afford a premium worker for 30 of every 100 requests. Which requests should get it? If that worker starts missing deadlines, how quickly should the router change its choices?

**Recommendation.** Build a small offline experiment first. By the end of week 2, know how often the workers disagree, how much improvement is theoretically possible, and what a simple rule already achieves. Spend engineering time on the broker once you can explain the routing problem with real examples.

This plan revises the original draft (`A2Aproposal.md`, available in the local workspace). The main changes are recorded model outcomes, a learned comparison policy, and a separate test of adaptation. Keep the local broker, resource targets, deterministic replay and fault tests. Treat every performance figure below as a target or design choice until measured.

## 1. What the finished project demonstrates

| Evidence | What runs | What it can establish |
|---|---|---|
| **Primary ML experiment** | Route held-out prompts using recorded results from two language models. | Whether a learned router allocates limited premium calls better than simpler rules on this benchmark. |
| **Adaptation experiment** | Add a documented slowdown to one route midway through replay. Vary how much feedback arrives. | Whether updating from chosen outcomes helps under a specified disruption, and what it costs in stable conditions. |
| **Live systems demo** | One local requester, an HTTP broker, SQLite and three independent Python workers. | Whether assignments, charges and results survive retries, duplicate messages and a restart. |

Keep these results separate in every figure and résumé claim. The laptop will run the router and the broker. It will never need to load a large language model. A replay measures historical model outcomes under a new allocation policy. The local workers perform real, small computations.

## 2. First two weeks — validate the opportunity

### Data and reproducibility

Use the `llmrouter_generic` configuration of **xRouteBench**. Its authors report 4,487 training queries and 3,729 test queries, each evaluated on 18 models. The card describes task scores, responses, token counts and response times. The published generic train and test files total about 21.4 MB. These are source counts before filtering. [Dataset card and schema](https://huggingface.co/datasets/ulab-ai/xRouteBench) · [Parquet files](https://huggingface.co/datasets/ulab-ai/xRouteBench/tree/main/llmrouter_generic)

1. Pin the dataset revision and file checksums. Download just the two generic Parquet files once. Use DuckDB in a separate preparation process with one thread and a memory limit. Read only the needed columns. Record the source citation, usage terms and exclusions in `data/README.md`. Keep raw data and derived prompt records local. Publish fetch instructions, aggregate results and original test fixtures.
2. Start with `gemma-2-9b-it` and `llama3-70b-instruct` as the standard and premium candidates. Both appear in the [candidate table](https://huggingface.co/datasets/ulab-ai/xRouteBench#candidate-pool--pricing-llm_candidates-config). Verify actual model names and coverage in train. The names indicate the proposed service tiers. Measure whether the premium worker is actually better.
3. Keep multiple-choice rows with the exact-match metric `em_mc`. Require a matching prompt, one result per candidate, a binary score and a positive finite response time. Audit exclusions by task and model, especially zero times and missing results that may represent failures. If missingness is material, add a sensitivity run treating missing executions as failures. Never silently replace latency with invented values.
4. Join on split, task name, task ID and normalized prompt digest. Group duplicate prompts across tasks. Preserve official test membership and remove matching prompts from train. Keep one deterministic representative per duplicate group. Split the remaining train groups 80/20 into fit and validation, stratified by task where possible. Fit transforms and choose settings without test outcomes. Automate the overlap check and quarantine test labels until the experiment is frozen.
5. Write two compact local tables. The request table contains ID, prompt and features available before dispatch. The private outcomes table contains ID, worker, score and recorded duration. The evaluator owns the second table. No model response, true answer, measured time, actual token count, dataset ID or future event may enter the router.

### Feasibility gate

On validation, report the retained count, per-worker accuracy, latency quantiles and a four-cell table of on-time success. Count **both succeed**, **only standard succeeds**, **only premium succeeds** and **neither succeeds**. Inspect a few examples from both disagreement groups locally.

For a batch of `N` questions with at most `K` premium slots, an evaluator with perfect hindsight could achieve

```text
oracle successes = standard successes + min(K, premium-only successes)
```

This bound assumes one attempt per question and fixed prices. Compute the gap to the strongest simple baseline. For example, if standard solves 72 of 100 and premium uniquely solves 9, even 30 premium slots can raise the total only to 81. If a simple rule already solves 80, the remaining opportunity is one point.

**Decision at the gate.** Aim for at least 1,000 usable training prompts, 300 validation prompts and two percentage points of validation headroom. If the sample is small, add other objectively scored binary tasks with audited metric definitions. If headroom is small, check one predeclared alternate pair, `gpt-oss-20b` and `gpt-oss-120b`, on development data only. Record both attempts. If neither pair offers room, keep the original pair and report the ceiling. Investigate whether fewer premium calls preserve quality. Never select the pair on test gains.

If recorded times are unusable, freeze an accuracy-only benchmark before opening test results. Keep deadlines in the controlled simulation and live integration tests, and label the change prominently.

## 3. Routing experiment

### Shared rules

- A replay stream has `N` unique prompts, one dispatch per prompt and no retries. Set `K = floor(0.30 × N)`. Charge one credit for standard, three for premium and cap the run at `N + 2K` credits. Reserve one credit for each remaining prompt. These are experimental prices, unrelated to an actual API bill.
- Use a common deadline `D` equal to the pooled 80th percentile of fit-set response times for the selected candidates. Freeze it before validation comparisons. Reward is 1 for a correct answer received by `D`, otherwise 0. A late correct answer earns zero. Each recorded execution is a single observation, so conclusions about latency apply to this trace.
- Process one request at a time in virtual time. The policy sees the current request, eligible workers, remaining credits and number of requests left. It cannot inspect later prompts. Reveal only the selected outcome after the decision. The evaluator can score all rows separately for diagnostics. No concurrent queueing assumptions enter this comparison.
- Enforce the cap in shared code. A policy may leave premium slots unused. Use the same pacing rule for all score-based policies. At each decision, estimate the cutoff for the remaining slot fraction from the **validation** distribution of that policy's upgrade scores. Dispatch premium only for a positive score above the cutoff, with seeded tie-breaking at the cutoff. With no slots left, always choose standard. Log actual spend.

### Policies to implement, in order

| Policy | Decision | Purpose |
|---|---|---|
| Standard only | Always spend one credit. | Minimum spend reference |
| Random quota | Choose premium with probability `slots_left / requests_left`. | Spend the entire quota without learning |
| Length rule | Prefer longer prompts with the shared cutoff. | Cheap observable heuristic |
| Task-family rule | Estimate premium minus standard success by task family on fit, shrunk toward the global difference. Use the global estimate for unseen families. | Strong simple baseline when the requester declares a family |
| Frozen contextual model | Predict each worker's on-time success from the request. Rank upgrades by the difference. | Main candidate for the clean benchmark |
| Adaptive contextual model | Start with the frozen estimates and update from the selected worker's observed feedback. | Isolate the value of adaptation |
| Hindsight oracle | Allocate only to premium-only successes, up to the cap. | Evaluation ceiling, unavailable to the service |

Define the optional family field as a coarse user-visible capability such as science, mathematics or general knowledge. Commit a mapping based on task descriptions before scoring. Give all learned policies the same field and include a run without it. If it cannot be derived without privileged metadata, omit it and the family baseline.

### Model and update rule

1. **Offline fit.** Train one L2-regularized logistic regression per worker on fit outcomes. Start with log character count, word count, digit fraction, punctuation fraction, line count and option count. Add a sparse TF–IDF unigram representation capped at 2,048 terms. Fit vocabulary and scaling on fit only. Try `C ∈ {0.1, 1, 10}` on validation. Compare cheap features alone with the text model and retain the simpler version on a tie.
2. **Decision.** Compute `gain = p(premium succeeds | x) − p(standard succeeds | x)`. A hard question that defeats both workers may have low gain. Show one example where ranking by gain and ranking by difficulty give different decisions. Report Brier scores and reliability plots for both predictions on held-out rows.
3. **Online correction.** Keep the text weights fixed. For each worker maintain a small offset `b`, initially zero. Predict `p = sigmoid(frozen_logit(x) + b)`. On a revealed outcome `y` update just the chosen worker with `b ← clip(0.99b + η(y − p), −3, 3)`. Select `η` from `{0.05, 0.2, 0.5}` using development streams. This tests a global reliability shift at very low computational cost. It cannot fully track a change confined to one topic.
4. **Exploration.** In the adaptive experiment, on 5% of decisions use random quota allocation within the remaining budget. Include a frozen policy with the same exploration schedule to isolate the effect of updating. Report the ordinary frozen policy as well. Never infer an unchosen outcome from the result of the chosen route.
5. **Original bandit.** Include rolling Thompson sampling as a comparison. Per worker and available family, retain the last 50 observed attempts and sample `Beta(1 + wins, 1 + losses)`. Use the sampled premium advantage with the same cap and a cutoff estimated on development replay. Report its cold start separately. The contextual policies have access to historical training labels.

Use scikit-learn and SciPy only for training and analysis. Export a compact vocabulary, feature transforms and coefficient arrays for the demo. A parity test must reproduce held-out development predictions within `1e-5` before using the lightweight scorer. Cache frozen logits for repeated offline comparisons. Time feature extraction and scoring separately on uncached requests.

## 4. Evaluation and decision rules

**Primary comparison.** Select the strongest of standard only, random quota, length and eligible family rules by mean validation success at the 30% cap, breaking ties by lower spend. Lock its identity and all settings. Compare the frozen contextual model with that baseline on the untouched official test subset. Evaluate the frozen model first because the recorded benchmark does not establish a chronological reliability shift.

**Secondary comparison.** On the same prompts, multiply premium duration by three during the middle third of a seeded stream and restore it for the last third. Compare adaptive and frozen policies with matched exploration. This slowdown is injected. Report success in each third, premium share per 100 prompts, credits used and recovery after restoration. Include a stable run to quantify unnecessary exploration and adjustment.

| Run | What changes | What to learn |
|---|---|---|
| Clean benchmark | Premium caps of 0%, 10%, 30%, 50% and 100% | Quality versus actual spend. Only 30% is primary. |
| Feedback stress | Preselect 20% of requests for auditing independently of the action and outcome. Reveal their rewards 25 decisions later. Record all timeouts for operations, update the model only on audited rewards. | Sensitivity to sparse, delayed verification. Sampling successes and failures alike avoids overrepresenting timeouts. |
| Feature ablation | Remove text, then remove declared family if available. | Whether useful signal survives beyond task labels |
| Controlled simulator | Preserve the proposal's 12 workers, 10,000 arrivals, midpoint reliability swap, stable and equal-reliability controls. | Check the original adaptation hypothesis with known ground truth. |

**Metrics.** Divide correct on-time results by all submitted tasks. Include rejections, timeouts and exhausted budgets. Report the paired difference in percentage points, spend, premium share, credits per success, deadline misses, p50/p95 completion time and per-family counts. Mark cost per success undefined if there are no successes. Present recorded model time, simulated time, local service latency and router CPU time separately.

**Uncertainty.** Freeze one primary stream order and random seed. For the clean comparison, bootstrap whole prompt groups within family 1,000 times. Replay both frozen policies on the identical resampled sequence each time, recomputing the quota. Give the central 95% interval and state that it conditions on this fitted router and benchmark mixture. For adaptation, run 30 paired permutations and summarize the distribution of paired effects. Reordering the same test prompts measures order sensitivity and does not create 30 independent datasets. For the independent synthetic runs, keep the proposal's 30 paired seeds and paired bootstrap.

**Interpretation.** Call the primary gain supported if the paired interval lies above zero and the budgets hold. Use +2 percentage points as a practical target, separate from statistical evidence. Retain +5 points versus least-loaded as a synthetic target only. Show the result even if the candidate loses. If performance ties, report actual spending and uncertainty. Avoid claiming equivalent quality from a non-significant difference.

Before running the final study, commit the split manifest, data revision, candidate IDs, metrics, exclusions, seeds, budgets, hyperparameters, deadline and comparator in `configs/frozen.toml`. Keep a single script that regenerates the full result table from that configuration. Mark any changes after examining test results as exploratory.

## 5. Local service and failure recovery

Use Python 3.12, loopback HTTP with JSON, a single SQLite writer and three lightweight worker processes. Keep the policy interface independent of storage and transport. Use the two-route policy for benchmark replay and the rolling bandit for three interchangeable local workers.

**Connect the ML result to the service.** Run a short, serial trace of development prompts through the broker. Register two replay workers that return recorded response references. The broker's evaluator looks up the chosen score and duration after dispatch and advances a virtual clock. With identical inputs, starting budget and seed, compare decisions, charges and rewards against the standalone replay. This integration test exercises the actual trained router through HTTP. Use a separate wall-clock run for sorting, aggregation and fault injection.

```text
Requester ── submit / poll ──▶ Broker ── transaction ──▶ SQLite
                                 │
                     eligible workers → policy → assignment
                                 │
Workers ── register / renew / claim / return result ──▶ verifier
                                 │
                        outcome and policy update
```

### Repository boundaries

| Planned path | Responsibility |
|---|---|
| `src/agenthub/core/` | Request, worker, attempt and observation types, eligibility, budget accounting, clock interface |
| `src/agenthub/policies/` | `choose(request, eligible, budget, rng)` and `observe(attempt, feedback)`, deterministic tie-breaking, snapshot and restore |
| `src/agenthub/experiments/` | Data audit, grouped splits, feature extraction, training, private replay environment, synthetic events, metrics |
| `src/agenthub/service/` | HTTP endpoints, SQLite transactions, verification, lease expiry and recovery |
| `src/agenthub/demo/` | Worker processes, fault injection, trace viewer and resource monitoring |
| `configs/`, `tests/`, `reports/` | Frozen run settings, fixtures and regression tests, generated tables and plots |

### Minimal contract

1. **Register and renew.** Workers declare capabilities, capacity, integer price and lease expiry. Workers poll for assignments. The broker chooses among all eligible workers independently of poll order. Bind to loopback only.
2. **Submit and retrieve.** `POST /tasks` accepts an idempotency key, payload, class, deadline and spending cap. Matching duplicates return the original receipt. A reused key with a different payload returns HTTP 409. `GET /tasks/{id}` survives requester disconnects.
3. **Issue.** In one transaction check lease, remaining time, worker capacity, per-task and global credits. Insert a unique attempt and one immutable debit, then mark the task assigned. If no worker is free, wait until capacity or deadline. Reject an unaffordable request explicitly.
4. **Resolve.** Verify a returned sum or sorted list with an independent checker. Use the broker's receipt time. Accept at most one resolution and one policy update per attempt. Record a wrong answer as failure. Retry an expired attempt once only if time and credits remain. Release capacity once. An old result cannot overwrite a newer attempt.
5. **Recover.** Store tasks, attempts, leases, debits and ordered feedback events. Persist absolute expiries. On startup rebuild policy state from committed feedback, expire overdue work and resume the queue. Use unique constraints on task IDs, debit attempt IDs and feedback attempt IDs. The guarantee is one durable terminal record per task. Execution may repeat, so all demo operations must be side-effect free.

### Tests that block release

| Test | Required result |
|---|---|
| Six hand-calculated prompts, followed by zero and full premium budgets | Exact choices, charge totals, reward and oracle bound match hand calculation |
| Change hidden outcomes for unselected workers after fitting | Decisions and observed updates remain identical for a fixed stream |
| No drift, all workers identical, fixed service time | No systematic advantage from worker naming or policy execution order |
| Replay the same seed twice with a fixed clock | Identical decision and charge traces, excluding resource measurements |
| Serve the same development prompts through HTTP and standalone replay | The trained router selects the same route and records the same reward and spend on each prompt |
| Two competing assignments for the final credit | At most one debit succeeds |
| Duplicate submission, duplicate reply, stale reply after retry | One receipt, one charge per issue, one update per resolved attempt |
| Kill broker after debit and before delivery, then restart | No lost accepted task or second debit for the same attempt |
| Disconnect one worker and reconnect requester during 100 tasks | All submitted IDs reconcile, no overspending or unresolved tasks after expiry |

Use a hand-built event trace to test equal timestamps. Process on-time replies before expiry at the exact deadline. A worker timing out and subsequently returning a correct result must not earn another update.

## 6. Laptop budget

| Resource | Target and enforcement |
|---|---|
| GPU, network and cost | No CUDA dependency, model weights, external inference calls or API keys. After dependency and data preparation, run offline. |
| CPU | Limit the process tree to two logical processors where supported. Set BLAS and OpenMP thread counts to one before imports. Run seeds sequentially. |
| Memory | Keep the timed demo under 512 MiB peak combined resident memory. Run the HTTP demo and replay sequentially. Use compact arrays, streaming logs and standard-library workers. Keep training, Parquet reads and plotting outside the demo. |
| Time | Target 60 seconds for the 100-task fault demo, one 10,000-task synthetic comparison and a short cached benchmark replay. Include process startup and shutdown. Run the statistical study separately. |
| Measurement | Use a parent monitor with `psutil` to sample the simultaneous sum of parent and child RSS every 50 ms. Record OS, processor, affinity, Python version and wall time. Report sampling limitations and worst of three clean runs. Measure preparation and training separately. |

The full study should also work on two CPU threads. Train one small model at a time, use sparse matrices, read Parquet in batches and save per-run summaries. Profile a pilot and estimate total runtime before starting the full study. If memory is tight, reduce batch size first, then vocabulary on development data. If the demo overruns, profile process startup, logging and scoring. Preserve a full run command and disclose any reduced preview workload.

## 7. Delivery schedule

| Week | Hours | Work and exit criterion |
|---|---:|---|
| 1 | 10 | Prepare data and fixtures. Deliver a data audit, exclusion counts, overlap check and tests that prevent future information from reaching the router. |
| 2 | 10 | Build the replay loop, quota guard, simple rules and oracle. Produce the validation disagreement table and record the feasibility decision. |
| 3 | 12 | Fit the two logistic models. Produce validation quality versus spend curves, calibration plots, feature ablation and scoring parity tests. |
| 4 | 12 | Add online updates, rolling Thompson sampling, slowdown and delayed feedback. Run the stable control. Freeze the experiment and comparator. |
| 5 | 10 | Run the held-out evaluation and uncertainty analysis. Finish the controlled simulator and its hand-checked trace. Write a short results memo, including failures. |
| 6 | 12 | Build the broker, worker processes and requester. Dispatch and verify 100 local tasks with a reconciled ledger. |
| 7 | 12 | Inject crashes and stale replies. Test restart recovery. Profile the complete demo and record resource usage. |
| 8 | 10 | Reproduce from a fresh environment, publish figures, prepare a 90-second walkthrough and write the README and résumé bullets using measured results. |
| **Total** | **88** | **Planning estimate for one developer. Allow extra time for unfamiliar SQLite recovery or benchmark data issues.** |

**If time gets tight**, protect the real-data study, a learned comparator, one drift test, the 100-task recovery demo and reproducible results. Defer the original 120/1,200 logical-worker scale probe, a web dashboard and extra model pairs. Exclude live LLM hosting, multi-machine deployment, recursive delegation, full protocol conformance and GPU training from this release.

### Planned commands

The original command list is retained here. The [current instructions](README.md) include the development step that exports the frozen router.

```powershell
python -m agenthub prepare                        # Fetch once, validate and cache
python -m agenthub pilot                          # Fit and validation only
python -m pytest -q                               # Unit, replay and fault tests
python -m agenthub study --config configs/frozen.toml
python -m agenthub demo --offline                 # Timed demo with prepared cache
python -m agenthub report                         # Rebuild tables and figures
```

### Definition of done

- [x] A clean checkout has documented installation, a locked environment, a one-command offline demo after setup and a small synthetic fixture that works without any download.
- [x] The report includes a quality-versus-spend curve, a paired result with uncertainty, an adaptation plot, a disagreement table, one failed routing example and the resource report.
- [x] All integrity tests pass. The project includes missed targets, frozen configuration, per-run metrics and regeneration instructions.
- [x] The walkthrough opens with one premium-routing decision, shows the measured comparison, then follows one interrupted task through recovery. Each section identifies its evidence.
- [x] The [résumé](career/RESUME.md) states the number of unique held-out prompts, comparator, measured difference and budget. A second bullet covers fault recovery and measured laptop performance.

**First work session.** Create the package skeleton and original six-prompt fixture. Make the oracle, standard-only rule and credit guard pass by hand. Then inspect the training data and produce the four-cell disagreement table. That table determines whether a more sophisticated router is worth building.
