"""Sample simultaneous RSS of the monitor and its entire local subprocess tree."""

import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

import psutil


def measure(parent, output, cpus, mode):
    output.mkdir(parents=True, exist_ok=True)
    peak = samples = max_children = 0
    outside_affinity = set()
    start = time.perf_counter()
    ticks = []
    proc = subprocess.Popen([sys.executable, "-m", "agenthub.demo.trial", str(output), mode])
    child = psutil.Process(proc.pid)
    next_sample = time.perf_counter()
    try:
        while proc.poll() is None:
            tick = time.perf_counter()
            ticks.append(tick)
            rss = 0
            processes = [parent, child]
            try:
                processes.extend(child.children(recursive=True))
            except psutil.NoSuchProcess:
                pass
            max_children = max(max_children, len(processes) - 1)
            for p in processes:
                try:
                    rss += p.memory_info().rss
                    if cpus:
                        outside_affinity.update(set(p.cpu_affinity()) - set(cpus))
                except psutil.NoSuchProcess:
                    continue
            peak = max(peak, rss)
            samples += 1
            if tick - start > 150:
                raise TimeoutError("Demo stalled")
            next_sample += .05
            time.sleep(max(0, next_sample - time.perf_counter()))
    finally:
        if proc.poll() is None:
            for p in reversed([child, *child.children(recursive=True)]):
                try:
                    p.kill()
                except psutil.NoSuchProcess:
                    pass
            proc.wait(timeout=10)
    seconds = time.perf_counter() - start
    if proc.returncode:
        raise RuntimeError(f"Trial failed with exit code {proc.returncode}")
    gaps = [1000 * (b-a) for a, b in zip(ticks, ticks[1:])]
    return dict(seconds=round(seconds, 3), peak_mib=round(peak / 2**20, 2),
                mean_gap_ms=round(sum(gaps) / max(1, len(gaps)), 2),
                max_gap_ms=round(max(gaps, default=0), 2),
                samples=samples, max_children=max_children, extra_cpu_ids=sorted(outside_affinity),
                limits_met=seconds <= 60 and peak <= 512 * 2**20 and bool(cpus) and not outside_affinity)


def demo(root: Path, runs: int, control: bool):
    if runs < 1:
        raise ValueError("Require at least one run")
    for name in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"):
        os.environ[name] = "1"
    parent = psutil.Process()
    allowed = parent.cpu_affinity() if hasattr(parent, "cpu_affinity") else []
    cpus = allowed[:2]
    if cpus:
        parent.cpu_affinity(cpus)
    mode = "control" if control else "demo"
    # Keep fresh measurements separate from the three published reference runs.
    path = root / "data/local/measurements" / mode
    (root / "data/local").mkdir(exist_ok=True, parents=True)
    trials = []
    try:
        for i in range(1, runs + 1):
            output = path / f"run{i}"
            row = measure(parent, output, cpus, mode)
            trials.append(row)
            print(f"{mode} {i}:", row, flush=True)
    finally:
        if cpus:
            parent.cpu_affinity(allowed)
    summary = dict(os=platform.platform(), processor=platform.processor(),
                   python=platform.python_version(), psutil=psutil.__version__, cpu_ids=cpus,
                   sample_target_ms=50, runs=trials, passed=all(r["limits_met"] for r in trials))
    (path / "resources.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Saved measurements in {path}")
    if not summary["passed"]:
        raise SystemExit("Resource target missed or CPU affinity unverified. See resources.json.")
