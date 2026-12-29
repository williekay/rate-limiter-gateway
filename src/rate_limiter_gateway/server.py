"""Thin http.server wrapper: GET /check with an X-Client-Id header."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from .api import handle_request
from .gateway import RateLimiterGateway

def serve(port=8080):
    gateway = RateLimiterGateway()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status, headers, body = handle_request(
                gateway, "GET", self.path, dict(self.headers))
            data = json.dumps(body).encode()
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def log_message(self, *args): pass
    print(f"rate-limiter-gateway listening on http://127.0.0.1:{port}")
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()

if __name__ == "__main__":
    serve()
