import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest_plugins = ["pytester"]


class LocalServer:
    """An API on 127.0.0.1 that sends the queued replies and remembers what it received."""

    def __init__(self):
        self.requests = []
        self.replies = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("content-length", 0)))
                outer.requests.append((self.path, dict(self.headers), body))
                default = (200, {"Content-Type": "application/json"}, b'{"call": %d}' % len(outer.requests))
                status, headers, reply = outer.replies.pop(0) if outer.replies else default
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            do_GET = do_POST

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def server():
    local = LocalServer()
    yield local
    local.close()


# Built from parts, so that secret scanners don't take them for real keys.
@pytest.fixture
def keys():
    return {
        "openai": "sk-" + "proj-" + "Ab1_" * 8,
        "anthropic": "sk-" + "ant-api03-" + "Cd2-" * 8,
        "google": "AI" + "za" + "Ef3_x" * 7,
        "unknown": "company-gateway-" + "secret-42",
    }
