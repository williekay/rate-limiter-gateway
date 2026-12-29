"""Thin http.server wrapper around api.handle_request."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .api import handle_request
from .config import Settings
from .service import GatewayService

MAX_BODY_BYTES = 64 * 1024


def make_server(settings=None, service=None):
    settings = settings or Settings.from_env()
    service = service or GatewayService(settings=settings)

    class Handler(BaseHTTPRequestHandler):
        def _dispatch(self, method):
            body = None
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                if length > MAX_BODY_BYTES:
                    return self._send(413, {}, {"error": "request body too large"})
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw) if raw else None
                except json.JSONDecodeError:
                    return self._send(400, {}, {"error": "body must be valid JSON"})
            status, headers, payload = handle_request(
                service, method, self.path, dict(self.headers), body)
            self._send(status, headers, payload)

        def _send(self, status, headers, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_PUT(self):
            self._dispatch("PUT")

        def do_DELETE(self):
            self._dispatch("DELETE")

        def log_message(self, *args):
            pass  # structured logs come from the service layer

    return ThreadingHTTPServer((settings.host, settings.port), Handler)


def serve(port=None, host=None):
    settings = Settings.from_env()
    if port is not None or host is not None:
        settings = Settings(
            host=host or settings.host, port=port or settings.port,
            burst_capacity=settings.burst_capacity,
            refill_per_second=settings.refill_per_second,
            window_limit=settings.window_limit,
            window_seconds=settings.window_seconds,
            database_path=settings.database_path,
            log_level=settings.log_level,
            allowlist=settings.allowlist, blocklist=settings.blocklist)
    server = make_server(settings)
    print(f"rate-limiter-gateway listening on http://{settings.host}:{settings.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    serve()
