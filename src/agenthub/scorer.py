"""Portable, standard-library inference for a pair of exported logistic models."""

import json
import math
import re
import string
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .core import Request

TOKEN = re.compile(r"(?u)\b\w\w+\b")
FAMILIES = ("binary", "short_choice", "extended_choice", "other")


def option_count(prompt: str) -> int:
    options = prompt.rsplit("## Options:", 1)[-1]
    labels = re.findall(r"(?m)^(?:\(([A-J])\)|([A-J])\.)\s+", options)
    return len({a or b for a, b in labels})


def features(request: Request, use_family: bool) -> list[float]:
    text = request.prompt
    n = max(len(text), 1)
    values = [math.log1p(len(text)), len(text.split()), sum(map(str.isdigit, text)) / n,
              sum(c in string.punctuation for c in text) / n,
              text.count("\n") + 1, option_count(text)]
    if use_family:
        values.extend(int(request.family == name) for name in FAMILIES)
    return values


def sigmoid(x: float) -> float:
    e = math.exp(-abs(x))
    return 1 / (1 + e) if x >= 0 else e / (1 + e)


def gain(logits) -> float:
    return sigmoid(logits[1]) - sigmoid(logits[0])


@dataclass
class Scorer:
    family: bool
    center: list[float]
    scale: list[float]
    vocabulary: dict[str, int]
    idf: list[float]
    coefficients: list[list[float]]
    intercepts: list[float]

    @classmethod
    def load(cls, path: Path) -> "Scorer":
        return cls(**json.loads(path.read_text(encoding="utf-8")))

    def encode(self, request: Request) -> dict[int, float]:
        numeric = features(request, self.family)
        row = {i: (x - self.center[i]) / self.scale[i] for i, x in enumerate(numeric)}
        if self.vocabulary:
            counts = Counter(self.vocabulary[t] for t in TOKEN.findall(request.prompt.lower())
                             if t in self.vocabulary)
            weighted = {len(numeric) + i: n * self.idf[i] for i, n in counts.items()}
            norm = math.sqrt(sum(v * v for v in weighted.values()))
            if norm:
                row.update((i, v / norm) for i, v in weighted.items())
        return row

    def logits(self, row: dict[int, float]) -> tuple[float, float]:
        def dot(j):
            weights = self.coefficients[j]
            return self.intercepts[j] + sum(weights[i] * v for i, v in row.items())
        return dot(0), dot(1)

    def predict(self, request: Request) -> tuple[float, float]:
        a, b = self.logits(self.encode(request))
        return sigmoid(a), sigmoid(b)
