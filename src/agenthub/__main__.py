"""Run from the AgentHub checkout root."""

import argparse
import os
from pathlib import Path
import tomllib


def main():
    parser = argparse.ArgumentParser(prog="python -m agenthub")
    commands = parser.add_subparsers(required=True, dest="command")
    prep = commands.add_parser("prepare", help="verify sources and create development tables")
    prep.add_argument("--offline", action="store_true", help="require the pinned files in data/raw")
    commands.add_parser("pilot", help="run the validation replay offline")
    commands.add_parser("develop", help="train, export and evaluate on development data only")
    pools = commands.add_parser("pools", help="audit and compare v2 model pools offline")
    pools.add_argument("--audit-only", action="store_true",
                       help="check data and original pair parity without selecting a pool")
    sem = commands.add_parser("semantics", help="compare numeric, neural and MiniLM routing on validation")
    sem.add_argument("--torch-python", default="python", help="Python with the optional PyTorch dependencies")
    sem.add_argument("--fetch", action="store_true", help="download missing pinned MiniLM files")
    commands.add_parser("queues", help="run the v2 queue simulation on validation and freeze the protocol")
    commands.add_parser("evaluate-v2", help="run the frozen week 5 queue and GSM8K transfer evaluations")
    commands.add_parser("baselines", help="compare prompt-free schedulers on original and fresh traffic")
    commands.add_parser("replay-v2", help="check named HTTP replay against week 5 virtual traces")
    commands.add_parser("fixture", help="run ten synthetic requests and reconcile the SQLite event trace")
    commands.add_parser("showcase", help="build the standalone v2 case study from published measurements")
    faults = commands.add_parser("faults-v2", help="exercise v2 restart and cancellation under load")
    faults.add_argument("--runs", type=int, default=3)
    faults.add_argument("--indexed", action="store_true")
    report = commands.add_parser("report", help="rebuild the offline case study and figures from recorded runs")
    report.add_argument("--refresh-examples", action="store_true",
                        help="recompute the anonymized examples using the local development cache")
    heldout = commands.add_parser("study", help="evaluate the locked router on official outcomes")
    heldout.add_argument("--config", type=Path, default=Path("configs/frozen.toml"))
    broker = commands.add_parser("serve", help="serve local arithmetic tasks on loopback")
    broker.add_argument("--db", type=Path, default=Path("data/local/broker.sqlite"))
    broker.add_argument("--port", type=int, default=8765)
    broker.add_argument("--credits", type=int, default=1000)
    broker.add_argument("--attempt-ms", type=int, default=1500)
    broker.add_argument("--sessions", action="store_true", help="enable durable worker session and cancellation routes")
    broker.add_argument("--indexed", action="store_true", help="maintain an index of active attempts")
    peer = commands.add_parser("worker", help="poll a local arithmetic broker")
    peer.add_argument("worker_id")
    peer.add_argument("--port", type=int, default=8765)
    timed = commands.add_parser("demo", help="offline service and recovery checks")
    timed.add_argument("--offline", action="store_true", help="explicitly request the default offline mode")
    timed.add_argument("--control", action="store_true", help="only run 100 clean live tasks")
    timed.add_argument("--runs", type=int, default=1)
    args = parser.parse_args()
    root = Path.cwd()
    if args.command == "fixture":
        from .fixture import show
        return show()
    if args.command == "showcase":
        from .showcase import build
        return build(root)
    if args.command == "report":
        from .report import build
        return build(root, args.refresh_examples)
    if args.command == "serve":
        from .service.http import serve
        args.db.parent.mkdir(parents=True, exist_ok=True)
        if args.sessions or args.indexed:
            from .service.v2 import serve as serve_v2
            return serve_v2(args.db, args.port, args.credits, args.attempt_ms,
                            indexed=args.indexed, sessions=args.sessions)
        return serve(args.db, args.port, args.credits, args.attempt_ms)
    if args.command == "worker":
        from .service.worker import work
        return work(args.port, args.worker_id)
    if args.command == "demo":
        from .demo.monitor import demo
        return demo(root, args.runs, args.control)
    v2 = ("pools", "semantics", "queues", "evaluate-v2", "baselines", "replay-v2", "faults-v2")
    if args.command in ("study", "develop", *v2):
        for variable in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"):
            os.environ[variable] = "1"
    if args.command in v2:
        import psutil
        settings = root / "configs/v2/pools.toml"
        config = tomllib.loads(settings.read_text(encoding="utf-8"))
        process = psutil.Process()
        allowed = process.cpu_affinity() if hasattr(process, "cpu_affinity") else []
        if allowed:
            ids = config["cpu_ids"]
            process.cpu_affinity(ids if set(ids) <= set(allowed) else allowed[:4])
        try:
            if args.command == "baselines":
                from .experiments.benchmark import run
                return run(root)
            if args.command == "replay-v2":
                from .load.parity import run
                return run(root)
            if args.command == "faults-v2":
                if args.runs < 1:
                    parser.error("at least one recovery trial required")
                from .load.recovery import run
                return run(root, args.runs, args.indexed)
            if args.command == "evaluate-v2":
                from .experiments.locked_eval import evaluate
                from .experiments.pilot_checks import interval_chart
                from .experiments.validation import read
                evaluate(root)
                report_dir = root / "reports/v2/week5"
                return interval_chart(read(report_dir / "queue.json"), report_dir / "effects.svg", final=True)
            if args.command == "semantics":
                from .experiments.validation import semantics
                return semantics(root, args.torch_python, args.fetch)
            if args.command == "queues":
                from .experiments.queue_pilot import pilot
                from .experiments.pilot_checks import check
                pilot(root)
                return check(root)
            from .experiments.pool_study import study_pools
            return study_pools(root, settings, config, args.audit_only)
        finally:
            if allowed:
                process.cpu_affinity(allowed)
    if args.command == "study":
        from .experiments.study import study
        study(root, args.config)
        return
    cfg = tomllib.loads((root / "configs/pilot.toml").read_text(encoding="utf-8"))
    if args.command == "prepare":
        from .experiments.prepare import prepare
        audit = prepare(root, cfg, args.offline)
        print("Development split:", dict(audit["sizes"]))
        print("Disposition:", dict(audit["disposition"]))
    elif args.command == "pilot":
        from .experiments.pilot import pilot
        pilot(root, cfg)
    else:
        from .experiments.develop import develop
        settings = tomllib.loads((root / "configs/development.toml").read_text(encoding="utf-8"))
        develop(root, cfg, settings)


if __name__ == "__main__":
    main()
