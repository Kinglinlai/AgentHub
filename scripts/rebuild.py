"""Rebuild in an isolated checkout using only pinned inputs and reference service traces."""

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time

import psutil


def stage(root, target):
    target.mkdir(parents=True, exist_ok=False)
    for name in ("src", "configs", "tests", "data/raw", "data/local/v2/minilm",
                 "reports/broker", "reports/reproduction/run1"):
        shutil.copytree(root/name, target/name,
                        ignore=shutil.ignore_patterns("__pycache__", "*.egg-info", "*.pyc"))
    for name in ("pyproject.toml", "requirements.lock"):
        shutil.copyfile(root/name, target/name)


def execute(target, env, args):
    start = time.perf_counter()
    log = target / "rebuild.log"
    print("Starting", *args, flush=True)
    peak, threads = 0, 0
    with log.open("ab") as out:
        child = subprocess.Popen([sys.executable, "-u", "-m", "agenthub", *args], cwd=target,
                                 env=env, stdout=out, stderr=subprocess.STDOUT)
        parent = psutil.Process(child.pid)
        try:
            while child.poll() is None:
                rss, count = 0, 0
                try:
                    for p in [parent, *parent.children(recursive=True)]:
                        rss += p.memory_info().rss
                        count += p.num_threads()
                        if set(p.cpu_affinity()) - {0, 2, 4, 6}:
                            raise RuntimeError("Outside the declared CPU set")
                except psutil.NoSuchProcess:
                    pass
                peak, threads = max(peak, rss), max(threads, count)
                time.sleep(.2)
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=10)
    if child.returncode:
        raise RuntimeError(log.read_text(encoding="utf-8",errors="replace")[-1600:])
    record = dict(seconds=round(time.perf_counter()-start, 2),
                  peak_mib=round(peak/2**20, 2), peak_threads=threads)
    print(args[0], record, flush=True)
    return record


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path, help="new scratch checkout")
    parser.add_argument("--torch-python", required=True, type=Path)
    parser.add_argument("--resume", action="store_true", help="continue a previously staged scratch checkout")
    parser.add_argument("--measure", action="store_true", help="also repeat the fault and five-rate live sweep")
    options = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    target = options.directory.resolve()
    if target == root or root in target.parents and root/"build" not in target.parents:
        parser.error("use a separate directory, e.g. build/reproduction")
    if not options.resume:
        stage(root, target)
    receipt = target/"resources.json"
    info = (json.loads(receipt.read_text()) if receipt.exists() else
            dict(python=platform.python_version(), system=platform.system(), cpu_ids=[0,2,4,6],
                 sample_ms=200, stages={}))
    env = dict(os.environ, PYTHONPATH=str(target/"src"), PYTHONNOUSERSITE="1",
               PYTHONUTF8="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    psutil.Process().cpu_affinity(info["cpu_ids"])
    for args in (["prepare","--offline"], ["pilot"], ["develop"], ["study","--config","configs/frozen.toml"],
                 ["report","--refresh-examples"], ["pools"],
                 ["semantics","--torch-python",str(options.torch_python.resolve())],
                 ["queues"], ["evaluate-v2"], ["replay-v2"], ["demo","--offline","--runs","3"]):
        if args[0] not in info["stages"]:
            info["stages"][args[0]] = execute(target, env, args)
            receipt.write_text(json.dumps(info, indent=2)+"\n", encoding="utf-8", newline="\n")
    if options.measure:
        for name, args in (
            ("faults", ["agenthub", "faults-v2", "--indexed", "--runs", "3"]),
            ("sweep", ["agenthub.load.run", "paired", "--rates", "5", "10", "20", "40", "80",
                       "--name", "release"]),
        ):
            if name in info["stages"]:
                continue
            start = time.perf_counter()
            subprocess.run([sys.executable, "-u", "-m", *args], env=env, cwd=target, check=True)
            info["stages"][name] = dict(seconds=round(time.perf_counter()-start, 2))
            receipt.write_text(json.dumps(info, indent=2)+"\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
