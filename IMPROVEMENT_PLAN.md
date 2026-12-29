# AgentHub v2 | Routing under load

**Proposed iteration · 8 weeks · 90 hours · Four physical CPU cores and an RTX 4050 Laptop GPU with 6 GB VRAM**

**Current status.** All eight weeks are complete. The [pool study](reports/v2/DECISION.md) selected four candidates. [Validation](reports/v2/WEEK4.md) retained numeric scoring. The [locked simulation](reports/v2/WEEK5.md) selected queue-aware routing. The [broker study](reports/v2/WEEK7.md) retained the active-attempt index. The [week 8 release](reports/v2/WEEK8.md) reproduced 40 deterministic files and the 80/s qualification, with deadline failures documented. Optional live inference remains outside the core release.

**Main question.** When requests compete for limited worker capacity, can a router that sees the queue deliver more correct answers by the deadline than a strong fixed router with the same models, credits and capacity?

Start with four recorded models. Compare them with a carefully selected pair. Add semantic features only if their gain survives the cost of encoding the prompt. Measure the broker separately with concurrent clients. By the end, a reviewer should be able to follow one request from prediction through queueing, dispatch, timeout and capacity recovery.

## 1. Why this iteration

| Evidence from the completed project | Decision for v2 |
|---|---|
| The [frozen two-model study](reports/study/RESULTS.md) gained 1.36 percentage points over prompt length. Removing the deadline reduced that gain to 0.01 points. | Keep correct answers by deadline as the main metric. Show where time is lost. |
| Exploratory replays reached 63.31% with Qwen–Llama, 63.06% with four models and 63.42% with 18. Charging premium rates for every alternative to Gemma lowered the 18-model result to 54.01%. | Separate the effect of choosing the pool from the effect of routing within it. Test an alternative price schedule. |
| The 18-output neural router gained 0.34 points on average. A single forward pass including transfers took about 565 µs on GPU and 56 µs on CPU. | Use CUDA for batched experiments. Time the full online path before changing how requests are served. |
| Median demo time was 11.91 s with two logical processors sharing a core and 12.11 s with four distinct cores. The [fault demo](reports/broker/RESULTS.md) deliberately waits for expiry. | Build a separate load test that measures sustainable throughput and tail latency. |
| At 10 requests/s with eight slots per model, a two-model projection rose from 19.81% to 57.10% with instantaneous cancellation. | Measure how long expired work actually holds capacity. Treat instant cancellation as an optimistic control. |

The scaling check reused the same 2,150 official prompts. Its results guide experiments. They cannot establish a new held-out improvement. Keep the [original plan](IMPLEMENTATION_PLAN.md), frozen configuration, published ledgers, model and demo reproducible throughout.

## 2. Delivery schedule

| Week | Hours | Build | Evidence required before continuing |
|---|---:|---|---|
| 1 | 10 | Create separate v2 configs and outputs. Audit candidate coverage, reproduce the original pair and reserve an independent evaluation if feasible. | Match all 30 original orders for both policies, including decisions where traces exist, success counts and spend. Record exclusions and the evaluation boundary. |
| 2 | 12 | Generalize replay to named models and prices. Add pair selection, within-tier selection and a cheap baseline. | Compare 2, 4, 8 and 18 candidates on validation. Break down gains from switching models versus pacing upgrades. Choose the smallest competitive pool. |
| 3 | 12 | Test one frozen sentence encoder with a regularized linear head. Compare against numeric logistic regression and the existing small neural network. | Report validation gain, calibration, seed variation, uncached encoding latency, CPU time and GPU memory. Choose the serving model. |
| 4 | 12 | Build a queue simulator with identical arrivals for competing policies. Add deadline-aware routing and delayed cancellation. | Pass hand-calculated traces. Run the validation stress matrix and freeze the comparison, capacity and evaluation seeds. |
| 5 | 10 | Run the locked simulation, statistical checks and any eligible independent prompt evaluation. | Write a decision memo with paired effects, uncertainty, failures, budget reconciliation and the policy selected for integration. |
| 6 | 12 | Add the multi-model policy to the HTTP replay service. Profile the current broker under load before changing it. | Match offline decisions and ledger entries on a deterministic trace. Record the first measured bottleneck and baseline throughput. |
| 7 | 12 | Address that bottleneck. Test concurrent submissions, slow cancellation, stale results, restarts and overload. | Compare before and after on identical workloads. Reconcile every task, debit and feedback event. Retain changes only if correctness holds. |
| 8 | 10 | Repeat from a clean environment. Package a short demo, results and an updated project narrative. | Reproduce deterministic outputs, show trial variability and publish limits alongside gains. Update résumé claims only where evidence supports them. |
| **Total** | **90** | **Core scope** | **Review after weeks 2, 4, 5 and 7 before starting the next stage.** |

