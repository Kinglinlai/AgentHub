"""One-shot routing policies and a common streaming quota rule."""

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable
from random import Random

from .core import Budget, Request, Worker

Policy = Callable[[Request, Budget, Random], Worker]
Score = Callable[[Request], float]


def standard(request: Request, budget: Budget, rng: Random) -> Worker:
    return Worker.STANDARD


def random_quota(request: Request, budget: Budget, rng: Random) -> Worker:
    return Worker.PREMIUM if rng.randrange(budget.remaining) < budget.slots else Worker.STANDARD


def paced(score: Score, reference: Iterable[Request]) -> Policy:
    """Spend on positive scores in the desired upper tail of a historical sample."""
    return with_cutoffs(score, map(score, reference))


def with_cutoffs(score: Score, history: Iterable[float]) -> Policy:
    """Freeze the reference distribution even if the score changes online."""
    scores = sorted(history)
    if not scores:
        raise ValueError("An independent reference sample is required")

    def choose(request: Request, budget: Budget, rng: Random) -> Worker:
        value = score(request)
        if value <= 0 or not budget.slots:
            return Worker.STANDARD
        if budget.slots == budget.remaining:
            return Worker.PREMIUM
        left = bisect_left(scores, value)
        right = bisect_right(scores, value)
        # Only ties at the moving cutoff need randomness. Use integer counts
        # to avoid rounding errors when the target falls on a rank boundary.
        excess = len(scores) * budget.slots - (len(scores) - right) * budget.remaining
        tied = (right - left) * budget.remaining
        if excess > 0 and (excess >= tied or rng.randrange(tied) < excess):
            return Worker.PREMIUM
        return Worker.STANDARD

    return choose
