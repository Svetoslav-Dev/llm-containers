#!/usr/bin/env python3
"""Run the opencode-safe inference proxy against a fake Ollama and probe it.

Starts docker/ollama-safe-agent/proxy/inference-proxy.py as a real process on
127.0.0.1, with a stand-in for Ollama, and checks the allowlist, model checks,
context rewriting and streaming. No Docker and no real Ollama are involved.
"""
import http.client
import http.server
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

repo = Path(__file__).resolve().parent.parent
proxy_script = repo / "docker" / "ollama-safe-agent" / "proxy" / "inference-proxy.py"

TAGS = {"models": [
    {"name": "gpt-oss:20b", "model": "gpt-oss:20b", "digest": "f38aa0c53da5", "size": 1},
    {"name": "qwen3:8b", "model": "qwen3:8b", "digest": "500a1f067a9f", "size": 1},
    {"name": "gpt-oss:120b-cloud", "model": "gpt-oss:120b-cloud", "remote_host": "https://ollama.com:443",
     "remote_model": "gpt-oss:120b", "digest": "x", "size": 1},
    {"name": "sneaky:latest", "model": "sneaky:latest", "remote_host": "https://example.com", "digest": "y"},
]}
seen = []   # (method, path, body) received by the fake upstream


class FakeOllama(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        seen.append(("GET", self.path, None))
        if self.path == "/api/tags":
            self.reply(TAGS)
        elif self.path == "/v1/models":
            self.reply({"object": "list", "data": [{"id": m["name"]} for m in TAGS["models"]]})
        else:
            self.reply({"error": "upstream reached"}, 418)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        seen.append(("POST", self.path, body))
        if self.path == "/api/show":
            self.reply({"capabilities": ["completion", "tools", "thinking"],
                        "model_info": {"gptoss.context_length": 131072, "general.architecture": "gptoss"}})
        elif self.path == "/v1/chat/completions":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()      # close-delimited stream, like a slow model
            for i in range(3):
                self.wfile.write(f'data: {{"chunk": {i}}}\n\n'.encode())
                self.wfile.flush()
                time.sleep(0.2)
            self.wfile.write(b"data: [DONE]\n\n")
            self.close_connection = True
        else:
            self.reply({"error": "upstream reached"}, 418)

    do_DELETE = do_PUT = do_POST


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
threading.Thread(target=upstream.serve_forever, daemon=True).start()
port = free_port()
proc = subprocess.Popen(
    [sys.executable, "-I", str(proxy_script)],
    env=dict(os.environ, PROXY_UPSTREAM_HOST="127.0.0.1", PROXY_UPSTREAM_PORT=str(upstream.server_address[1]),
             PROXY_LISTEN_PORT=str(port), PROXY_CONTEXT_LENGTH="8192", PROXY_MAX_BODY_BYTES="65536"),
    stderr=subprocess.PIPE, text=True)
try:
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)

    def request(method, path, body=None, headers=None, raw=None):
        if raw is not None:     # send bytes exactly as given
            with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                s.sendall(raw)
                data = b""
                while chunk := s.recv(65536):
                    data += chunk
            status = int(data.split(b" ", 2)[1]) if data.startswith(b"HTTP/") else 0
            return status, data
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
        hdrs = dict(headers or {})
        if data is not None:
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, resp.read()

    def upstream_calls():
        return [(m, p) for m, p, _ in seen]

    # Permitted endpoints work and hide cloud/remote models.
    status, data = request("GET", "/api/tags")
    assert status == 200, (status, data)
    names = [m["name"] for m in json.loads(data)["models"]]
    assert names == ["gpt-oss:20b", "qwen3:8b"], names
    status, data = request("GET", "/v1/models")
    assert status == 200 and [m["id"] for m in json.loads(data)["data"]] == ["gpt-oss:20b", "qwen3:8b"], data
    status, data = request("POST", "/api/show", {"model": "gpt-oss:20b"})
    assert status == 200, data
    show = json.loads(data)
    assert show["model_info"]["gptoss.context_length"] == 8192, "context rewritten to the server setting"
    assert "tools" in show["capabilities"]
    assert request("POST", "/api/show", {"name": "qwen3:8b"})[0] == 200, "legacy 'name' field"

    # Streaming: chunks arrive before the upstream has finished.
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", "/v1/chat/completions",
                 body=json.dumps({"model": "gpt-oss:20b", "stream": True, "messages": []}),
                 headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    assert resp.status == 200 and resp.getheader("Content-Type") == "text/event-stream"
    started = time.monotonic()
    first = resp.read1(65536)
    assert b'"chunk": 0' in first and time.monotonic() - started < 0.5, "first chunk streamed promptly"
    rest = first + resp.read()
    assert rest.count(b"data:") == 4 and rest.endswith(b"[DONE]\n\n"), rest
    assert request("POST", "/v1/chat/completions", {"model": "qwen3:8b", "messages": []})[0] == 200
    assert request("POST", "/v1/chat/completions", {"model": "qwen3:8b", "messages": []})[0] == 200
    sent = [b for m, p, b in seen if p == "/v1/chat/completions"]
    assert json.loads(sent[0])["model"] == "gpt-oss:20b", "body forwarded unchanged"

    # Model checks: cloud, remote, unknown, malformed or missing models are refused.
    before = len([c for c in upstream_calls() if c[1] == "/v1/chat/completions"])
    for model in ("gpt-oss:120b-cloud", "sneaky:latest", "gpt-oss:20b-cloud", "glm-4.6:cloud", "llama3:70b",
                  "", "a b", "../x", 7, None, "x" * 300):
        status, data = request("POST", "/v1/chat/completions", {"model": model, "messages": []})
        assert status in (400, 403, 404), (model, status, data)
    assert request("POST", "/v1/chat/completions", {"messages": []})[0] == 400
    status, data = request("POST", "/api/show", {"model": "llama3:70b"})
    assert status == 404 and b"opencode-safe --pull llama3:70b" in data, data
    after = len([c for c in upstream_calls() if c[1] == "/v1/chat/completions"])
    assert after == before, "refused requests never reach the model server"

    # Only the exact method + path pairs; everything else is refused before Ollama.
    calls_before = list(upstream_calls())
    for method, path in (("POST", "/api/pull"), ("POST", "/api/push"), ("POST", "/api/create"),
                         ("POST", "/api/copy"), ("DELETE", "/api/delete"), ("POST", "/api/generate"),
                         ("POST", "/api/chat"), ("POST", "/api/embed"), ("GET", "/api/ps"),
                         ("GET", "/api/version"), ("GET", "/"), ("POST", "/v1/completions"),
                         ("POST", "/v1/responses"), ("POST", "/v1/embeddings"),
                         ("POST", "/api/tags"), ("GET", "/api/show"), ("GET", "/v1/chat/completions"),
                         ("PUT", "/v1/chat/completions"), ("HEAD", "/api/tags"), ("OPTIONS", "/api/tags"),
                         ("GET", "/api/tags?x=1"), ("GET", "/api/tags/"), ("GET", "/API/TAGS"),
                         ("GET", "/api/%74ags"), ("GET", "/api%2ftags"), ("GET", "//api/tags"),
                         ("GET", "/api/./tags"), ("GET", "/x/../api/tags"), ("GET", "/api/tags#x"),
                         ("POST", "/v1/chat/completions/"), ("POST", "/v1//chat/completions"),
                         ("POST", "/v1/chat%2Fcompletions")):
        body = {"model": "gpt-oss:20b", "name": "gpt-oss:20b"} if method in ("POST", "PUT", "DELETE") else None
        status, _ = request(method, path, body)
        assert status in (403, 400, 501), (method, path, status)
    for raw in (b"GET http://ollama-server:11434/api/tags HTTP/1.1\r\nHost: x\r\n\r\n",
                b"GET http://127.0.0.1/api/pull HTTP/1.1\r\nHost: x\r\n\r\n",
                b"GET /api/tags HTTP/1.1 extra\r\nHost: x\r\n\r\n",
                b"GET\t/api/tags HTTP/1.1\r\nHost: x\r\n\r\n"):
        status, data = request(None, None, raw=raw)
        assert status in (0, 400, 403) and b"gpt-oss" not in data, (raw, status, data)
    assert upstream_calls() == calls_before, "nothing reached Ollama"

    # Method overrides, chunked bodies, GET bodies, oversized and non-JSON bodies.
    assert request("POST", "/api/show", {"model": "gpt-oss:20b"},
                   {"X-HTTP-Method-Override": "DELETE"})[0] == 400
    assert request("GET", "/api/tags", headers={"X-Method-Override": "POST"})[0] == 400
    assert request("GET", "/api/tags", body=b"{}")[0] == 400
    assert request("POST", "/api/show", body=b"not json")[0] == 400
    assert request("POST", "/api/show", body=b"[1]")[0] == 400
    assert request("POST", "/v1/chat/completions",
                   {"model": "gpt-oss:20b", "messages": [{"content": "x" * 70000}]})[0] == 413
    chunked = (b"POST /api/show HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n"
               b"Content-Type: application/json\r\n\r\n15\r\n{\"model\":\"qwen3:8b\"}\r\n0\r\n\r\n")
    assert request(None, None, raw=chunked)[0] == 400
    smuggle = (b"POST /api/show HTTP/1.1\r\nHost: x\r\nContent-Length: 21\r\n\r\n{\"model\":\"qwen3:8b\"}"
               b"POST /api/pull HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n{}")
    status, data = request(None, None, raw=smuggle)
    assert data.count(b"HTTP/1.1 ") == 1, "one request per connection; the rest is dropped"
    assert ("POST", "/api/pull") not in upstream_calls()
    no_length = b"POST /api/show HTTP/1.1\r\nHost: x\r\n\r\n"
    assert request(None, None, raw=no_length)[0] == 411
finally:
    proc.terminate()
    _, log = proc.communicate(timeout=5)
    upstream.shutdown()
assert "refused 403" in log and "ok" in log, log
print("Inference proxy checks passed (real proxy process, fake Ollama upstream).")
