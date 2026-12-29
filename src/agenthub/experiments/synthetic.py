"""Independent discrete-event controls for the original multi-worker question."""

from array import array
from collections import Counter, defaultdict, deque
from heapq import heappop, heappush
from random import Random
from statistics import mean, quantiles

from .charts import swap_chart


SCENARIOS = ("swap", "stable", "equal", "burst")
POLICIES = ("uniform", "round_robin", "least_loaded", "thompson")


def potential_outcomes(seed, n):
    # Layout is (task, specialist within its class, attempt, duration/win).
    # Each task belongs to one class, with four workers and up to two attempts.
    rng = Random(seed)
    return array("d", (rng.random() for _ in range(n * 4 * 2 * 2)))


class Dispatcher:
    """The policy observes current load, affordable routes and resolved outcomes."""

    def __init__(self, policy, seed, window):
        if policy not in POLICIES:
            raise ValueError("Unknown synthetic policy")
        self.policy = policy
        self.rng = Random(seed + 700_000)
        self.next = [0] * 3
        self.history = [[deque(maxlen=window) for _ in range(4)] for _ in range(3)]

    def choose(self, group, available, load):
        if self.policy == "uniform":
            return self.rng.choice(available)
        if self.policy == "thompson":
            def sample(w):
                h = self.history[group][w]
                wins = sum(h)
                return self.rng.betavariate(1 + wins, 1 + len(h) - wins)
            return max(available, key=sample)
        if self.policy == "least_loaded":
            minimum = min(load[w] for w in available)
            available = [w for w in available if load[w] == minimum]
        chosen = min(available, key=lambda w: (w - self.next[group]) % 4)
        self.next[group] = (chosen + 1) % 4
        return chosen