Hours are engineering estimates. Time long-running experiments separately. At each review, save a short memo in `reports/v2/` with the baseline, measured difference, uncertainty, failures and the decision to proceed, simplify or stop. A failed performance target is reportable. An invalid comparison must be repaired before moving on.

## 3. Weeks 1–3 · Select the smallest useful router

### Protect the evaluation

- Reuse the [existing split and leakage checks](data/README.md). Fit transformations, model parameters and historical service estimates on the 2,088 fit prompts. Use the 523 validation prompts for selection and cutoff calibration. Keep the previous 2,150-prompt set for regression and explicitly exploratory comparisons.
- In week 1, check whether previously unused, objectively scored tasks in the pinned data can support a **separate transfer test**. Start with GSM8K. Audit scoring and timing on its training portion, enforce prompt disjointness across all splits, and inspect only identity and coverage fields on its test portion before freezing. Confirm that candidate outcomes have not already informed a design decision.
- If the new tasks use a different response format or need a different deadline, define their metric and deadline from development data and report them separately. If there is no suitable untouched set, report validation and simulation evidence only. A new shuffle of previously evaluated prompts cannot demonstrate generalization.
- Store local inputs, embeddings and models under `data/local/v2/`. Save configs under `configs/v2/` and aggregate results under `reports/v2/`. Record dataset, model, preprocessing and config hashes. Keep the original environment runnable without PyTorch.

### Compare the right alternatives

Start with Gemma 2 9B and Qwen2.5 7B at one credit each, plus Llama 3 70B and DeepSeek V3.1 at three credits each. Reuse the scaling check's nested 8- and 18-model pools for sensitivity. Save all model IDs, prices and tie breaks in a versioned registry. Keep the 502 ms deadline and 30% upgrade cap for multiple-choice replay. For a stream of N requests, allow N + 2 × floor(0.30 × N) credits. Reserve one credit per unissued request and enforce the upgrade count independently when queued requests expire.

| Comparison | Hold fixed | What it measures |
|---|---|---|
| Original pair vs best validation-selected standard/premium pair from the four candidates | Numeric features and upgrade rule | Benefit of model selection |
| Selected pair vs 4, 8 and 18 models | Matched prompt set, numeric features, prices and quota | Marginal value of extra choices |
| Length vs predicted gain | Same within-tier model choices and identical budget guard | Benefit of allocating premium calls intelligently |
| Numeric vs numeric plus embeddings | Model pool, training split and routing rule | Whether semantics justify their latency |

Use one common set of valid prompt groups for each comparison and report how much coverage is lost. Include a cheapest-only control, a perfect-foresight upper bound for unqueued replay, and a sensitivity run with Gemma as the only standard-price model. Record actual credits, calls per model and unused upgrade slots.

**Week 2 decision.** Use the smallest pool within 0.5 percentage points of the best mean validation score. Treat this as a complexity preference. It does not establish statistical equivalence. Always keep the selected pair as a comparator. Use the four-model pool for the controlled queue experiment even if the pair wins.

**Week 3 decision.** Pin one compact encoder, cache embeddings by prompt digest and encoder revision, and fit one regularized head per worker. Compare five training seeds for stochastic models. Charge measured uncached preprocessing and scoring time against the deadline in the serving comparison. Advance semantic features only if they add at least 1.0 point on validation after that cost and meet a proposed 25 ms p95 routing budget. Otherwise serve numeric scores and document the trade-off.

