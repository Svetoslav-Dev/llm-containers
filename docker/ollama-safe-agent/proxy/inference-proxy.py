#!/usr/bin/env python3
"""opencode-safe inference proxy: the only way from OpenCode to Ollama.

It runs in its own container, joined to two private Docker networks:

    agent-opencode  (OpenCode agents)  ->  this proxy  ->  agent-ollama (Ollama)

Rules, in order:
  * Only the exact method + path pairs in ROUTES are forwarded. The raw
    request target is compared as a string, so query strings, percent-encoding,
    "//", "..", absolute URLs and every other spelling are refused.
  * Method-override headers, request bodies on GET, chunked request bodies and
    bodies larger than PROXY_MAX_BODY_BYTES are refused.
  * POST bodies must be a JSON object naming a model that is installed locally
    (checked against Ollama's /api/tags, never a hard-coded list). Cloud and
    remote models are refused and are hidden from the model lists.
  * /api/show reports the context length the server really runs with, so
    OpenCode's limits match Ollama's.
  * The upstream is fixed at start-up; requests cannot choose it. Redirects
    are not followed. Responses are streamed through unchanged otherwise.

Python standard library only, so the image needs no packages.
"""
import http.client
import http.server
import json
import os
import re
import socket
import sys
import threading
import time

UPSTREAM_HOST = os.environ.get("PROXY_UPSTREAM_HOST", "ollama-server")
UPSTREAM_PORT = int(os.environ.get("PROXY_UPSTREAM_PORT", "11434"))
LISTEN_PORT = int(os.environ.get("PROXY_LISTEN_PORT", "11434"))
CONTEXT_LENGTH = int(os.environ["PROXY_CONTEXT_LENGTH"])
MAX_BODY = int(os.environ.get("PROXY_MAX_BODY_BYTES", str(8 * 1024 * 1024)))
MAX_JSON_RESPONSE = 16 * 1024 * 1024
MAX_INFERENCE = int(os.environ.get("PROXY_MAX_CONCURRENT", "2"))
MAX_CONNECTIONS = 32
CLIENT_TIMEOUT = 60          # seconds to send a request / accept response data
UPSTREAM_TIMEOUT = 900       # seconds of silence allowed while a model works
INVENTORY_TTL = 5.0          # seconds a local model list is reused

# (method, raw path) -> handler kind. Nothing else is forwarded.
ROUTES = {
    ("GET", "/api/tags"): "tags",               # model discovery
    ("POST", "/api/show"): "show",              # model metadata and capabilities
    ("GET", "/v1/models"): "models",            # OpenAI-compatible discovery
    ("POST", "/v1/chat/completions"): "chat",   # inference (streaming)
}
OVERRIDE_HEADERS = ("x-http-method-override", "x-http-method", "x-method-override")
MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*(:[A-Za-z0-9._-]+)?$")

inference_slots = threading.BoundedSemaphore(MAX_INFERENCE)
connection_slots = threading.BoundedSemaphore(MAX_CONNECTIONS)


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def normalize(name):
    """Ollama treats 'model' and 'model:latest' as the same model."""
    return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"


def is_cloud(entry_or_name):
    if isinstance(entry_or_name, dict):
        if entry_or_name.get("remote_host") or entry_or_name.get("remote_model"):
            return True
        names = [entry_or_name.get("name") or "", entry_or_name.get("model") or ""]
    else:
        names = [entry_or_name]
    return any(n.endswith(("-cloud", ":cloud")) for n in names if n)


def upstream(method, path, body=None, timeout=30):
    conn = http.client.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=timeout)
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=body, headers=headers)
    return conn, conn.getresponse()


def read_limited(resp, limit):
    data = resp.read(limit + 1)
    if len(data) > limit:
        raise Refused(502, "upstream response too large")
    return data


class Inventory:
    """Locally installed, non-cloud models, from Ollama's /api/tags."""

    def __init__(self):
        self.lock = threading.Lock()
        self.stamp = 0.0
        self.raw = None
        self.names = set()

    def get(self):
        with self.lock:
            if self.raw is None or time.monotonic() - self.stamp > INVENTORY_TTL:
                conn, resp = upstream("GET", "/api/tags")
                try:
                    if resp.status != 200:
                        raise Refused(502, f"model server answered {resp.status} to /api/tags")
                    raw = json.loads(read_limited(resp, MAX_JSON_RESPONSE))
                finally:
                    conn.close()
                models = [m for m in raw.get("models", []) if isinstance(m, dict) and not is_cloud(m)]
                raw["models"] = models
                names = set()
                for m in models:
                    for key in ("name", "model"):
                        if isinstance(m.get(key), str) and m[key]:
                            names.add(normalize(m[key]))
                self.raw, self.names, self.stamp = raw, names, time.monotonic()
            return self.raw, self.names


inventory = Inventory()


