"""Bridge the frozen scorer and cached development outcomes to the live broker."""

import json
import tomllib
from random import Random

from ..core import Budget
from ..experiments.pilot import load
from ..experiments.source import checksum
from ..policies import with_cutoffs
from ..scorer import Scorer, gain
from .broker import check


class Benchmark:
    prices = {"standard": 1, "premium": 3}

    def __init__(self, root, size=40):
        cfg = tomllib.loads((root / "configs/frozen.toml").read_text(encoding="utf-8"))
        local = root / "data/local"
        model = local / "router.json"
        if checksum(model) != cfg["model_sha256"]:
            raise ValueError("Model does not match the frozen configuration")
        scorer = Scorer.load(model)
        _, validation = load(local, cfg)
        Random(cfg["primary_order_seed"]).shuffle(validation)
        self.examples = validation[:size]
        self.size = len(self.examples)
        self.deadline = cfg["deadline_s"]
        self.pct = cfg["primary_percent"]
        self.budget = Budget.start(self.size, self.pct)
        self.seed = cfg["primary_order_seed"] + 1_000_000
        ref = json.loads((local / "cutoffs.json").read_text(encoding="utf-8"))
        self.identity = f"benchmark-{self.size}-{checksum(model)}-{checksum(local / 'cutoffs.json')}"
        self.policy = with_cutoffs(lambda r: gain(scorer.logits(scorer.encode(r))), ref["gain"])
        # Snapshot the tie-break RNG before each position. A retried dispatch or
        # restart must not consume additional random draws.
        self._states = [Random(self.seed).getstate()]
        self._budgets = [self.budget]

    def choose(self, position, credits):
        rng = Random(self.seed)
        while len(self._states) <= position + 1:
            i = len(self._states) - 1
            rng.setstate(self._states[i])
            choice = self.policy(self.examples[i].request, self._budgets[i], rng)
            self._budgets.append(self._budgets[i].issue(choice))
            self._states.append(rng.getstate())
        check(self._budgets[position].credits == credits, "replay budget drift", 409)
        rng.setstate(self._states[position])
        worker = self.policy(self.examples[position].request, self._budgets[position], rng)
        return worker.name.lower()

    def verify(self, position, worker, result):
        check(result == f"{worker}/{position}", "invalid response reference")
        outcome = getattr(self.examples[position], worker)
        status = ("timeout" if outcome.seconds > self.deadline else
                  "success" if outcome.correct else "incorrect")
        return status, round(min(outcome.seconds, self.deadline) * 1_000_000)


class NamedBenchmark:
    """Model worker emulator. Recorded service outcomes are revealed only at issue."""

    def __init__(self, stream, scheduler, pct, identity):
        self.stream = stream
        self.scheduler = scheduler
        self.seed = scheduler.rng.getstate()
        self.size = len(stream)
        self.budget = Budget.start(self.size, pct)
        self.identity = "named-" + identity
        self.prices = {m: 1 for m in scheduler.pool.standard} | {m: 3 for m in scheduler.pool.premium}
        self.deadline = scheduler.grid[-1]
        self.order = sorted(range(self.size), key=lambda i: (self.ready(i), i))

    def ready(self, i):
        task = self.stream[i]
        return task.arrival + min(task.overhead, self.deadline)

    def perform(self, i, model, now, deadline):
        correct, duration = self.stream[i].outcomes[model]
        end = now + duration
        delay = self.scheduler.cancel
        release = end if delay is None else min(end, deadline + delay)
        status = "timeout" if end > deadline else "success" if correct else "incorrect"
        return status, min(end, deadline), release
