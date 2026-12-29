"""Named two-price model pools. Inference requires only the standard library."""

from dataclasses import dataclass
import json
from math import isfinite

from .core import Request, Worker
from .scorer import features, sigmoid


@dataclass(frozen=True, slots=True)
class Offer:
    standard: str
    premium: str
    gain: float

    def model(self, tier: Worker) -> str:
        return self.premium if tier is Worker.PREMIUM else self.standard


@dataclass(frozen=True, slots=True)
class Pool:
    standard: tuple[str, ...]
    premium: tuple[str, ...]

    def __post_init__(self):
        ids = self.standard + self.premium
        if not self.standard or not self.premium or not all(ids) or len(set(ids)) != len(ids):
            raise ValueError("Require distinct named models and both price tiers")

    @classmethod
    def from_registry(cls, models):
        if any(m["credits"] not in (1, 3) for m in models):
            raise ValueError("Only one- and three-credit models are supported")
        return cls(*(tuple(m["id"] for m in models if m["credits"] == price)
                     for price in (1, 3)))

    def offer(self, probabilities: dict[str, float]) -> Offer:
        # max returns the first candidate in the registry on a tie.
        if any(not 0 <= probabilities[m] <= 1 for m in self.standard + self.premium):
            raise ValueError("Invalid success probability")
        lo = max(self.standard, key=probabilities.__getitem__)
        hi = max(self.premium, key=probabilities.__getitem__)
        return Offer(lo, hi, probabilities[hi] - probabilities[lo])


@dataclass
class NumericRouter:
    center: list[float]
    scale: list[float]
    weights: dict[str, list[float]]
    intercepts: dict[str, float]

    @classmethod
    def load(cls, path):
        return cls(**json.loads(path.read_text(encoding="utf-8")))

    def predict(self, request: Request) -> dict[str, float]:
        values = features(request, True)
        row = [(x - mu) / sd for x, mu, sd in zip(values, self.center, self.scale, strict=True)]
        scores = {}
        for name, weights in self.weights.items():
            z = self.intercepts[name] + sum(w * x for w, x in zip(weights, row, strict=True))
            if not isfinite(z):
                raise ValueError("Invalid logit")
            scores[name] = sigmoid(z)
        return scores