def run(cfg, seed, scenario, policy, draws, *, trace=None):
    if scenario not in SCENARIOS:
        raise ValueError("Unknown scenario")
    n = cfg["tasks"]
    burst = cfg["burst_size"] if scenario == "burst" else 1
    prices = cfg["burst_prices"] if scenario == "burst" else [1] * 4
    arrival = [(i // burst) * burst * cfg["arrival_ms"] for i in range(n)]
    load = [[0] * 4 for _ in range(3)]
    waiting = [deque() for _ in range(3)]
    dispatch = Dispatcher(policy, seed, cfg["window"])
    # Priority 0 resolves a worker before priority 1 expires a waiting request,
    # and both precede new arrivals. A reply exactly at its deadline counts.
    events = []
    terminal = [None] * n
    active = set()
    spent = attempts = timeouts = 0
    blocks = defaultdict(Counter)

    def finish(i, when, outcome):
        if terminal[i] is not None:
            raise RuntimeError("Duplicate terminal outcome")
        terminal[i] = (outcome, when - arrival[i])
        if outcome == "success":
            blocks[i // 250]["successes"] += 1

    def assign(group, now):
        nonlocal spent, attempts
        queue = waiting[group]
        while queue:
            i, attempt = queue[0]
            deadline = arrival[i] + cfg["deadline_ms"]
            if terminal[i] is not None:
                queue.popleft()
                continue
            if now >= deadline or spent + min(prices) > cfg["credits"]:
                finish(i, now, "expired" if now >= deadline else "budget")
                queue.popleft()
                continue
            eligible = [w for w in range(4) if load[group][w] < cfg["capacity"]
                        and spent + prices[w] <= cfg["credits"]]
            if not eligible:
                break
            queue.popleft()
            w = dispatch.choose(group, eligible, load[group])
            load[group][w] += 1
            active.add(i)
            spent += prices[w]
            attempts += 1
            blocks[i // 250][f"worker_{w}"] += 1
            k = 16 * i + 4 * w + 2 * attempt
            service = cfg["service_min_ms"] + int(draws[k] * (
                1 + cfg["service_max_ms"] - cfg["service_min_ms"]))
            limit = min(now + cfg["expiry_ms"], deadline)
            timeout = now + service > limit
            # Reliability is keyed by original submission index, even on retry.
            index = 3 - w if scenario in ("swap", "burst") and i >= n // 2 and w in (0, 3) else w
            p = cfg["equal_probability"] if scenario == "equal" else cfg["probabilities"][index]
            correct = not timeout and draws[k + 1] < p
            end = min(now + service, limit)
            heappush(events, (end, 0, i, attempt, w, timeout, correct))
            if trace is not None:
                trace.append((i, attempt, group, w, now, end, spent))

    submitted = 0
    while submitted < n or events:
        if submitted < n and (not events or arrival[submitted] < events[0][0]):
            i = submitted
            submitted += 1
            now = arrival[i]
            waiting[i % 3].append((i, 0))
            heappush(events, (now + cfg["deadline_ms"], 1, i))
        else:
            event = heappop(events)
            now, kind, i = event[:3]
            if kind == 1:
                if terminal[i] is None and i not in active:
                    finish(i, now, "expired")
                continue
            attempt, w, timeout, correct = event[3:]
            active.remove(i)
            load[i % 3][w] -= 1
            dispatch.history[i % 3][w].append(correct)
            timeouts += timeout
            if timeout and attempt == 0 and now < arrival[i] + cfg["deadline_ms"]:
                waiting[i % 3].append((i, 1))
            else:
                finish(i, now, "timeout" if timeout else "success" if correct else "incorrect")
        assign(i % 3, now)

    if active or None in terminal or spent > cfg["credits"] or any(map(sum, load)):
        raise RuntimeError("Simulation did not reconcile")
    counts = Counter(x for x, _ in terminal)
    durations = quantiles([ms for _, ms in terminal], n=100, method="inclusive")
    wins = counts["success"]
    row = dict(scenario=scenario, seed=seed, policy=policy, n=n, successes=wins,
               success_pct=100 * wins / n, credits=spent, attempts=attempts,
               attempt_timeouts=timeouts, timeouts=counts["timeout"], expired=counts["expired"],
               incorrect=counts["incorrect"], rejected=counts["budget"],
               credits_per_success=spent / wins if wins else None,
               p50_ms=durations[49], p95_ms=durations[94])
    return row, blocks


def compare(rows, cfg):
    by_seed = defaultdict(dict)
    for row in rows:
        by_seed[row["seed"]][row["policy"]] = row["success_pct"]
    delta = [v["thompson"] - v["least_loaded"] for v in by_seed.values()]
    rng = Random(cfg["bootstrap_seed"])
    distribution = [sum(rng.choices(delta, k=len(delta))) / len(delta)
                    for _ in range(cfg["bootstrap_reps"])]
    q = quantiles(distribution, n=200, method="inclusive")
    return {"means": {p: mean(v[p] for v in by_seed.values()) for p in POLICIES},
            "delta_pp": mean(delta), "low_pp": q[4], "high_pp": q[194],
            "reached_five_points": mean(delta) >= 5 and q[4] > 0}


def simulation(output, cfg):
    from .develop import write_json, write_table
    output.mkdir(parents=True, exist_ok=True)
    rows, blocks = [], defaultdict(Counter)
    for seed in range(cfg["seed_start"], cfg["seed_start"] + cfg["seeds"]):
        draws = potential_outcomes(seed, cfg["tasks"])
        for scenario in SCENARIOS:
            for policy in POLICIES:
                row, series = run(cfg, seed, scenario, policy, draws)
                rows.append(row)
                for index, counts in series.items():
                    blocks[scenario, policy, index].update(counts)
    summary = {s: compare([r for r in rows if r["scenario"] == s], cfg) for s in SCENARIOS}
    series = []
    for (scenario, policy, block), counts in sorted(blocks.items()):
        attempts = sum(counts[f"worker_{w}"] for w in range(4))
        n = cfg["seeds"] * min(250, cfg["tasks"] - 250 * block)
        series.append(dict(scenario=scenario, policy=policy, first=250 * block + 1,
                           success_pct=100 * counts["successes"] / n, attempts=attempts,
                           **{f"share_{w}": counts[f"worker_{w}"] / attempts if attempts else None
                              for w in range(4)}))
    write_json(output / "simulation.json", summary)
    write_table(output / "simulation.csv", rows)
    write_table(output / "blocks.csv", series)
    swap_chart(output / "swap.svg", series)
    print("Simulation:", summary, flush=True)
