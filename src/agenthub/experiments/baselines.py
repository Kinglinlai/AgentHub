"""Prompt-free controls for the frozen virtual queue. No test outcomes enter choose()."""

from bisect import bisect_right
from dataclasses import dataclass
from random import Random

from ..core import Worker
from ..policies import random_quota, with_cutoffs
from .queueing import wait_us


SIMPLE = ("random", "round_robin", "cheap", "weighted", "pure_least", "shortest",
          "paced_random", "paced_round_robin", "paced_weighted", "paced_least",
          "paced_shortest", "deadline", "empirical")
HISTORICAL = ("deadline", "empirical")


@dataclass(frozen=True)
class Record:
    times: tuple
    correct_times: tuple

    @property
    def average(self):
        return sum(self.times) / len(self.times)

    def score(self, slack, joint):
        if joint:
            return bisect_right(self.correct_times, slack) / len(self.times)
        # Independence approximation P(correct) * P(service <= slack).
        return len(self.correct_times) * bisect_right(self.times, slack) / len(self.times)**2


def records(data):
    result = {}
    for j, name in enumerate(data.names):
        durations = [round(t * 1e6) for t in data.times[:data.nfit, j]]
        correct = data.correct[:data.nfit, j]
        result[name] = Record(tuple(sorted(durations)),
                              tuple(sorted(t for t, y in zip(durations, correct, strict=True) if y)))
    return result


class Rule:
    def __init__(self, policy, pool, grid, histories, slots, cancel, seed, stats, reference=None):
        if policy not in SIMPLE:
            raise ValueError("Unknown control")
        self.policy, self.pool, self.grid = policy, pool, grid
        self.histories, self.slots, self.cancel = histories, slots, cancel
        self.stats = stats
        self.mean = {m: v.average for m, v in stats.items()}
        self.count = dict.fromkeys(stats, 0)
        self.rng = Random(seed + 1_000_000)
        self.ties = Random(seed + 3_000_000)
        self.upgrade = with_cutoffs(float, reference) if reference is not None else None
        self.calibration = []

    def choose(self, scores, budget, now, deadline, active, waiting):
        # Ignore prompt scores even when the shared simulator supplies them.
        p = self.policy
        standard, premium = self.pool.standard, self.pool.premium
        eligible = standard + premium if budget.slots else standard

        def wait(m):
            return wait_us(now, self.slots, active[m], waiting[m], self.histories[m], self.cancel)

        if p in HISTORICAL:
            probs = {m: r.score(deadline - now - wait(m), p == "empirical")
                     for m, r in self.stats.items()}
            offer = self.pool.offer(probs)
            if self.upgrade is None:  # validation only, collect gains under quota pacing
                self.calibration.append(offer.gain)
                tier = random_quota(None, budget, self.rng)
            else:
                tier = self.upgrade(offer.gain, budget, self.rng)
            return tier, offer.model(tier)

        if p.startswith("paced_"):
            tier = random_quota(None, budget, self.rng)
            eligible = standard if tier is Worker.STANDARD else premium
            p = p.removeprefix("paced_")
        if p == "random":
            model = self.ties.choice(eligible)
        elif p == "shortest":
            model = min(eligible, key=lambda m: wait(m) + self.mean[m])
        elif p in ("round_robin", "weighted"):
            # Smooth weighted round robin. Unit weights give plain rotation.
            weights = {m: 1/self.mean[m] if p == "weighted" else 1 for m in eligible}
            for m in eligible:
                self.count[m] += weights[m]
            model = max(eligible, key=self.count.get)
            self.count[model] -= sum(weights.values())
        else:
            if p == "cheap":
                eligible = standard
            model = min(eligible, key=lambda m: (len(waiting[m]), len(active[m]), self.ties.random()))
        return (Worker.STANDARD if model in standard else Worker.PREMIUM), model
