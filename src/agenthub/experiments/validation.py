"""Development-only handoff between the locked project and a PyTorch interpreter."""

import csv
import json
import os
from pathlib import Path
from shutil import copyfileobj
import subprocess
import tomllib
from urllib.request import urlopen

import numpy as np

from ..core import Request
from ..pools import Pool
from .develop import write_json
from .prepare import digest, family
from .source import checksum


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def settings(root, name):
    return tomllib.loads((root / f"configs/v2/{name}.toml").read_text(encoding="utf-8"))


def verify_file(path, expected):
    if checksum(path) != expected:
        raise ValueError(f"Input checksum mismatch: {path}")


def development(root):
    """Use only the locked training parquet and known split. No test file access."""
    import duckdb
    from .pool_data import common_rows
    from .prepare import read_pairs

    hashes = read(root / "reports/v2/audit.json")["sha256"]
    for key in ("data/raw/train.parquet", "data/local/manifest.csv", "data/local/v2/numeric.json",
                "configs/frozen.toml", "configs/v2/pools.toml", "src/agenthub/scorer.py"):
        verify_file(root / key, hashes[key])
    with (root / "data/local/manifest.csv").open(encoding="utf-8") as f:
        split = {r["prompt_digest"]: r["split"] for r in csv.DictReader(f)}
    models = settings(root, "pools")["models"][:4]
    names = [m["id"] for m in models]
    path = root / "data/raw/train.parquet"
    with duckdb.connect(config={"threads": 1, "memory_limit": "192MB"}) as db:
        pairs, _ = read_pairs(db, path, tuple(names[:2]), set())
        records = db.execute("""SELECT task_name, task_id, query, model_name, performance,
            response_time FROM read_parquet(?) WHERE metric='em_mc' AND model_name IN (?,?,?,?)""",
                             [str(path), *names]).fetchall()
        data, audit = common_rows(records, {k: pairs[k] for k in split}, split, names)
    if audit["common"] != {"fit": 2088, "validation": 523}:
        raise ValueError("Unexpected development sample")
    pool = Pool.from_registry(models)
    return dict(names=list(pool.standard + pool.premium),
                fit=len(data["fit"]), rows=[
                    [r.request.prompt, [[r.outcomes[m].correct, r.outcomes[m].seconds]
                                        for m in pool.standard + pool.premium]]
                    for r in data["fit"] + data["validation"]])


class Sample:
    """Model order is standard tier first, followed by premium tier."""
    def __init__(self, root):
        self.local = root / "data/local/v2"
        self.out = root / "reports/v2"
        self.cfg = tomllib.loads((root / "configs/frozen.toml").read_text(encoding="utf-8"))
        self.pool = Pool.from_registry(settings(root, "pools")["models"][:4])
        path = self.local / "development.json"
        data = read(path)
        self.hash = checksum(path)
        self.names = self.pool.standard + self.pool.premium
        self.nfit = data["fit"]
        self.requests = [Request(t, family(t)) for t, _ in data["rows"]]
        self.digests = [digest(r.prompt) for r in self.requests]
        if (tuple(data["names"]) != self.names or len(set(self.digests)) != 2611
                or self.nfit != 2088 or len(self.requests) != 2611):
            raise ValueError("Unexpected development handoff")
        y = np.asarray([v for _, v in data["rows"]])
        self.correct = y[:, :, 0].astype(bool)
        self.times = y[:, :, 1]
        self.target = self.correct & (self.times <= self.cfg["deadline_s"])


def encoder_files(local, cfg, fetch):
    folder = local / "minilm" / cfg["revision"]
    folder.mkdir(parents=True, exist_ok=True)
    for name, expected in cfg["sha256"].items():
        path = folder / name
        if not path.exists():
            if not fetch:
                raise FileNotFoundError(f"Run semantics --fetch to retrieve {name}")
            url = f"https://huggingface.co/{cfg['encoder']}/resolve/{cfg['revision']}/{name}"
            tmp = path.with_suffix(".partial")
            with urlopen(url, timeout=90) as src, tmp.open("wb") as out:
                copyfileobj(src, out)
            verify_file(tmp, expected)
            tmp.replace(path)
        verify_file(path, expected)
    return folder


def semantics(root, python, fetch):
    local = root / "data/local/v2"
    encoder_files(local, settings(root, "semantics"), fetch)
    write_json(local / "development.json", development(root))
    env = dict(os.environ, PYTHONPATH=str(root / "src"), HF_HUB_OFFLINE="1",
               TOKENIZERS_PARALLELISM="false", USE_TF="0", USE_FLAX="0")
    subprocess.run([python, "-u", "-m", "agenthub.experiments.semantic_study"],
                   cwd=root, env=env, check=True)
