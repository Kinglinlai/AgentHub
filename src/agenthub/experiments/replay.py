"""The evaluator owns paired outcomes. Only the selected worker is charged."""

from collections import Counter, deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from math import isfinite
from random import Random

from ..core import Budget, Request, Worker
from ..policies import Policy


@dataclass(frozen=True, slots=True)
class Outcome:
    correct: int
    seconds: float

    def __post_init__(self):
        if self.correct not in (0, 1) or not isfinite(self.seconds) or self.seconds <= 0:
            raise ValueError("Expected a binary score and a finite positive duration")

    def success(self, deadline: float) -> bool:
        return bool(self.correct and self.seconds <= deadline)


@dataclass(frozen=True, slots=True)
class Example:
    request: Request
    standard: Outcome
    premium: Outcome


@dataclass(frozen=True, slots=True)
class Decision:
    worker: Worker
    reward: bool
    timed_out: bool
    elapsed: float
    credits_left: int


Update = Callable[[bool], None]
Snapshot = Callable[[Request, Worker], Update]


def replay(stream: Sequence[Example], policy: Policy, deadline: float,
           percent: int, seed: int, *, snapshot: Snapshot | None = None,
           audits: set[int] | None = None, delay: int = 0) -> list[Decision]:
    # Positive infinity disables timeouts for the accuracy-only diagnostic.
    if not deadline > 0:
        raise ValueError("Invalid deadline")
    if delay < 0:
        raise ValueError("Negative feedback delay")
    budget = Budget.start(len(stream), percent)
    rng = Random(seed)
    trace = []
    pending = deque()
    for i, item in enumerate(stream):
        worker = policy(item.request, budget, rng)
        budget = budget.issue(worker)
        # Capture the prediction at dispatch, before the selected outcome is visible.
        audited = audits is None or i in audits
        update = snapshot(item.request, worker) if snapshot and audited else None
        outcome = item.premium if worker is Worker.PREMIUM else item.standard
        trace.append(Decision(worker, outcome.success(deadline), outcome.seconds > deadline,
                              min(deadline, outcome.seconds), budget.credits))
        if update is not None:
            pending.append((i + delay, update, trace[-1].reward))
        # The first update with delay 25 can influence decision 27, not 26.
        while pending and pending[0][0] <= i:
            _, deliver, reward = pending.popleft()
            deliver(reward)
    return trace


def disagreement(stream: Sequence[Example], deadline: float) -> dict[str, int]:
    counts = Counter((x.standard.success(deadline), x.premium.success(deadline)) for x in stream)
    return {"both": counts[True, True], "standard_only": counts[True, False],
            "premium_only": counts[False, True], "neither": counts[False, False]}


def oracle(cells: dict[str, int], percent: int) -> tuple[int, int]:
    """Return (successes, upgrades) for the offline bound, never a policy."""
    slots = Budget.start(sum(cells.values()), percent).slots
    upgrades = min(slots, cells["premium_only"])
    return cells["both"] + cells["standard_only"] + upgrades, upgrades
