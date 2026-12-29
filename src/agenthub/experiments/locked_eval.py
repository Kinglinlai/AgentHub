"""Week 5. Evaluate the frozen queue protocol and a separate unqueued task transfer."""

from random import Random
from time import perf_counter_ns

import duckdb
import numpy as np
from scipy.special import expit

from ..core import Budget, Request
from ..policies import with_cutoffs
from ..scorer import features
from .develop import write_json, write_table
from .pool_data import common_rows
from .pool_replay import order
from .prepare import digest, family, read_pairs
from .queue_pilot import POLICIES, arrivals, cases, forecasts, paired_interval, pilot_seeds, summarize
from .queueing import Scheduler, ServiceHistory, Traffic, simulate
from .source import checksum
from .transfer import load_transfer, transfer
from .validation import Sample, read, settings, verify_file


PROTOCOL = "5480162b74fd2f6d3785be7a91b4de0f53fbddbabfbf8332a35a198e7d362c69"


def verify(root):
    """Check the root protocol and its transitive inputs before any outcome query."""
    verify_file(root / "configs/v2/week5.toml", PROTOCOL)
    cfg = settings(root, "week5")
    for name, expected in cfg["sha256"].items():
        verify_file(root / name, expected)
    lock = settings(root, "frozen_queue")
    for name, expected in lock["sha256"].items():
        verify_file(root / name, expected)
    data = Sample(root)
    for split in ("train", "test"):
        verify_file(root / f"data/raw/{split}.parquet", data.cfg[f"{split}_sha256"])
    verify_file(root / "data/local/manifest.csv", data.cfg["manifest_sha256"])
    queue = settings(root, "queues")
    selection = read(data.local / "selection.json")
    transfer_cfg = cfg["transfer"]
    if (lock["seed_start"] != queue["reserved_start"] or lock["seed_count"] != queue["reserved_runs"]
            or lock["deadline_ms"] * 1000 != round(data.cfg["deadline_s"] * 1e6)
            or lock["model"] != "numeric" or lock["calibration_reference"] != "validation"
            or selection["selected_pool"] != lock["pool"] or transfer_cfg["candidate"] != lock["pool"]
            or transfer_cfg["baseline"] != selection["selected_pair"]):
        raise ValueError("Inconsistent frozen protocol")
    pilot_seeds(queue)  # checks the disjoint ranges without creating traffic
    return cfg, data, lock, queue, selection


def load_queue(db, root, data, count):
    path = root / "data/raw/test.parquet"
    pairs, audit = read_pairs(db, path, (data.cfg["standard"], data.cfg["premium"]), set())
    if set(pairs).intersection(data.digests):
        raise ValueError("Development overlap")
    records = db.execute("""SELECT task_name, task_id, query, model_name, performance, response_time
        FROM read_parquet(?) WHERE metric='em_mc' AND model_name IN (?,?,?,?)""",
                         [str(path), *data.names]).fetchall()
    matrix, coverage = common_rows(records, pairs, dict.fromkeys(pairs, "validation"), data.names)
    rows = matrix["validation"]  # common_rows returns the non-fit partition under this name
    if len(rows) != count or len(pairs) != count:
        raise ValueError("Frozen multiple-choice workload changed")
    return rows, dict(n=len(rows), original=audit["disposition"], overlap=0, coverage=coverage["by_model"])


def model_inputs(data, selection):
    model = read(data.local / "numeric.json")
    center, scale = np.array(model["center"]), np.array(model["scale"])
    w = np.array([model["weights"][m] + [model["intercepts"][m]] for m in data.names])
    with np.load(data.local / "deadline_grid.npz", allow_pickle=False) as saved:
        grid, weights = saved["grid"].tolist(), saved["weights"]
    if not np.array_equal(w, weights[-1]):
        raise ValueError("Grid is not anchored to the frozen heads")
    refs = selection["calibrations"]["pool_4"]["gain"]
    return center, scale, w, grid, weights, refs


