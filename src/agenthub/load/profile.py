"""Read-only timing instrumentation around the single transaction owner."""

from collections import defaultdict
from time import perf_counter as clock
from statistics import mean
from pathlib import Path
import json

from ..service import http
from ..service.broker import Broker


def percent(values, p=95):
    return sorted(values)[max(0, (len(values)*p + 99)//100 - 1)] if values else None


def stats(values):
    return dict(n=len(values), mean=mean(values), p95=percent(values), total=sum(values))


class DBTimer:
    def __init__(self, db, samples):
        self.db, self.samples = db, samples

    def __enter__(self):
        return self.db.__enter__()

    def __exit__(self, *args):
        t = clock()
        try:
            return self.db.__exit__(*args)
        finally:
            self.samples["commit_or_rollback"].append(1000*(clock()-t))

    def execute(self, query, *args):
        if query != "BEGIN IMMEDIATE":
            return self.db.execute(query, *args)
        t = clock()
        cursor = self.db.execute(query, *args)
        self.samples["begin_wait"].append(1000*(clock()-t))
        return cursor

    def __getattr__(self, key):
        return getattr(self.db, key)


def timed(base):
    class Profiled(base):
        def __init__(self, *args, **kwargs):
            self.samples = defaultdict(list)
            super().__init__(*args, **kwargs)
            self.db = DBTimer(self.db, self.samples)

        def handle(self, method, path, body):
            t = clock()
            try:
                return super().handle(method, path, body)
            finally:
                label = "tick" if method == "TICK" else "http_owner"
                self.samples[label].append(1000*(clock()-t))

        def dispatch(self, now):
            t = clock()
            super().dispatch(now)
            self.samples["dispatch"].append(1000*(clock()-t))

        def expire(self, now):
            t = clock()
            super().expire(now)
            self.samples["expire"].append(1000*(clock()-t))

    return Profiled


def owner(path, credits, expiry, ready, stop, mode):
    base = Broker
    if mode == "indexed":
        from ..service.indexed import IndexedBroker
        base = IndexedBroker
    cls = timed(base)
    instances = []

    def new(*args, **kwargs):
        obj = cls(*args, **kwargs)
        instances.append(obj)
        return obj

    # The dedicated child runs the original HTTP loop and handler unchanged.
    http.Broker = new
    http.serve(path, 0, credits, expiry, ready=ready, stop=stop)
    profile = {k: stats(v) for k, v in instances[0].samples.items()}
    Path(path).with_suffix(".json").write_text(json.dumps(profile), encoding="utf-8")
