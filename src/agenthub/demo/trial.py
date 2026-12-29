"""One isolated demo process, including broker and worker startup and shutdown."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from .scenarios import benchmark, live, simulator


def trial(root, output, control):
    stats = {}
    with TemporaryDirectory(dir=root / "data/local") as temp:
        folder = Path(temp)
        start = perf_counter()
        stats["live"] = live(folder, fault=not control)
        stats["live_seconds"] = perf_counter() - start
        if not control:
            start = perf_counter()
            stats["benchmark"] = benchmark(root, folder)
            stats["benchmark_seconds"] = perf_counter() - start
            start = perf_counter()
            stats["simulation"] = simulator(root)
            stats["simulation_seconds"] = perf_counter() - start
        for trace in folder.glob("*.csv"):
            (output / trace.name).write_bytes(trace.read_bytes())
    (output / "metrics.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    trial(Path.cwd(), Path(sys.argv[1]), sys.argv[2] == "control")
