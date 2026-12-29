"""Loopback JSON transport. A short HTTP request is the writer's unit of work."""

import json
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer

from .broker import Broker, Problem, check, encode


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.process("POST")

    def do_GET(self):
        self.process("GET")

    def process(self, method):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            check(0 <= length <= 131072, "invalid request size", 413)
            body = json.loads(self.rfile.read(length)) if length else {}
            check(isinstance(body, dict), "expected JSON object")
            data = self.server.broker.handle(method, self.path, body)
            status = 200
        except Problem as error:
            status, data = error.status, {"error": str(error)}
        except (ValueError, RecursionError):
            status, data = 400, {"error": "invalid JSON request"}
        packet = encode(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(packet)))
        self.end_headers()
        try:
            self.wfile.write(packet)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # A lost response does not roll back a committed request.


class Server(HTTPServer):
    request_queue_size = 64

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(1)
        return sock, addr


def serve(path, port, credits, attempt_ms, *, ready=None, stop=None, benchmark=None):
    broker = Broker(path, credits, attempt_ms, benchmark=benchmark)
    try:
        with Server(("127.0.0.1", port), Handler) as server:
            server.broker = broker
            server.timeout = 0.025
            if ready is not None:
                ready.send(server.server_port)
            else:
                print(f"AgentHub listening on http://127.0.0.1:{server.server_port}", flush=True)
            while stop is None or not stop.is_set():
                server.handle_request()
                broker.tick()
    except KeyboardInterrupt:
        pass
    finally:
        broker.close()


def call(port, path, body=None, *, expect=200):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET" if body is None else "POST", path,
                     None if body is None else encode(body).encode(),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        data = json.loads(response.read())
        if response.status != expect:
            raise Problem(response.status, f"{path} returned {response.status}: {data}")
        return data
    finally:
        conn.close()
