# AgentHub | Interview talking points

## A 30-second introduction

> I studied when it is worth spending a scarce premium call on an LLM request. I used recorded answers and timings to estimate which model could still answer correctly before the deadline. In simulated traffic, accounting for queue delay raised on-time correctness from 48.50% to 58.12% against a least-loaded router. I tested the broker separately with local arithmetic workers. Indexing pending work cut median broker CPU time by 53% at 40 tasks per second.

For a screen share, use the [90-second walkthrough](../WALKTHROUGH.md). For a code interview, run `python -m agenthub fixture` from an installed checkout. It creates ten synthetic arrivals in memory and compares the scheduler with SQLite replay. Its scores illustrate the mechanism and carry no benchmark weight.

## How the routing decision works

### What did the model predict?

For each model, estimate the probability that an answer is both correct and on time. Set the training target to one only if both conditions hold. A prompt that defeats every model is difficult but offers little value from upgrading. The difference between the best premium and best standard probabilities estimates the value of spending two extra credits.

The first experiment used Gemma and Llama. V2 added Qwen to the standard tier and DeepSeek to the premium tier. The original 502 ms deadline came from the 80th percentile of the original pair’s fit-set timings. Production objectives would need to come from user requirements.

### What happens when models are busy?

At enqueue time, subtract routing overhead and the estimated wait for each model from the remaining deadline. Estimate residual service time from fit-set durations conditional on the age of active work. Project the FIFO queue over available slots, respecting expiry and cancellation delay. Interpolate the model’s predicted success across a grid of shorter deadlines. The policy receives elapsed ages and visible deadlines. The simulator keeps actual future completion times private.

**Whiteboard example.** A model with an estimated 300 ms queue and 2 ms of overhead has 200 ms left out of 502 ms. A faster free model can be a better choice even when its full-deadline prediction is lower. In the fixture, request 0 times out at 502 ms. Request 4 waits until the first slot is released at 602 ms.

### How do you avoid overspending?

Each of 2,150 requests needs one base credit. At most 645 upgrades add 1,290 credits, giving a 3,440-credit cap. Compare the current predicted gain with a reference distribution calibrated on validation, using remaining upgrade share to set the cutoff. Reserve a tier when queueing. Charge exactly once at issue, or release the reservation if it expires first. Guard the number of premium calls independently so expired standard work cannot fund extra upgrades. A paid retry is a new attempt.

### Why logistic regression? Why did embeddings lose?

The fit set contained 2,088 prompt groups and validation had 523. Small heads provide cheap, per-worker probability estimates. I compared a frozen MiniLM encoder and linear heads, a small neural network over five seeds and numeric features. Charging measured uncached inference against the 502 ms budget changed the choice. Numeric scoring achieved 74.57% on validation. MiniLM reached 60.79% in the original run and 64.30% on the clean rebuild. It stayed below the numeric baseline despite using CUDA. I would retest with repeated prompts, caching and a longer service deadline before generalizing that finding.

## Defending the evidence

### What was genuinely held out?

Group normalized requests before splitting. Exclude official test overlap and fit every learned transform on the fit split. The original two-model router averaged 57.10% against 55.74% for length at equal spend across 30 orderings of the same 2,150 official test prompts. It won every ordering, but only one met the two-point improvement target. Removing the deadline left a 0.01-point advantage.

The queue study reused those prompts with 30 previously unused traffic seeds. Its +9.62 points describe a scheduling effect on this workload. They cannot establish improved accuracy on fresh prompts. The separate GSM8K test used 500 disjoint questions, a training-derived 5.942 s deadline and no queue.

### What exactly did you bootstrap?

For the queue result, take one paired difference per traffic seed and resample the 30 whole pairs 10,000 times. The central 95% interval was +9.24 to +10.01 points against least-loaded routing. All 30 pairs favored queue-aware routing. The interval is conditional on the models, recorded latencies, prompts and workload. It does not describe variation across new prompt populations.

For GSM8K, resample whole prompts with all four outcomes together, then replay the budget from scratch across the same 30 orders for each draw. The gain was +19.76 points with a +16.17 to +23.29 interval. The candidate only used Gemma and Llama. Changing standard-model choice explained much of the gain.

For the original pair, the +2.56-point result was one unusually favorable prespecified order. A conditional prompt bootstrap gave +0.42 to +2.23 points for resampled replays. Avoid presenting that interval as the uncertainty around the +1.36-point order average.

### Was the comparison fair to simple baselines?

Validation selected least-loaded as the stronger queue control. It chose the shortest eligible queue within the same paced price tier. All policies had the same eight slots, price schedule, cap, arrivals and service outcomes. The queue-aware router spent about 12 more credits per 2,150 requests under the common cap. Credits per on-time success still fell from 3.29 to 2.75.

On unqueued validation, four models and eight tied at 74.97% under predicted-gain pacing. Length pacing with four scored 75.04%. When upgrades were matched, choosing Gemma instead of Qwen explained all 834 net extra successes across the 30 validation orders. A previous exploratory multiple-choice replay slightly favored Qwen–Llama. Keeping the four-model pool for a controlled queue test does not prove that larger pools broadly outperform a good pair.