def profile(rows, path, cfg, data, model):
    """Use the same uncached numeric path as the pilot, keeping raw timings local."""
    keys = [digest(row.request.prompt) for row in rows]
    if path.exists():
        saved = read(path)
        if saved["protocol"] != PROTOCOL or saved["ids"] != keys:
            raise ValueError("Incompatible timing cache")
        passes = np.asarray(saved["passes_ns"])
    else:
        center, scale, w, _, _, refs = model
        choose = with_cutoffs(lambda offer: offer.gain, refs)
        rng = Random(930)
        passes = np.zeros((cfg["timing_passes"], len(rows)), dtype=np.int64)
        for run in range(-1, len(passes)):
            indices = order(len(rows), cfg["timing_seed"] + run)
            budget = Budget.start(len(rows), data.cfg["primary_percent"])
            for i in (indices[:cfg["timing_warmup"]] if run < 0 else indices):
                text = rows[i].request.prompt
                start = perf_counter_ns()
                x = (np.asarray(features(Request(text, family(text)), True)) - center) / scale
                scores = expit(w[:, :-1] @ x + w[:, -1])
                offer = data.pool.offer(dict(zip(data.names, scores, strict=True)))
                tier = choose(offer, budget, rng)
                offer.model(tier)
                budget = budget.issue(tier)
                elapsed = perf_counter_ns() - start
                if run >= 0:
                    passes[run, i] = elapsed
        write_json(path, dict(protocol=PROTOCOL, ids=keys, passes_ns=passes.tolist()))
    if (passes.shape != (cfg["timing_passes"], len(rows)) or not np.isfinite(passes).all()
            or passes.min() <= 0):
        raise ValueError("Missing or invalid routing times")
    return np.median(passes, axis=0) / 1000, dict(sha256=checksum(path),
        p50_ms=float(np.median(passes)/1e6), p95_ms=float(np.percentile(passes, 95)/1e6))


def score(rows, model):
    center, scale, _, _, weights, _ = model
    x = (np.array([features(row.request, True) for row in rows]) - center) / scale
    return forecasts(x, weights)


def queue_tasks(rows, overhead, model, data, cfg):
    _, _, _, grid, weights, refs = model
    if grid != [t * 1000 for t in cfg["grid_ms"]] or len(grid) != len(weights):
        raise ValueError("Deadline grid mismatch")
    predictions = score(rows, model)
    histories = {m: ServiceHistory(np.rint(data.times[:data.nfit, j] * 1e6).astype(int).tolist())
                 for j, m in enumerate(data.names)}
    tasks = []
    for row, us, pred in zip(rows, overhead, predictions, strict=True):
        scores = {m: pred[j].tolist() for j, m in enumerate(data.names)}
        outcomes = {m: (bool(y.correct), round(y.seconds * 1e6)) for m, y in row.outcomes.items()}
        tasks.append(Traffic(0, round(us + cfg["dispatch_ms"]*1000), scores, outcomes))
    return tasks, dict(pool=data.pool, grid=grid, histories=histories, cutoffs=refs)


def reconcile(row, pool, pct):
    """Recompute counts and charges independently from the per-model call totals."""
    initial = Budget.start(row["n"], pct)
    issued = sum(row["calls_" + m] for m in pool.standard + pool.premium)
    premium = sum(row["calls_" + m] for m in pool.premium)
    if (row["n"] != sum(row[k] for k in ("success", "wrong", "timeout", "expired"))
            or issued + row["expired"] != row["n"] or premium != row["premium"]
            or premium > initial.slots or row["credits"] != issued + 2*premium
            or row["credits"] > initial.credits or row["cap"] != initial.credits):
        raise ValueError("Run failed accounting checks")


def decide(effect, cfg, lock, violations):
    checks = dict(practical=effect["mean_pp"] >= cfg["minimum_gain_pp"],
                  positive_interval=effect["low_pp"] > 0, accounting=violations == 0)
    return dict(criteria=checks, selected=lock["candidate"] if all(checks.values()) else lock["comparator"])


