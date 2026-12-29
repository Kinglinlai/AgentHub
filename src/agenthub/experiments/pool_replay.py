"""Model fitting and paired streaming comparisons on a common, complete matrix."""

from collections import Counter
from dataclasses import dataclass
from random import Random
import warnings

from scipy.sparse import csr_matrix
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from ..core import Budget, Request, Worker
from ..policies import standard, with_cutoffs
from ..pools import NumericRouter, Offer, Pool
from ..scorer import features
from .replay import Example, replay


def train(rows, names, deadline, c):
    """Only fit rows enter the feature transform and the per-model targets."""
    scaler = StandardScaler()
    x = csr_matrix(scaler.fit_transform([features(row.request, True) for row in rows]))
    weights, intercepts, positives = {}, {}, {}
    for name in names:
        y = [row.outcomes[name].success(deadline) for row in rows]
        positives[name] = sum(y)
        if len(set(y)) != 2:
            raise ValueError(f"Cannot train a binary classifier for {name}")
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConvergenceWarning)
            model = LogisticRegression(C=c, solver="lbfgs", max_iter=1000, tol=1e-7).fit(x, y)
        weights[name] = model.coef_[0].tolist()
        intercepts[name] = float(model.intercept_[0])
    return NumericRouter(scaler.mean_.tolist(), scaler.scale_.tolist(), weights, intercepts), positives


def choose_policy(offers: dict[Request, Offer], reference: dict, policy: str):
    # Scoring and tie-breaking see the current request and predictions only.
    if policy == "cheap":
        return standard
    if policy == "length":
        return with_cutoffs(lambda r: len(r.prompt), reference["length"])
    if policy == "gain":
        return with_cutoffs(lambda r: offers[r].gain, reference["gain"])
    raise ValueError(f"Unknown policy: {policy}")


def cutoffs(pool, forecasts):
    return dict(length=sorted(len(r.prompt) for r in forecasts),
                gain=sorted(pool.offer(probs).gain for probs in forecasts.values()))


@dataclass
class Panel:
    """Each prompt has a named model per tier, shared by all pacing rules."""
    pool: Pool
    offers: dict[Request, Offer]
    examples: list[Example]
    policies: dict
    ceiling: int

    def trace(self, indices, policy, cfg, seed):
        return replay([self.examples[i] for i in indices], self.policies[policy],
                      cfg["deadline_s"], cfg["primary_percent"], seed + 1_000_000)

    def run(self, indices, policy, cfg, seed):
        trace = self.trace(indices, policy, cfg, seed)
        calls = Counter(self.offers[self.examples[i].request].model(d.worker)
                        for i, d in zip(indices, trace, strict=True))
        n = len(indices)
        initial = Budget.start(n, cfg["primary_percent"])
        upgrades = sum(calls[m] for m in self.pool.premium)
        spent = sum(d.worker.value for d in trace)
        wins = sum(d.reward for d in trace)
        if (len(trace) != n or sum(calls.values()) != n or upgrades > initial.slots
                or spent != n + 2 * upgrades or initial.credits - spent != trace[-1].credits_left
                or spent > initial.credits or wins > self.ceiling):
            raise RuntimeError("Pool outcome or credit discrepancy")
        return dict(policy=policy, order_seed=seed, n=n, successes=wins, credits=spent,
                    cap=initial.credits, premium=upgrades, unused_slots=initial.slots - upgrades,
                    timeouts=sum(d.timed_out for d in trace), calls=dict(calls))


def panel(rows, pool, forecasts, reference, cfg):
    """Resolve offers before the evaluator looks up either corresponding outcome."""
    offers = {r: pool.offer(scores) for r, scores in forecasts.items()}
    policies = {k: choose_policy(offers, reference, k) for k in ("cheap", "length", "gain")}
    examples = []
    free = upgrade = 0
    for row in rows:
        offer = offers[row.request]
        examples.append(Example(row.request, row.outcomes[offer.standard], row.outcomes[offer.premium]))
        # A perfect oracle may select ANY model in each tier, even one the scorer never uses.
        if any(row.outcomes[m].success(cfg["deadline_s"]) for m in pool.standard):
            free += 1
        elif any(row.outcomes[m].success(cfg["deadline_s"]) for m in pool.premium):
            upgrade += 1
    ceiling = free + min(upgrade, Budget.start(len(rows), cfg["primary_percent"]).slots)
    return Panel(pool, offers, examples, policies, ceiling)


def order(n, seed):
    indices = list(range(n))
    Random(seed).shuffle(indices)
    return indices