## 4. Weeks 4–5 · Evaluate decisions under load

**Primary experiment.** Use the same four models, two single-request slots per model, 10 requests/s on average, the same credits and a 502 ms end-to-end deadline. Pilot on validation only. For the locked simulation, reuse the 2,150 recorded prompts in 30 independently seeded traffic runs. Each seed determines a prompt permutation and exponential interarrival times. Use fresh seeds distinct from pilot and prior scaling runs. Replay identical sequences, arrivals, service outcomes and cancellation rules across policies. The new evidence concerns performance under simulated load on this workload.

1. The **fixed router** chooses a model from prompt features and remaining budget, then waits for its assigned slot. The **least-loaded control** chooses the shortest eligible queue within the same paced price tier.
2. The **queue-aware router** estimates waiting time from visible queue depth, occupied slots, elapsed work and fit-only duration histories. For each model, subtract routing time and estimated wait from the time remaining. Estimate the probability of a correct response within that residual time using a small grid of fit-derived deadline models. Use the existing upgrade pacing rule on the best affordable standard and premium estimates. Never expose a pending job's actual remaining duration.
3. Preselect the stronger fixed or least-loaded control on validation. Freeze the policy, comparator, timing assumptions, tie breaks, workload and analysis before generating final traces. Keep the same scoring model across policies. If the queue-aware policy misses either performance criterion below, retain the stronger control as the default.

**Cancellation and capacity.** Drop expired queued work. Reserve the chosen route's budget on enqueue, release the reservation on expiry and charge once at issue. A running job keeps its slot until completion or confirmed cancellation. Model a 100 ms cancellation delay for the primary simulation, capped by the remaining service time. Label that delay as an assumption. Repeat with no cancellation and instantaneous cancellation. A timeout can end the customer's wait while the worker is still busy. Keep retries disabled in the model comparison and test paid retries separately in the broker.

**Stress cases.** Vary one factor at a time around the primary setting. Try 5 and 20 requests/s, bursts at equal total volume, 1 and 4 slots per model, and a 3× premium slowdown. For cross-pool capacity comparisons, keep total slots fixed and state their allocation. Model count, slots, logical workers and GPUs are separate quantities. Recorded latency may already include provider queueing, so these simulations describe scenarios.

**Checks before scoring.** Hand-verify a deadline tie, an expired queued request, a late cancellation acknowledgment and a last-credit race. With unlimited slots and zero added overhead, the fixed policy must reproduce serial replay. Changing hidden future outcomes must leave earlier decisions unchanged.

**Primary decision rule.** Count correct answers by the deadline divided by all submissions, including rejections, timeouts and failed requests. Target a gain of **at least 2 percentage points** over the locked control, a paired 95% interval above zero and zero budget violations. Report all three criteria individually. A smaller or uncertain gain remains a useful result.

Resample whole paired traffic runs for a 10,000-draw bootstrap. This estimates variability across simulated traffic conditional on the prompt set. For an independent unqueued transfer test, bootstrap paired prompt groups and rerun each budget from scratch. Report queue wait, p50/p95/p99 latency, useful completions per second, late work, credits per success and per-model utilization alongside the headline metric.

## 5. Weeks 6–7 · Find the broker's capacity limit

Keep the [existing service contract](SERVICE.md) and one SQLite writer. Extend the [benchmark bridge](src/agenthub/service/benchmark.py) to use named model IDs and record the queue state observed at dispatch. Use a deterministic virtual clock for replay parity. Track client-visible resolution independently from worker occupancy. Make cancellation acknowledgments idempotent. If a worker disappears, quarantine the slot until a fresh registration establishes its availability. Persist enough state to restore these decisions after restart.

Run live tests with a fixed 50/50 mix of sum and sort tasks, controlled worker delays and enough credits to isolate throughput from budget exhaustion. Use loopback and an isolated database per trial. Record the delay distribution, polling interval, payload sizes and total active capacity before the first comparison.

