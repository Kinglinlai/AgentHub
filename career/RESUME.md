# AgentHub | Résumé copy and assessment

## Recommended entry for ML engineering

**AgentHub · Deadline-aware LLM routing and recovery**  
Python · scikit-learn · DuckDB · SQLite · HTTP

- Built a four-model router that estimates queue delays and the probability of a correct answer before a 502 ms deadline. Raised on-time correctness from 48.50% to 58.12% versus least-loaded routing across 30 simulated traffic runs on 2,150 recorded prompts.
- Indexed pending SQLite assignments to cut median broker CPU time by 53% at 40 local HTTP tasks/s, from 33.05 to 15.67 CPU seconds per minute. Both implementations returned every measured answer within one second.
- Reproduced 4,300 offline routing decisions through HTTP replay across forced restarts. Reconciled every charge and feedback record across six local fault trials covering 690 task IDs.

Use the first two bullets for a one-page résumé. Add the third for a systems role if space allows. Match first-person claims to the implementation, evaluation and review work you can personally explain.

## One-page version

**AgentHub | Python, scikit-learn, SQLite**

- Improved on-time correctness by 9.62 percentage points over least-loaded routing in 30 queue simulations using recorded outcomes from four LLMs.
- Cut median broker CPU time by 53% at 40 local HTTP tasks/s by indexing active assignments in SQLite.

## Alternatives by role

### Data science and applied ML

- Trained logistic classifiers to allocate a 30% premium-call budget. On 2,150 held-out xRouteBench prompts, improved correct answers within 502 ms from 55.74% to 57.10% over prompt length at equal spend.
- Estimated a 9.62-point improvement over least-loaded routing in simulated traffic, with a paired 95% bootstrap interval of 9.24–10.01 points across 30 traffic seeds on the same prompts.

### ML infrastructure and backend engineering

- Cut median cumulative SQLite expiry-check time from 30.01 s to 1.03 s per 80-task/s loopback trial by maintaining an active-attempt index and rebuilding it from durable records after restart.
- Separated client timeouts from worker release. Verified one debit and one feedback event per issued attempt across 690 task IDs, including duplicate delivery, stale replies and broker crashes.

### Applied AI and experimentation

- Compared candidate pools of 2, 4, 8 and 18 recorded models. Selected four after they tied eight at 74.97% on-time correctness on 523 validation prompts, versus 68.90% for the selected pair.
- Benchmarked MiniLM embeddings against numeric features on an RTX 4050 laptop. Retained the numeric router after uncached semantic scoring reduced on-time correctness in both runs.

## Final project value for an NUS MSc DSML graduate

**9/10 as a lead project for ML systems or ML engineering applications.** This is a subjective assessment of the portfolio evidence. I would put it first among personal projects, after relevant employment or substantial internship experience. The strongest evidence combines a tested routing decision, a measured software bottleneck, and a failure mode that remains visible after the improvement.

| Target role | Assessment | Evidence to lead with |
|---|---:|---|
| ML systems / inference infrastructure | 9/10 | Deadline-aware scheduling, throughput, exact replay parity, cancellation safety |
| ML engineer | 9/10 | Per-model prediction, strong controls, fixed budgets, leakage checks and serving |
| Applied AI engineer | 8.5/10 | Quality–latency trade-offs, ablations, cross-task transfer, encoding overhead |
| Applied data scientist | 8/10 | Held-out comparison, paired resampling, sensitivity and conditional effects |
| Product data scientist | 6/10 | Offline evaluation with no users, randomized product trial or business outcome |

The score would be lower if you cannot walk through the implementation independently. A major remaining gap for inference infrastructure is a measured service with concurrent live models, real prices and repeated timings. For data science, the gap is evidence on a new population and a business metric.

## Claim checks before sending

| Claim | Boundary to preserve |
|---|---|
| **+9.62 points** | Simulated load at 10 requests/s, two slots per model, assumed 100 ms cancellation delay. The control and candidate had the same cap. Mean actual spend differed by 11.87 experimental credits out of 3,440. The prompts had been evaluated before. |
| **+1.36 points** | Separate original held-out test with equal spend. Only one of 30 orders cleared the two-point target. Removing the deadline reduced the gain to 0.01 points. |
| **53% lower CPU time** | Reduction between median broker CPU seconds over five pairs of 60-second windows at 40/s on four cores. The clean sweep showed a 51% reduction at the same offered rate. The figure excludes the generator and worker process. |
| **80 tasks/s** | Highest qualifying point in the original loopback study for sum and sort, with the original arithmetic contract plus indexing. Four of five indexed trials passed in each build. One original trial missed the backlog criterion. One fresh trial delivered 98.63% on time against a 99% target. The full cancellation protocol was tested separately. |
| **393 ms p95** | Median of five per-trial client p95 values at 80/s. This includes status polling. It is unrelated to the 502 ms LLM replay deadline. |
| **690 task IDs** | Six initial fault trials included deliberate timeouts, six last-credit rejections and six extra paid attempts. There were no accounting violations. Fourteen of 36 pre-crash sort attempts timed out in the three indexed trials. A separate clean repeat missed 18 of 36. |
| **4,300 decisions** | Named-model HTTP replay with a virtual clock and recorded outcomes. The service issued 4,100 attempts and released 200 queued reservations without charging. |
| **GSM8K** | 500 disjoint prompts at a different 5.942 s deadline. The four-candidate router used only Gemma and Llama. The result cannot establish a general advantage from maintaining four active models. |

Do not claim live LLM throughput, actual API savings, exactly-once execution or a production deployment. The assistant contributed to code and evaluation. Describe your own design choices, validation and debugging accurately.

[Case study](../reports/v2/AgentHub.html) · [Final verification](../reports/v2/WEEK8.md) · [Interview preparation](INTERVIEW.md) · [Queue study](../reports/v2/WEEK5.md) · [Broker study](../reports/v2/WEEK7.md)
