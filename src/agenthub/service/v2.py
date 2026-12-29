"""Loopback entry point for session-aware arithmetic and virtual named replay."""

from .http import Handler, Server
from .managed import ManagedBroker, IndexedManagedBroker


def serve(path, port, credits, attempt_ms, *, indexed=False, sessions=True, ready=None, stop=None, replay=None):
    if replay is not None:
        from .virtual import VirtualBroker
        broker = VirtualBroker(path, replay)
    elif sessions:
        cls = IndexedManagedBroker if indexed else ManagedBroker
        broker = cls(path, credits, attempt_ms)
    else:
        from .indexed import IndexedBroker
        from .broker import Broker
        broker = (IndexedBroker if indexed else Broker)(path, credits, attempt_ms)
    try:
        with Server(("127.0.0.1", port), Handler) as server:
            server.broker = broker
            server.timeout = .025
            if ready is None:
                print(f"AgentHub v2 listening on http://127.0.0.1:{server.server_port}", flush=True)
            else:
                ready.send(server.server_port)
            while stop is None or not stop.is_set():
                server.handle_request()
                broker.tick()
    except KeyboardInterrupt:
        pass
    finally:
        broker.close()
