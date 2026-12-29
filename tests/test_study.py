from pathlib import Path
import tomllib

import pytest

from agenthub.core import Request
from agenthub.experiments.replay import Example, Outcome
from agenthub.experiments.study import paired_intervals, verify
from agenthub.experiments.synthetic import run, potential_outcomes
from agenthub.policies import standard

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = tomllib.loads((ROOT / "configs/study.toml").read_text())
CFG = PROTOCOL["simulation"]


def test_frozen_configuration_rejects_tampering(tmp_path):
    path = tmp_path / "frozen.toml"
    path.write_text("eta = 0.8")
    with pytest.raises(ValueError, match="Frozen configuration"):
        verify(tmp_path, path, PROTOCOL)


def test_paired_resample_has_zero_difference_for_identical_policies():
    examples = [Example(Request(str(i), str(i % 2)), Outcome(i % 2, 0.25), Outcome(1, 0.25))
                for i in range(10)]
    settings = dict(primary_order_seed=1000, bootstrap_seed=1138, bootstrap_reps=50,
                    deadline_s=.502, primary_percent=30)
    intervals, draws = paired_intervals(examples, dict(length=standard, frozen=standard),
                                        None, None, settings, ["clean"])
    assert intervals["clean"] == {"low_pp": 0, "high_pp": 0}
    assert len(draws) == 50


def test_hand_trace_timeout_retry_budget_and_exact_deadline():
    # Three classes submit at 0, 10, 20 ms. The first worker needs 11 ms,
    # so its lease ends at 10 and a retry consumes the last available spare
    # credit. The retry finishes at the deadline. Request 3 is unaffordable.
    cfg = CFG | dict(tasks=3, credits=3, arrival_ms=10, expiry_ms=10, deadline_ms=20,
                     service_min_ms=10, service_max_ms=11)
    draws = [0.0] * 48
    draws[0] = 0.9
    trace = []
    row, _ = run(cfg, 1, "stable", "round_robin", draws, trace=trace)
    assert trace == [(0, 0, 0, 0, 0, 10, 1), (0, 1, 0, 1, 10, 20, 2),
                     (1, 0, 1, 0, 10, 20, 3)]
    assert row["attempt_timeouts"] == 1
    assert row["successes"] == 2 and row["rejected"] == 1 and row["credits"] == 3
    assert row["p50_ms"] == 10


def test_reliability_swap_and_seed_replay():
    cfg = CFG | dict(tasks=6, arrival_ms=100, service_min_ms=10, service_max_ms=10)
    draws = [0.0, 0.90] * (6 * 8)
    # Only each class's first worker succeeds before the swap. Second assignments
    # go to slot 1 under round robin. Pin the first request of the second half
    # to check the reversal by changing the stream size instead.
    assert run(cfg, 1, "stable", "round_robin", draws)[0]["successes"] == 3
    tiny = cfg | dict(tasks=2)
    assert run(tiny, 1, "swap", "round_robin", draws)[0]["successes"] == 1
    assert run(tiny, 1, "stable", "round_robin", draws)[0]["successes"] == 2
    seed = CFG["pilot_seed"]
    d = potential_outcomes(seed, 60)
    a = run(CFG | dict(tasks=60), seed, "swap", "thompson", d)
    run(CFG | dict(tasks=60), seed, "swap", "uniform", d)
    assert a == run(CFG | dict(tasks=60), seed, "swap", "thompson", d)


def test_capacity_pressure_expires_queued_work():
    cfg = CFG | dict(tasks=24, burst_size=24, credits=100, capacity=1,
                     expiry_ms=30, deadline_ms=30, service_min_ms=30, service_max_ms=30)
    row, _ = run(cfg, 2, "burst", "least_loaded", [0.0] * 384)
    assert row["successes"] == row["expired"] == 12
    assert row["credits"] == 21
