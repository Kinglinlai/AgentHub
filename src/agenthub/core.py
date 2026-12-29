"""Values visible to a policy. Worker outcomes live in experiments, never here."""

from dataclasses import dataclass
from enum import Enum


class Worker(Enum):
    STANDARD = 1
    PREMIUM = 3


@dataclass(frozen=True, slots=True)
class Request:
    prompt: str
    family: str | None = None


@dataclass(frozen=True, slots=True)
class Budget:
    remaining: int
    credits: int

    @classmethod
    def start(cls, n: int, percent: int) -> "Budget":
        if n < 1 or not 0 <= percent <= 100:
            raise ValueError("Require a nonempty stream and a quota from 0 to 100")
        return cls(n, n + 2 * (n * percent // 100))

    @property
    def slots(self) -> int:
        # One credit is reserved for every unanswered request.
        return min(self.remaining, (self.credits - self.remaining) // 2)

    def issue(self, worker: Worker) -> "Budget":
        if self.remaining <= 0 or self.credits - worker.value < self.remaining - 1:
            raise ValueError("Assignment would exhaust reserved credits or requests")
        return Budget(self.remaining - 1, self.credits - worker.value)
