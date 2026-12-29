"""Online policies. Each instance belongs to a single replay stream."""

from collections import defaultdict, deque
from random import Random

from .core import Budget, Request, Worker
from .policies import random_quota, with_cutoffs
from .scorer import sigmoid


class Correction:
    """Update just the selected worker's log-odds, using its dispatch prediction."""

    def __init__(self, logits, eta: float):
        self.logits = logits
        self.eta = eta
        self.offset = {worker: 0.0 for worker in Worker}

    def probability(self, request: Request, worker: Worker):
        index = int(worker is Worker.PREMIUM)
        return sigmoid(self.logits(request)[index] + self.offset[worker])

    def score(self, request: Request):
        return (self.probability(request, Worker.PREMIUM)
                - self.probability(request, Worker.STANDARD))

    def snapshot(self, request: Request, worker: Worker):
        p = self.probability(request, worker)

        def deliver(success: bool):
            b = 0.99 * self.offset[worker] + self.eta * (success - p)
            self.offset[worker] = min(3.0, max(-3.0, b))

        return deliver


class Thompson:
    def __init__(self, window: int, seed: int):
        self.rng = Random(seed)
        self.history = defaultdict(lambda: deque(maxlen=window))

    def score(self, request: Request):
        def sample(worker):
            history = self.history[request.family, worker]
            wins = sum(history)
            return self.rng.betavariate(1 + wins, 1 + len(history) - wins)

        return sample(Worker.PREMIUM) - sample(Worker.STANDARD)

    def snapshot(self, request: Request, worker: Worker):
        return self.history[request.family, worker].append


def exploring(score, reference, fraction: float, seed: int):
    """Use independent random streams for the mask, exploration and cutoff ties."""
    greedy = with_cutoffs(score, reference)
    mask = Random(seed + 2_000_000)
    action = Random(seed + 3_000_000)

    def choose(request: Request, budget: Budget, rng: Random):
        if mask.random() < fraction:
            return random_quota(request, budget, action)
        return greedy(request, budget, rng)

    return choose
