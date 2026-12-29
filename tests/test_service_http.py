"""End-to-end service checks. All connections stay on ephemeral loopback ports."""

from pathlib import Path
import time

import pytest

from agenthub.demo.cluster import CTX, cluster, end, task
from agenthub.demo.scenarios import live, benchmark
from agenthub.service.worker import work


def test_unattended_worker_and_disconnected_requester(tmp_path):
    with cluster(tmp_path / "unattended.db", 5, []) as c:
        receipts = [c.http("/tasks", task(i)) for i in range(5)]
        # Requests are durable before there is a worker or an open requester socket.
        worker = CTX.Process(target=work, args=(c.port, "standalone"))
        worker.start()
        try:
            stop = time.monotonic() + 10
            while time.monotonic() < stop and c.http("/health")["feedback"] < 5:
                time.sleep(.05)
            for receipt in receipts:
                status = c.http(receipt["receipt"])
                assert status["state"] == "success"
                assert len(status["attempts"]) == 1
            assert c.http("/health") == {"feedback": 5, "remaining": 0}
            c.http("/tasks/missing", expect=404)
            c.http("/tasks", {"id": "bad"}, expect=400)
        finally:
            end(worker, kill=True)


def test_real_crashes_and_duplicate_delivery(tmp_path):
    stats = live(tmp_path, fault=True)
    assert stats["outcomes"] == {"success": 98, "incorrect": 2}
    assert stats["attempts"] == stats["spent"] == stats["feedback"] == 102
    assert stats["unresolved"] == 0
    assert sorted(stats["last_credit_race"]) == ["rejected", "success"]


def test_local_http_scorer_matches_cached_replay(tmp_path):
    root = Path(__file__).resolve().parents[1]
    if not (root / "data/local/cutoffs.json").is_file():
        pytest.skip("Run develop to build the local replay inputs")
    stats = benchmark(root, tmp_path)
    assert stats["tasks"] == 40
    assert stats["mismatches"] == 0
    assert stats["virtual_elapsed_us"] > 0
    assert stats["spent"] <= stats["cap"]