def check_model(payload, keys):
    model = None
    for key in keys:
        if key in payload:
            model = payload[key]
            break
    if not isinstance(model, str) or not model:
        raise Refused(400, "request must name a model")
    if len(model) > 200 or not MODEL_NAME.match(model) or is_cloud(model):
        raise Refused(403, f"model '{model[:200]}' is not a local model")
    _, names = inventory.get()
    if normalize(model) not in names:
        raise Refused(404, f"model '{model}' is not installed locally; "
                           f"install it on the host with: opencode-safe --pull {model}")
    return model


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "opencode-safe-proxy"
    sys_version = ""
    timeout = CLIENT_TIMEOUT

    def log_message(self, fmt, *args):
        sys.stderr.write("proxy: " + (fmt % args) + "\n")

    def handle_one_request(self):
        # One request per connection keeps the parser and the limits simple.
        self.close_connection = True
        super().handle_one_request()

    # Every method goes through the same gate.
    def do_GET(self):
        self.dispatch()

    do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = do_GET

    def send_json(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def dispatch(self):
        model = "-"
        try:
            # The raw target from the request line: http.server rewrites a
            # leading "//" in self.path, and nothing may be rewritten here.
            parts = self.requestline.split(" ")
            raw = parts[1] if len(parts) == 3 else ""
            kind = ROUTES.get((self.command, raw)) if raw == self.path else None
            if kind is None:
                raise Refused(403, f"{self.command} {self.path[:100]} is not allowed")
            if any(h in self.headers for h in OVERRIDE_HEADERS):
                raise Refused(400, "method override headers are not allowed")
            if "Transfer-Encoding" in self.headers or "Expect" in self.headers:
                raise Refused(400, "chunked or expect-continue requests are not allowed")
            length = self.headers.get("Content-Length")
            if self.command == "GET":
                if length not in (None, "0"):
                    raise Refused(400, "GET requests cannot have a body")
                body = None
            else:
                if length is None or not length.isdigit():
                    raise Refused(411, "Content-Length required")
                if int(length) > MAX_BODY:
                    raise Refused(413, "request body too large")
                body = self.rfile.read(int(length))
                try:
                    payload = json.loads(body)
                except ValueError:
                    raise Refused(400, "request body must be JSON") from None
                if not isinstance(payload, dict):
                    raise Refused(400, "request body must be a JSON object")
            if kind == "tags":
                raw, _ = inventory.get()
                self.send_json(200, raw)
            elif kind == "models":
                self.forward_models()
            elif kind == "show":
                model = check_model(payload, ("model", "name"))
                self.forward_show(model)
            else:
                model = check_model(payload, ("model",))
                if not inference_slots.acquire(timeout=UPSTREAM_TIMEOUT):
                    raise Refused(503, "too many concurrent requests")
                try:
                    self.forward_stream(body)
                finally:
                    inference_slots.release()
            self.log_message('"%s %s" model=%s ok', self.command, self.path[:100], model)
        except Refused as err:
            self.log_message('"%s %s" model=%s refused %d: %s',
                             self.command, self.path[:100], model, err.status, err.message)
            self.send_json(err.status, {"error": err.message})
        except (OSError, http.client.HTTPException, ValueError) as err:
            self.log_message('"%s %s" model=%s failed: %s', self.command, self.path[:100], model, err)
            try:
                self.send_json(502, {"error": "model server unavailable"})
            except OSError:
                pass

    def forward_models(self):
        conn, resp = upstream("GET", "/v1/models")
        try:
            if resp.status != 200:
                raise Refused(502, f"model server answered {resp.status}")
            data = json.loads(read_limited(resp, MAX_JSON_RESPONSE))
        finally:
            conn.close()
        _, names = inventory.get()
        data["data"] = [m for m in data.get("data", [])
                        if isinstance(m, dict) and isinstance(m.get("id"), str)
                        and normalize(m["id"]) in names]
        self.send_json(200, data)

    def forward_show(self, model):
        conn, resp = upstream("POST", "/api/show", json.dumps({"model": model}).encode())
        try:
            if resp.status != 200:
                raise Refused(resp.status if 400 <= resp.status < 500 else 502,
                              f"model server answered {resp.status} to /api/show")
            data = json.loads(read_limited(resp, MAX_JSON_RESPONSE))
        finally:
            conn.close()
        info = data.get("model_info")
        if isinstance(info, dict):
            for key, value in list(info.items()):
                if key.endswith(".context_length") and isinstance(value, int):
                    info[key] = min(value, CONTEXT_LENGTH)
        self.send_json(200, data)

    def forward_stream(self, body):
        conn, resp = upstream("POST", "/v1/chat/completions", body, timeout=UPSTREAM_TIMEOUT)
        try:
            if 300 <= resp.status < 400:
                raise Refused(502, "model server tried to redirect")
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.getheader("Content-Type", "application/json"))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()
            while True:
                chunk = resp.read1(65536)
                if not chunk:
                    break
                self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
        finally:
            conn.close()


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    address_family = socket.AF_INET

    def process_request(self, request, client_address):
        if not connection_slots.acquire(blocking=False):
            request.close()
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            connection_slots.release()


def main():
    if not 512 <= CONTEXT_LENGTH <= 1048576:
        sys.exit("PROXY_CONTEXT_LENGTH out of range")
    server = Server(("0.0.0.0", LISTEN_PORT), Handler)
    sys.stderr.write(f"proxy: listening on :{LISTEN_PORT}, upstream {UPSTREAM_HOST}:{UPSTREAM_PORT}, "
                     f"context {CONTEXT_LENGTH}\n")
    server.serve_forever()


if __name__ == "__main__":
    main()
