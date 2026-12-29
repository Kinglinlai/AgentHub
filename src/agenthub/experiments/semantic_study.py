"""Frozen encoder, numeric heads and five small neural controls, on development data."""

from pathlib import Path
from random import Random
from time import perf_counter, process_time
import importlib.metadata
import warnings

import numpy as np
import psutil
from scipy.special import expit
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
import torch

from ..core import Budget, Request
from ..policies import with_cutoffs
from ..pools import Pool
from ..scorer import features
from .develop import write_json, write_table
from .pool_replay import order
from .prepare import family
from .source import checksum
from .validation import Sample, encoder_files, read, settings


class Encoder:
    def __init__(self, folder, cfg, device):
        from transformers import AutoModel, AutoTokenizer
        self.tokens = cfg["tokens"]
        self.device = device
        self.tokenizer = AutoTokenizer.from_pretrained(folder, local_files_only=True)
        self.model = AutoModel.from_pretrained(folder, local_files_only=True,
                                               use_safetensors=True).to(device).eval()
        self.model.requires_grad_(False)

    @torch.inference_mode()
    def __call__(self, texts):
        inputs = self.tokenizer(texts, return_tensors="pt", max_length=self.tokens,
                                padding=True, truncation=True).to(self.device)
        states = self.model(**inputs).last_hidden_state
        mask = inputs.attention_mask.unsqueeze(-1)
        mean = (states * mask).sum(1) / mask.sum(1).clamp(min=1)
        # Blocking copy includes GPU work in wall-time measurements.
        return torch.nn.functional.normalize(mean, dim=1).cpu().numpy()


def embeddings(data, encoder, cfg):
    cache = data.local / "embeddings.npz"
    key = f"{cfg['revision']}/{cfg['tokens']}/{cfg['features']}"
    if cache.exists():
        with np.load(cache, allow_pickle=False) as saved:
            if str(saved["encoder"]) == key and saved["prompts"].tolist() == data.digests:
                return saved["values"], True
    texts = [r.prompt for r in data.requests]
    batch = cfg["batch"]
    values = np.vstack([encoder(texts[i:i+batch]) for i in range(0, len(texts), batch)])
    np.savez(cache, values=values, encoder=key, prompts=data.digests)
    return values, False


def fit_heads(x, y, c):
    heads = []
    with warnings.catch_warnings():
        warnings.simplefilter("error", ConvergenceWarning)
        for labels in y.T:
            model = LogisticRegression(C=c, max_iter=1500, tol=1e-7).fit(x, labels)
            heads.append(np.r_[model.coef_[0], model.intercept_])
    return np.array(heads)


def linear(weights, x):
    return expit(x @ weights[:, :-1].T + weights[:, -1])


def neural(x, y, seed, device, epochs):
    torch.manual_seed(seed)
    nn = torch.nn
    model = nn.Sequential(nn.Linear(10, 32), nn.ReLU(), nn.Linear(32, 16), nn.ReLU(),
                          nn.Linear(16, y.shape[1])).to(device)
    a = torch.as_tensor(x, dtype=torch.float32, device=device)
    b = torch.as_tensor(y, dtype=torch.float32, device=device)
    opt = torch.optim.AdamW(model.parameters(), lr=.01)
    for _ in range(epochs):
        opt.zero_grad()
        loss = nn.functional.binary_cross_entropy_with_logits(model(a), b)
        loss.backward()
        opt.step()
    model.cpu().eval()

    @torch.inference_mode()
    def score(z):
        return torch.sigmoid(model(torch.as_tensor(z, dtype=torch.float32))).numpy()
    return score


