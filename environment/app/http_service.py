"""Real TCP HTTP service for the EV fleet routing API.

The server is a ThreadingHTTPServer from the standard library. It does
not implement routing, energy or reservation logic itself. The entry
module injects a request callback, and that callback resolves the
current dispatch handler at call time, so the HTTP surface always runs
the same public contract as the in-process handler.
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from app import dispatch_api

MAX_BODY_BYTES = 1024 * 1024


def route_table():
    """Describe the HTTP routes the service exposes."""
    return [
        {"method": "GET", "path": "/health"},
        {"method": "GET", "path": "/metrics"},
        {"method": "GET", "path": "/api/v1/manifests"},
        {"method": "GET", "path": "/api/v2/platform"},
        {"method": "POST", "path": "/api/v1/dispatch"},
        {"method": "POST", "path": "/api/v1/energy/estimate"},
        {"method": "POST", "path": "/api/v2/routes/ev"},
        {"method": "POST", "path": "/api/v2/chargers/reserve"},
        {"method": "POST", "path": "/api/v2/dispatch"},
    ]


class FleetHTTPServer(ThreadingHTTPServer):
    """Threading HTTP server carrying an injected request callback."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, request_callback):
        self.request_callback = request_callback
        super().__init__(address, FleetRequestHandler)


class FleetRequestHandler(BaseHTTPRequestHandler):
    """JSON request handler delegating to the injected callback."""

    server_version = "EVFleetRouting/3.0.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        return

    def _send_json(self, status, payload):
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError("request body size is outside the allowed range")
        raw = self.rfile.read(length) if length else b"{}"
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("request body must be a JSON object")
        return value

    def _dispatch(self, method, payload):
        parsed = urlparse(self.path)
        if method == "GET" and parsed.query:
            query = parse_qs(parsed.query)
            payload = {key: values[0] for key, values in query.items()}
        try:
            status, body = self.server.request_callback(
                method, parsed.path, payload)
        except Exception as exc:
            self._send_json(500, {"error": type(exc).__name__})
            return
        self._send_json(int(status), body)

    def do_GET(self):
        self._dispatch("GET", {})

    def do_POST(self):
        try:
            payload = self._read_json_body()
        except (ValueError, TypeError) as exc:
            self._send_json(400, {"error": "invalid_json", "detail": str(exc)})
            return
        self._dispatch("POST", payload)


def entry_snapshot():
    """Assemble the platform snapshot through the dispatch entry.

    Building the snapshot calls into every production submodule, so
    server startup fails fast if any part of the wiring is missing
    instead of answering requests with a partial platform.
    """
    graph = dispatch_api.build_graph()
    store = dispatch_api.default_store(graph)
    return dispatch_api.platform_snapshot(graph, store)


def make_server(host, port, request_callback):
    """Create a FleetHTTPServer bound to a real TCP address."""
    entry_snapshot()
    return FleetHTTPServer((host, int(port)), request_callback)


def serve(host, port, request_callback):
    """Serve until interrupted, closing the listening socket at the end."""
    server = make_server(host, port, request_callback)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
    return 0


ROUTE_DETAILS = (
    ("GET", "/health", "live PostgreSQL and Redis health probe"),
    ("GET", "/metrics", "counter and latency snapshot for operators"),
    ("GET", "/api/v1/manifests", "manifest history search by version"),
    ("GET", "/api/v2/platform", "joined platform snapshot for every module"),
    ("POST", "/api/v1/dispatch", "frozen ICE manifest issuance"),
    ("POST", "/api/v1/energy/estimate", "single leg energy estimation"),
    ("POST", "/api/v2/routes/ev", "range constrained EV route planning"),
    ("POST", "/api/v2/chargers/reserve", "atomic charger bay reservation"),
    ("POST", "/api/v2/dispatch", "EV manifest issuance with charging stops"),
)


def describe_routes():
    """Return route metadata with a one line purpose per endpoint."""
    described = []
    for method, path, purpose in ROUTE_DETAILS:
        described.append({
            "method": method,
            "path": path,
            "purpose": purpose,
            "content_type": "application/json",
        })
    return described


def route_methods(path):
    """List the HTTP methods registered for one path."""
    return sorted(
        method for method, route_path, _purpose in ROUTE_DETAILS
        if route_path == path)


def is_known_route(method, path):
    """Report whether the service exposes a method and path pair."""
    return any(
        route_method == method and route_path == path
        for route_method, route_path, _purpose in ROUTE_DETAILS)


def main(argv=None):
    """Serve through the dispatch entry, or print its snapshot."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "snapshot":
        print(dispatch_api.canonical_json(entry_snapshot()))
        return 0
    return dispatch_api.main(args)


if __name__ == "__main__":
    raise SystemExit(main())
