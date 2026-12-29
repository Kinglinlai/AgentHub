"""Virtual time in integer microseconds. Only the event loop sees recorded outcomes."""

from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass
from heapq import heapify, heappop, heappush, heapreplace
from itertools import accumulate
from random import Random
from statistics import mean, quantiles

from ..core import Budget, Worker
from ..policies import with_cutoffs


@dataclass(frozen=True)
class Traffic:
    arrival: int
    overhead: int
    scores: dict  # model -> probabilities on a grid ending at the original deadline
    outcomes: dict  # model -> (correct, service duration), evaluator access only


@dataclass
class Credits:
    """Reserve at enqueue, charge at issue. Expiry cannot create extra upgrades."""
    remaining: int
    cap: int
    quota: int
    held: int = 0
    spent: int = 0
    reserved_upgrades: int = 0
    paid_upgrades: int = 0

    def view(self):
        free = self.cap - self.held - self.spent
        upgrades = self.quota - self.reserved_upgrades - self.paid_upgrades
        return Budget(self.remaining, min(free, self.remaining + 2 * upgrades))

    def reserve(self, tier):
        self.view().issue(tier)  # enforces base credit for every unassigned request
        self.remaining -= 1
        self.held += tier.value
        self.reserved_upgrades += int(tier is Worker.PREMIUM)

    def release(self, tier, issued):
        self.held -= tier.value
        self.reserved_upgrades -= int(tier is Worker.PREMIUM)
        if issued:
            self.spent += tier.value
            self.paid_upgrades += int(tier is Worker.PREMIUM)
        if (self.held < 0 or self.reserved_upgrades < 0 or self.paid_upgrades > self.quota
                or self.spent + self.held + self.remaining > self.cap):
            raise RuntimeError("Reservation imbalance")


class ServiceHistory:
    """Conditional mean remaining occupancy, using fit durations only."""
    def __init__(self, durations):
        self.times = sorted(durations)
        self.sums = list(accumulate(self.times, initial=0))
        if not self.times or self.times[0] <= 0:
            raise ValueError("Invalid service history")

    def remaining(self, age, until_cancel):
        start = bisect_right(self.times, age)
        n = len(self.times)
        if start == n:
            # A censored outlier beyond our training support.
            return self.times[-1] if until_cancel is None else until_cancel
        end = n if until_cancel is None else bisect_right(self.times, age + until_cancel)
        total = self.sums[end] - self.sums[start] - age * (end - start)
        return (total + (n - end) * (until_cancel or 0)) / (n - start)


def wait_us(now, slots, active, waiting, history, cancel):
    if len(active) < slots:
        return 0
    # Active entries contain only issue time and the client's absolute deadline.
    available = [history.remaining(now - issue, None if cancel is None else deadline + cancel - now)
                 for issue, deadline in active.values()]
    heapify(available)
    for deadline in waiting.values():
        start = available[0]
        slack = deadline - now - start
        if slack > 0:
            work = history.remaining(0, None if cancel is None else slack + cancel)
            heapreplace(available, start + work)
    return available[0]


def probability(grid, probabilities, slack):
    if slack <= 0:
        return 0.
    if slack >= grid[-1]:
        return probabilities[-1]
    j = bisect_left(grid, slack)
    x, p = (grid[j-1], probabilities[j-1]) if j else (0, 0.)
    return p + (slack - x) * (probabilities[j] - p) / (grid[j] - x)


class Scheduler:
    def __init__(self, pool, grid, histories, cutoffs, seed, policy, slots, cancel):
        if policy not in ("fixed", "least_loaded", "aware") or slots < 1:
            raise ValueError("Invalid scheduling configuration")
        self.pool, self.grid, self.histories = pool, grid, histories
        self.slots, self.cancel, self.policy = slots, cancel, policy
        self.rng = Random(seed + 1_000_000)
        self.upgrade = with_cutoffs(lambda gain: gain, cutoffs)

    def choose(self, scores, budget, now, deadline, active, waiting):
        probabilities = {m: p[-1] for m, p in scores.items()}
        if self.policy == "aware":
            for m in scores:
                wait = wait_us(now, self.slots, active[m], waiting[m], self.histories[m], self.cancel)
                probabilities[m] = probability(self.grid, scores[m], deadline-now-wait)
        offer = self.pool.offer(probabilities)
        tier = self.upgrade(offer.gain, budget, self.rng)
        model = offer.model(tier)
        if self.policy == "least_loaded":
            choices = self.pool.standard if tier is Worker.STANDARD else self.pool.premium
            model = min(choices, key=lambda m: (len(waiting[m]), len(active[m]), -probabilities[m]))
        return tier, model