| Test | Procedure | Required output |
|---|---|---|
| Baseline | Use an external load generator that schedules arrivals independently of replies. Start with 10 logical workers and 5, 10, 20 and 40 submissions/s. Increase until saturation or a resource stop. | Offered vs achieved rate, accepted and completed tasks, queue depth, client send lag, database wait and dispatch time |
| Worker scaling | Repeat near the baseline limit with 4, 10, 25, 50 and 100 logical worker identities, multiplexed across a bounded number of processes. Hold total active task capacity constant for the registry-overhead test. | Cost of registration, polling, matching and lease renewal, with the actual process and slot counts |
| Optimization | Profile [dispatch](src/agenthub/service/broker.py) and [HTTP handling](src/agenthub/service/http.py). Change one bottleneck at a time. Try indexed pending work, bounded dispatch batches or concurrent HTTP intake feeding a single transaction owner. | Throughput and latency before and after each retained change |
| Recovery | Kill a worker during cancellation and the broker after a debit. Replay stale results and duplicate requests. Race two clients for the last credit. Restart with occupied slots. | One durable terminal outcome per accepted task, one charge and feedback record per issued attempt, no overspend or premature slot reuse |

Use 10 s warmup, 60 s measurement and a bounded drain. Repeat each boundary point five times with alternating baseline and candidate order. Define sustainable rate as the highest tested rate meeting all of these conditions in at least four of five trials.

- At least 99% of scheduled submissions complete correctly by the declared local workload deadline of 1 second. Count connection errors and rejected work in the denominator.
- End-to-end p95 stays within 500 ms, and the backlog does not grow across the measurement window. Report the final drain time.
- The load generator keeps pace. If it falls behind, label the trial generator-limited and rerun. Report CPU time, peak process-tree RSS, SQLite growth and worker utilization.

Any accounting or recovery violation blocks release regardless of throughput. Target a 25% increase in sustainable rate or a 20% reduction in p95 at the same offered load. Keep the simpler implementation if neither improvement repeats. Retain the original 20-second fault workload separately from the new 1-second load test and the 502 ms model benchmark.

## 6. Hardware limits and optional live inference

- **CPU.** Limit the measured process tree to one logical processor on each of four verified physical cores. Check affinity and thread counts. Keep the original two-logical-processor run as a reference.
- **GPU.** Use a separate pinned PyTorch environment. Start with small batches and a proposed 4.5 GiB ceiling for GPU allocations on the 6 GB laptop. Monitor total device use, reduce batch size first and record any CPU fallback. Include warmup, synchronization and host transfers in timing.
- **Demo.** Preserve the original offline demo's 60 s and 512 MiB limits. Report training, embedding generation and load-test resources separately. Avoid paid endpoints and multi-machine infrastructure.

**Optional extension after the core review · 12–18 additional hours.** If the budget permits, run two small quantized instruction models one at a time on the laptop. Use a fixed set of fresh, automatically scored prompts, identical generation limits, repeated measurements and a deadline chosen on pilot prompts. Record model revisions, memory, time to first token, full latency and correctness. Sequential measurements can validate model execution and supply new replay traces. Only claim concurrent live routing after demonstrating concurrent service.

## 7. Week 8 · Release criteria

- [x] Run the existing tests and original offline demo. Add regression tests for multi-model budgets, inaccessible future outcomes, queue accounting, cancellation, restart and HTTP parity.
- [x] Provide reproducible commands for data preparation, training, replay, load generation and report regeneration, plus a small fixture that requires no model downloads.
- [x] Publish a quality-versus-spend chart, a pool-size comparison, a throughput-versus-p95 curve and one timeline showing an expired request releasing its slot.
- [x] Label recorded replay, simulated queueing, measured local service and any live inference individually. Include failed targets and the strongest simple baseline.
- [x] Update the [walkthrough](WALKTHROUGH.md) and résumé using reproducible results. If the pair wins, explain why the smaller system was retained.

**Release materials.** [Offline case study](reports/v2/AgentHub.html) · [Walkthrough](WALKTHROUGH.md) · [Résumé](career/RESUME.md) · [Interview notes](career/INTERVIEW.md)