def timings(data, predict, cfg, reference):
    """Time a whole uncached decision with a warm model, never reuse cached embeddings here."""
    base = data.nfit
    valid = data.requests[base:]
    times = np.zeros((cfg["timing_passes"], len(valid)))
    rng = Random(930)
    choose = with_cutoffs(lambda offer: offer.gain, reference)
    for run in range(-1, len(times)):
        budget = Budget.start(len(valid), data.cfg["primary_percent"])
        indices = order(len(valid), 925 + run)
        for i in (indices[:15] if run < 0 else indices):
            text = valid[i].prompt
            start = perf_counter()
            probabilities = predict(Request(text, family(text)))
            offer = data.pool.offer(dict(zip(data.names, probabilities, strict=True)))
            tier = choose(offer, budget, rng)
            offer.model(tier)
            budget = budget.issue(tier)
            elapsed = (perf_counter() - start) * 1000
            if run >= 0:
                times[run, i] = elapsed
    return times


def evaluate(data, scores, times, model, seed, label, pool, rule):
    n = data.nfit
    offers = [pool.offer(dict(zip(data.names, row, strict=True))) for row in scores]
    if rule == "gain":
        choose = with_cutoffs(lambda i: offers[i].gain, (o.gain for o in offers[:n]))
    else:
        choose = with_cutoffs(lambda i: len(data.requests[i].prompt),
                              (len(r.prompt) for r in data.requests[:n]))
    size = len(offers) - n
    cfg = data.cfg
    for offset in range(cfg["orders"]):
        s = cfg["order_seed"] + offset
        rng = Random(s + 1_000_000)
        budget = Budget.start(size, cfg["primary_percent"])
        cap = budget.credits
        raw = charged = late = 0
        for i in order(size, s):
            tier = choose(i+n, budget, rng)
            budget = budget.issue(tier)
            j = data.names.index(offers[i+n].model(tier))
            raw += int(data.target[i+n, j])
            missed = data.times[i+n, j] + times[i] / 1000 > cfg["deadline_s"]
            charged += int(data.correct[i+n, j] and not missed)
            late += int(missed)
        if budget.credits < 0 or charged > raw:
            raise ValueError("Invalid replay ledger")
        yield dict(model=model, train_seed=seed, pool=label, rule=rule, order_seed=s,
                   n=size, successes=charged, uncharged_successes=raw,
                   timeouts=late, credits=cap-budget.credits, cap=cap)


def summarize(rows):
    return {key: float(np.mean([100 * row[field] / row["n"] for row in rows]))
            for key, field in [("success_pct", "successes"), ("raw_pct", "uncharged_successes")]} | {
                "mean_credits": float(np.mean([r["credits"] for r in rows]))}


def measure(data, cfg, x, predict, batch, model, seed, ledger):
    start, cpu = perf_counter(), process_time()
    scores = batch(x)
    n = data.nfit
    refs = [data.pool.offer(dict(zip(data.names, p))).gain for p in scores[:n]]
    times = timings(data, predict, cfg, refs)
    elapsed, cpu_s = perf_counter() - start, process_time() - cpu
    cost = np.median(times, axis=0)
    briers = ((scores[n:] - data.target[n:]) ** 2).mean(axis=0)
    info = dict(p50_ms=float(np.median(times)), p95_ms=float(np.percentile(times, 95)),
                seconds=elapsed, cpu_seconds=cpu_s, mean_brier=float(briers.mean()),
                brier_by_model=dict(zip(data.names, briers.tolist())))
    pair = read(data.local / "selection.json")
    cal = pair["calibrations"][pair["selected_pair"]]
    two = Pool(tuple(cal["standard"]), tuple(cal["premium"]))
    for label, pool in (("pool_4", data.pool), ("pair", two)):
        for rule in ("gain", "length"):
            runs = list(evaluate(data, scores, cost, model, seed, label, pool, rule))
            ledger.extend(runs)
            info[f"{label}_{rule}"] = summarize(runs)
    print(model, seed, info["pool_4_gain"], "p95 ms", round(info["p95_ms"], 3), flush=True)
    return info, times