def queue_study(data, cfg, lock, tasks, params, out):
    seeds = range(lock["seed_start"], lock["seed_start"] + lock["seed_count"])
    pct = data.cfg["primary_percent"]
    summaries, ledger = {}, []
    for label, case in cases(cfg).items():
        rows = []
        for seed in seeds:
            stream = arrivals(tasks, seed, case, data.pool.premium)
            for policy in POLICIES:
                cancel = case["cancel"]
                router = Scheduler(**params, seed=seed, policy=policy, slots=case["slots"],
                                   cancel=None if cancel is None else cancel * 1000)
                row = simulate(stream, router, pct)
                reconcile(row, data.pool, pct)
                rows.append(dict(scenario=label, seed=seed, policy=policy, **row))
        ledger.extend(rows)
        effect = paired_interval(rows, lock["comparator"], cfg)
        summaries[label] = dict(metrics=summarize(rows), paired_vs_control=effect,
                                paired_vs_fixed=paired_interval(rows, lock["secondary_control"], cfg))
        print(label, "paired gain (pp)", round(effect["mean_pp"], 3), flush=True)
    primary = summaries[lock["primary"]]["paired_vs_control"]
    violations = sum(r["credits"] > r["cap"] for r in ledger)
    result = dict(control=lock["comparator"], scenarios=summaries, streams=len(ledger),
                  budget_violations=violations, **decide(primary, cfg, lock, violations))
    write_table(out / "queue_runs.csv", ledger)
    write_json(out / "queue.json", result)
    print("Queue decision:", result["selected"], primary, flush=True)
    return result

def evaluate(root):
    cfg, data, lock, queue, selection = verify(root)
    model = model_inputs(data, selection)
    local, out = data.local / "week5", data.out / "week5"
    for p in (local, out):
        p.mkdir(parents=True, exist_ok=True)
    print("Verified frozen queue and transfer inputs.", flush=True)
    with duckdb.connect(config={"threads": 1, "memory_limit": "192MB"}) as db:
        rows, coverage = load_queue(db, root, data, cfg["queue_count"])
        heldout, transfer_audit = load_transfer(db, root, cfg["transfer"], settings(root, "pools"),
                                                read(data.local / "gsm8k.json"))
    if set(r.request for r in rows).intersection(r.request for r in heldout):
        raise ValueError("Overlapping evaluations")
    print("Eligible prompts:", len(rows), "multiple choice,", len(heldout), "GSM8K", flush=True)
    write_json(out / "coverage.json", dict(multiple_choice=coverage, gsm8k=transfer_audit))
    queue_times, timing = profile(rows, local / "queue.json", cfg, data, model)
    tasks, params = queue_tasks(rows, queue_times, model, data, queue)
    result = queue_study(data, queue, lock, tasks, params, out)
    resources = {"multiple_choice": timing}
    if len(heldout) >= cfg["transfer"]["minimum"]:
        times, resources["gsm8k"] = profile(heldout, local / "transfer.json", cfg, data, model)
        probabilities = {row.request: dict(zip(data.names, preds[:, -1], strict=True))
                         for row, preds in zip(heldout, score(heldout, model), strict=True)}
        test = transfer(heldout, times, probabilities, selection, cfg["transfer"],
                        data.cfg["primary_percent"], out)
    else:
        test = dict(eligible=False, n=len(heldout), reason="Below predeclared complete prompt count")
    write_json(out / "transfer.json", test)
    print("Transfer result:", test.get("primary", test), flush=True)
    outputs = ["coverage.json", "queue.json", "queue_runs.csv", "transfer.json"]
    if test["eligible"]:
        outputs.extend(["transfer_runs.csv", "transfer_bootstrap.csv"])
    write_json(out / "receipt.json", dict(
        protocol_sha256=PROTOCOL, timing=resources, selected=result["selected"],
        outputs={name: checksum(out / name) for name in outputs},
        source={name: checksum(root / "src/agenthub/experiments" / name)
                for name in ("locked_eval.py", "transfer.py")}))