### When did the approach fail?

Doubling simulated arrivals from 10 to 20 per second reduced on-time correctness to 29.73%. Disabling cancellation reduced it to 29.92% at 10/s. With four slots per model the margin over the fixed policy was just 0.61 points. This is why capacity, cancellation and the strongest simple alternative matter.

An earlier adaptive policy gained 2.90 points during an injected premium slowdown but lost 0.32 points on stable traces against a matched exploration control. Delayed, sparse feedback reduced the slowdown gain to 1.51 points. Keep the fixed policy until a drift trigger has been validated.

## Engineering decisions and failure analysis

### How did you measure 80 tasks per second?

Use a separate open-loop generator. Alternate sum and sort every request and include status polling in end-to-end latency. Give the broker 10 logical worker identities and 100 slots on loopback. In five alternating pairs per boundary, warm up for 10 s, measure 60 s, then drain. A qualifying rate needs four passes out of five, at least 99% correct within one second, p95 at most 500 ms, stable backlog, a generator that keeps pace and a reconciled ledger.

The initial 80/s screening run had 762 ms p95 send lag. The driver had exhausted its sender threads. I excluded that run, increased sender capacity to cover the HTTP timeout and repeated both variants. The original broker still failed all five 80/s trials. The indexed broker passed four, with 393 ms median p95 and 98.5 MiB peak combined RSS. One trial missed the backlog criterion even though every answer arrived on time. At 40/s the p95 improvement was only 4.15%, below the 20% latency goal. The throughput target was met.

### Did the throughput result reproduce?

Yes, by the original four-of-five rule. The first 80/s trial in the new environment missed the 99% target at 98.63%. I retained that observation and ran four more alternating pairs. The indexed broker passed the next four and the original passed none of the five. The fresh indexed median p95 was 388 ms and 23,934 of 24,000 responses were correct on time. A single clean run would have led to a different decision. I would report both the failure and why I repeated the experiment.

### What did you change?

SQLite scanned the historical attempts table on every expiry check. I kept attempts and feedback as the durable source of truth, then added a connection-local table for active work indexed by expiry and worker. Transactional triggers update it on issue, claim and resolution. Rollback also rolls back index changes. Startup rebuilds the index from committed records. Median cumulative expiry time fell from 30.01 to 1.03 seconds per 80/s trial. The service retained one writer and full WAL synchronization.

At 40/s, median CPU consumption of the broker process fell from 33.05 to 15.67 CPU seconds in a 60-second window, a 53% reduction. This compares medians of five trials. The clean sweep went from 25.14 to 12.25 CPU seconds. It is a reduction in processor work for the broker alone. End-to-end latency includes polling and controlled worker delays, which remained unchanged.

### What happened during an actual crash?

The broker was killed after a debit with an assigned batch and one claimed request. Across three indexed trials, the median first restart took 555 ms against a 700 ms attempt window. Fourteen of 36 sort tasks already in flight timed out. All 288 background sorts submitted after those restarts succeeded. A clean repeat missed 18 of 36 in-flight attempts, with individual runs ranging from zero to twelve misses. The first exploratory test treated a late reply as an unexpected failure. The corrected harness verifies that a 409 corresponds to a durable timeout and counts the missed deadline.

A separate worker was killed during cancellation. An expired client request did not free the slot. Occupancy survived restart until an acknowledgment or a fresh generation after lease expiry. Old replies and expired sessions could not release new work. All six trials across both implementations reconciled 690 task IDs, six last-credit rejections and six extra paid retries. The guarantee is one durable terminal record per accepted task and one debit and feedback event per issued attempt. Execution can repeat. Side effects need downstream idempotency.

### What ran live, and what would you test next?

The LLM observations were recorded. Queue timing was simulated. The HTTP replay checked all 4,300 decisions, queue snapshots, issue and release times and charges against the offline scheduler, including two forced restarts. The live throughput workload was local arithmetic. Session-aware recovery was tested separately. There is no measured 80/s live LLM or full-session throughput claim.

I would next run repeated latency probes against a small real model pool, estimate service-time variation and measure cancellation acknowledgment times. I would test backpressure and the full session protocol with the same generator before changing concurrency. For product use I would also require real prices, user-relevant quality labels, authentication, supervision and an evaluation plan for delayed feedback.

## Code paths to show

- [Training and per-model heads](../src/agenthub/experiments/pool_replay.py) → [queue estimates and reservations](../src/agenthub/experiments/queueing.py) → [frozen evaluation](../src/agenthub/experiments/locked_eval.py).
- [HTTP replay](../src/agenthub/service/virtual.py) → [parity checks](../src/agenthub/load/parity.py) → [recorded examples](../reports/v2/week7/parity.json).
- [Active index](../src/agenthub/service/indexed.py) → [session recovery](../src/agenthub/service/managed.py) → [fault tests](../src/agenthub/load/recovery.py).

Use the first-person examples only for work you can explain and substantiate. Be specific about which choices you made, how you used coding assistance and which results you personally verified.