def run(root):
    cfg = settings(root, "semantics")
    data = Sample(root)
    n = data.nfit
    device = "cuda" if torch.cuda.is_available() else "cpu"
    torch.set_num_threads(4)
    print("Device:", device, "Loading local encoder...", flush=True)
    if device == "cuda":
        total = torch.cuda.get_device_properties(0).total_memory
        torch.cuda.set_per_process_memory_fraction(min(1, cfg["cuda_limit_mib"] * 2**20 / total))
        torch.cuda.reset_peak_memory_stats()
    start = perf_counter()
    encoder = Encoder(encoder_files(data.local, cfg, False), cfg, device)
    vectors, hit = embeddings(data, encoder, cfg)
    encoding_seconds = perf_counter() - start
    print("Embeddings:", vectors.shape, "cache hit:", hit, flush=True)
    if not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-4):
        raise ValueError("Invalid embedding cache")
    numeric = read(data.local / "numeric.json")
    center, scale = np.array(numeric["center"]), np.array(numeric["scale"])
    w = np.array([numeric["weights"][m] + [numeric["intercepts"][m]] for m in data.names])

    def encode(r):
        return (np.asarray(features(r, True)) - center) / scale

    x = np.vstack([encode(r) for r in data.requests])
    semantic = np.column_stack((x, vectors))
    head = fit_heads(semantic[:n], data.target[:n], data.cfg["regularization_c"])
    np.savez(data.local / "heads.npz", semantic=head, numeric=w, center=center, scale=scale)
    info, profiles, ledger = {}, {}, []
    info["numeric"], profiles["numeric"] = measure(
        data, cfg, x, lambda r: linear(w, encode(r)), lambda z: linear(w, z), "numeric", -1, ledger)
    info["semantic"], profiles["semantic"] = measure(
        data, cfg, semantic, lambda r: linear(head, np.r_[encode(r), encoder([r.prompt])[0]]),
        lambda z: linear(head, z), "semantic", -1, ledger)
    for seed in cfg["mlp_seeds"]:
        batch = neural(x[:n], data.target[:n], seed, device, cfg["mlp_epochs"])
        key = f"mlp_{seed}"
        info[key], profiles[key] = measure(data, cfg, x, lambda r: batch(encode(r)),
                                           batch, "mlp", seed, ledger)
    baseline = read(data.out / "summary.json")["results"]["pool_4"]
    for rule in ("length", "gain"):
        if abs(info["numeric"][f"pool_4_{rule}"]["raw_pct"] - baseline[rule]["success_pct"]) > 1e-8:
            raise ValueError("Uncharged numeric comparison did not match week 2")
    primary = cfg["primary_pool"] + "_" + cfg["primary_rule"]
    delta = info["semantic"][primary]["success_pct"] - info["numeric"][primary]["success_pct"]
    passed = delta >= cfg["minimum_gain_pp"] and info["semantic"]["p95_ms"] <= cfg["maximum_p95_ms"]
    path = data.local / "timings.npz"
    np.savez(path, **profiles)
    files = [path, data.local / "heads.npz", data.local / "numeric.json", data.local / "embeddings.npz",
             root / "configs/v2/semantics.toml", root / "configs/v2/pools.toml",
             Path(__file__), Path(__file__).with_name("validation.py")]
    gpu = {}
    if device == "cuda":
        gpu = dict(name=torch.cuda.get_device_name(), peak_allocated_mib=torch.cuda.max_memory_allocated()/2**20,
                   peak_reserved_mib=torch.cuda.max_memory_reserved()/2**20,
                   device_used_end_mib=(total-torch.cuda.mem_get_info()[0])/2**20)
    write_table(data.out / "semantic_orders.csv", ledger)
    write_json(data.out / "semantics.json", dict(
        device=device, gpu=gpu, development_sha256=data.hash, encoder_cache_hit=hit,
        encoder_revision=cfg["revision"], encoding_seconds=encoding_seconds,
        affinity=psutil.Process().cpu_affinity() if hasattr(psutil.Process(), "cpu_affinity") else [],
        versions={k: importlib.metadata.version(k) for k in ("torch", "transformers", "numpy", "scikit-learn")},
        sha256={f.relative_to(root).as_posix(): checksum(f) for f in files},
        selected="semantic" if passed else "numeric", gain_pp=delta, primary=primary, results=info))
    print("Semantic gain (pp):", delta, "Passed:", passed)


if __name__ == "__main__":
    run(Path.cwd())
