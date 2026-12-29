"""Weeks 1–2 of v2. One offline audit, then selection on validation only."""

from dataclasses import asdict
import tomllib

from ..pools import NumericRouter, Pool
from .develop import write_json, write_table
from .pool_data import audit
from .pool_regression import regression
from .pool_replay import train
from .source import checksum
from .study import verify


def study_pools(root, settings, config, audit_only=False):
    protocol = tomllib.loads((root / "configs/study.toml").read_text(encoding="utf-8"))
    frozen = root / "configs/frozen.toml"
    cfg = verify(root, frozen, protocol)
    models = config["models"]
    Pool.from_registry(models)
    names = tuple(m["id"] for m in models)
    original = Pool((cfg["standard"],), (cfg["premium"],))
    if (config["version"] != 2 or config["pool_sizes"] != [4, 8, len(names)]
            or len(names) != 18 or Pool.from_registry(models[:2]) != original
            or config["tie_break"] != "registry_order"
            or config["pair_tie_break"] != "lower_spend_then_registry_order"):
        raise ValueError("Unsupported registry or regression pair")
    local, output = root / "data/local/v2", root / "reports/v2"
    for path in (local, output):
        path.mkdir(exist_ok=True, parents=True)
    data, report, reserved = audit(root, cfg, names, config["transfer_training_percentile"])
    fit, validation = data["fit"], data["validation"]
    if report["matrix"]["common"] != {"fit": 2088, "validation": 523}:
        write_json(output / "audit.json", report)
        raise ValueError("The common sample changed. Review coverage before comparing with v1.")
    trained, positives = train(fit, names, cfg["deadline_s"], cfg["regularization_c"])
    model_path, reserve_path = local / "numeric.json", local / "gsm8k.json"
    write_json(model_path, asdict(trained))
    write_json(reserve_path, reserved)
    router = NumericRouter.load(model_path)
    fit_scores = {row.request: router.predict(row.request) for row in fit}
    estimates = {row.request: router.predict(row.request) for row in validation}
    checks, traces = regression(root, cfg, original, router, validation, fit_scores, estimates)
    write_table(output / "regression.csv", checks)
    report.update(fit_on_time_positives=positives, regression=dict(
        matched_orders=len(checks), replayed_decisions=sum(r["n"] for r in checks),
        http_matched=traces))
    files = [frozen, settings, root / "configs/study.toml", model_path, reserve_path,
             root / "data/local/manifest.csv", root / "data/local/router.json",
             root / "data/local/cutoffs.json", root / "src/agenthub/scorer.py",
             root / "src/agenthub/pools.py", root / "src/agenthub/policies.py"]
    folder = root / "src/agenthub/experiments"
    files += [folder / name for name in ("prepare.py", "replay.py", "pool_data.py",
                                         "pool_replay.py", "pool_regression.py", "pool_study.py",
                                         "pool_selection.py")]
    report["sha256"] = {p.relative_to(root).as_posix(): checksum(p) for p in files}
    report["sha256"].update({"data/raw/train.parquet": cfg["train_sha256"],
                             "data/raw/test.parquet": cfg["test_sha256"]})
    write_json(output / "audit.json", report)
    print("Common prompts:", report["matrix"]["common"], flush=True)
    print("V1 parity:", report["regression"], flush=True)
    if not audit_only:
        from .pool_selection import compare
        compare(output, local, cfg, config, validation, fit_scores, estimates, report["sha256"])