def simulate(traffic, router, percent, *, trace=None):
    """Jobs join their chosen queue after preprocessing. Finish ties beat expiry."""
    n = len(traffic)
    initial = Budget.start(n, percent)
    credits = Credits(n, initial.credits, initial.slots)
    names = router.pool.standard + router.pool.premium
    active = {m: {} for m in names}
    waiting = {m: {} for m in names}  # insertion order is FIFO, with arbitrary expiry
    deadlines = [r.arrival + router.grid[-1] for r in traffic]
    ready = [r.arrival + r.overhead for r in traffic]
    # Release, expire, then enqueue at identical timestamps.
    events = [(min(ready[i], deadlines[i]), 2, i) for i in range(n)]
    heapify(events)
    routes = {}
    counts, busy, calls = Counter(), Counter(), Counter()
    resolved, latencies, waits = set(), [], []
    late_work = 0
    last_response = last_release = 0

    def finish(i, status, when, issued=None, released=None):
        nonlocal last_response
        if i in resolved or when > deadlines[i]:
            raise RuntimeError("Invalid resolution")
        resolved.add(i)
        counts[status] += 1
        last_response = max(last_response, when)
        latencies.append(when - traffic[i].arrival)
        waits.append(max(0, (when if issued is None else issued) - ready[i]))
        if trace is not None:
            tier, model = routes.get(i, (None, None))
            trace.append(dict(index=i, model=model, issued=issued, released=released,
                              arrival=traffic[i].arrival, status=status, finished=when,
                              credits=tier.value if issued is not None else 0))

    def dispatch(model, now):
        nonlocal late_work, last_release
        q = waiting[model]
        while q and len(active[model]) < router.slots:
            i = next(iter(q))
            deadline = q.pop(i)
            if now >= deadline:
                credits.release(routes[i][0], False)
                finish(i, "expired", deadline)
                continue
            credits.release(routes[i][0], True)
            calls[model] += 1
            active[model][i] = now, deadline
            # The policy has already committed its choice. No pending duration
            # or cancellation event is visible in the scheduler's state.
            correct, duration = traffic[i].outcomes[model]
            end = now + duration
            release = end if router.cancel is None else min(end, deadline + router.cancel)
            last_release = max(last_release, release)
            heappush(events, (release, 0, i))
            late_work += max(0, release - deadline)
            busy[model] += release - now
            status = "timeout" if end > deadline else "correct" if correct else "wrong"
            # Record the eventual response here. Only a release event can free the slot.
            finish(i, status, min(end, deadline), now, release)

    while events:
        now, event, i = heappop(events)
        if event == 0:
            _, model = routes[i]
            del active[model][i]
            dispatch(model, now)
        elif event == 1:
            tier, model = routes[i]
            if i in waiting[model]:
                del waiting[model][i]
                credits.release(tier, False)
                finish(i, "expired", now)
        else:
            if now >= deadlines[i]:
                credits.remaining -= 1
                finish(i, "expired", now)
                continue
            tier, model = router.choose(traffic[i].scores, credits.view(), now, deadlines[i],
                                        active, waiting)
            routes[i] = tier, model
            credits.reserve(tier)
            waiting[model][i] = deadlines[i]
            if len(active[model]) == router.slots:
                heappush(events, (deadlines[i], 1, i))
            dispatch(model, now)

    paid = sum(calls[m] for m in router.pool.premium)
    if (len(resolved) != n or credits.held or credits.reserved_upgrades or credits.remaining
            or any(active.values()) or any(waiting.values()) or paid != credits.paid_upgrades
            or sum(calls.values()) + counts["expired"] != n
            or credits.spent != sum(calls.values()) + 2 * paid or credits.spent > credits.cap):
        raise RuntimeError("Queue accounting failed")
    first = min(r.arrival for r in traffic)
    horizon = max(last_release, last_response) - first
    q = quantiles(latencies, n=100, method="inclusive") if n > 1 else latencies * 99
    return dict(n=n, success=counts["correct"], wrong=counts["wrong"], timeout=counts["timeout"],
                expired=counts["expired"], success_pct=100*counts["correct"]/n,
                credits=credits.spent, cap=credits.cap, premium=paid,
                credits_per_success=credits.spent/counts["correct"] if counts["correct"] else None,
                wait_ms=mean(waits)/1000, p50_ms=q[49]/1000, p95_ms=q[94]/1000, p99_ms=q[98]/1000,
                useful_per_s=counts["correct"]*1e6/(last_response-first), late_work_s=late_work/1e6,
                **{f"util_{m}": busy[m]/(router.slots*horizon) for m in names},
                **{f"calls_{m}": calls[m] for m in names})
