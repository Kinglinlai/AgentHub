"""Complete the clean 80/s comparison, keeping the first pair from the five-rate sweep."""

import argparse
from datetime import datetime
import os
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args()
    root = args.checkout.resolve()
    sys.path.insert(0,str(root/"src"))
    os.chdir(root)
    from agenthub.load.driver import digest, settings, save, trial
    from agenthub.load.metrics import summarize
    from agenthub.load.report import read
    folder = root/"data/local/v2/load"
    cfg = settings()
    original = read(folder/"release/run.json")
    for file in ("load/driver.py","load/profile.py","load/metrics.py",
                 "service/broker.py","service/indexed.py","service/http.py"):
        path = root/"src/agenthub"/file
        if digest(path)!=original["sources"][path.name]:
            raise ValueError("Source changed since sweep")
    if cfg["repeat"]!=5 or cfg["min_pass"]!=4:
        raise ValueError("Unexpected acceptance criteria")
    for i in range(2,6):
        for mode in (("indexed","baseline") if i%2==0 else ("baseline","indexed")):
            dest = folder/"confirm"/f"{mode}-10-80-{i}"
            print("Starting",dest.name,datetime.now().isoformat(),flush=True)
            data = trial(dest,cfg,mode,80,10)
            result = summarize(dest,data)
            save(dest/"summary.json",result)
            print(dest.name,{k:result[k] for k in ("ok","correct_pct","p95_ms","lag_ms",
                                                 "backlog_delta","checks")},flush=True)
            if not result["checks"]["generator"] or not result["accounting"]:
                raise RuntimeError("Invalid comparison")


if __name__=="__main__":
    for key in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS"):
        os.environ[key]="1"
    main()
