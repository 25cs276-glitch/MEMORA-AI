"""Token-checking proxy in front of a local Ollama. Listens on 127.0.0.1 only."""
import hmac
import http.client
import json
import os
from pathlib import Path
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BODY = 32_768
MAX_REPLY = 524_288


def _load_local_token() -> str:
    token = os.environ.get("OLLAMA_AUTH_TOKEN", "")
    if token:
        return token
    repo_root = Path(__file__).resolve().parents[1]
    for candidate in (repo_root / "backend" / ".env.ollama", repo_root / "backend" / ".env"):
        if not candidate.exists():
            continue
        for line in candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, val = stripped.split("=", 1)
            if key.strip() == "OLLAMA_AUTH_TOKEN":
                return val.strip().strip('"').strip("'")
    return ""


def make_server(
    token,
    upstream="http://127.0.0.1:11434",
    model="qwen2.5:3b",
    port=8787,
    timeout=120,
    max_concurrency=1,
    max_queue=4,
    queue_timeout=15.0,
):
    if len(token or "") < 32 or not token.isascii():
        raise ValueError("OLLAMA_AUTH_TOKEN must be at least 32 ASCII characters.")
    upstream_timeout = float(timeout)
    busy = threading.Semaphore(max(1, int(max_concurrency)))
    queue_lock = threading.Lock()
    state = {"queued": 0}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 15  # limit for slow or stalled initial request reads

        def log_message(self, *args):  # never log requests, headers or bodies
            pass

        def reply(self, status, body):
            data = json.dumps(body).encode()
            self.close_connection = True
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()

        def _drain_small_body(self):
            try:
                length = int(self.headers.get("Content-Length", "0") or "0")
            except ValueError:
                return
            if 0 < length <= MAX_BODY:
                try:
                    self.rfile.read(length)
                except OSError:
                    pass

        def authorized(self):
            given = self.headers.get("Authorization", "").encode("latin-1", "replace")
            return hmac.compare_digest(given, f"Bearer {token}".encode())

        def forward(self, path, payload=None, limit=upstream_timeout):
            request = urllib.request.Request(
                upstream + path,
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            try:
                with opener.open(request, timeout=limit) as response:
                    raw = response.read(MAX_REPLY + 1)
                if len(raw) > MAX_REPLY:
                    raise ValueError("reply too large")
                return json.loads(raw)
            except TimeoutError:
                self.reply(504, {"error": "upstream timeout"})
            except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
                self.reply(502, {"error": "upstream unavailable"})

        def do_GET(self):
            try:
                if not self.authorized():
                    return self.reply(401, {"error": "unauthorized"})
                if self.path != "/api/tags":
                    return self.reply(404, {"error": "not found"})
                result = self.forward("/api/tags", limit=5)
                if result is not None:
                    models = result.get("models", []) if isinstance(result, dict) else []
                    names = [m.get("name") for m in models if isinstance(m, dict)]
                    self.reply(200, {"models": [{"name": n} for n in names if n == model]})
            except Exception:
                try:
                    self.reply(500, {"error": "internal proxy error"})
                except OSError:
                    pass

        def do_POST(self):
            try:
                if not self.authorized():
                    self._drain_small_body()
                    return self.reply(401, {"error": "unauthorized"})
                if self.path != "/api/generate":
                    self._drain_small_body()
                    return self.reply(404, {"error": "not found"})
                try:
                    length = int(self.headers.get("Content-Length", ""))
                    if not 0 < length <= MAX_BODY:
                        return self.reply(413, {"error": "invalid size"})
                    if self.headers.get("Expect", "").lower() == "100-continue":
                        self.send_response_only(100)
                        self.end_headers()
                    body = json.loads(self.rfile.read(length))
                    prompt = body["prompt"]
                    system = "" if body.get("system") is None else body.get("system")
                    if body.get("model") != model or not isinstance(prompt, str) or not isinstance(system, str):
                        raise ValueError
                except (ValueError, KeyError, TypeError, AttributeError):
                    return self.reply(400, {"error": "invalid request"})

                try:
                    self.connection.settimeout(max(upstream_timeout + float(queue_timeout) + 15.0, 60.0))
                except OSError:
                    pass

                with queue_lock:
                    if state["queued"] >= max_queue:
                        return self.reply(429, {"error": "queue full"})
                    state["queued"] += 1

                acquired = False
                try:
                    acquired = busy.acquire(timeout=queue_timeout)
                    if not acquired:
                        return self.reply(429, {"error": "busy"})
                    with queue_lock:
                        state["queued"] = max(0, state["queued"] - 1)
                    # Rebuilt from scratch so callers cannot pass other options through.
                    safe = {
                        "model": model,
                        "system": system,
                        "prompt": prompt,
                        "stream": False,
                        "options": {"temperature": 0.1, "num_predict": 450},
                    }
                    if body.get("format") == "json":
                        safe["format"] = "json"
                    result = self.forward("/api/generate", json.dumps(safe).encode())
                    if result is not None:
                        text = result.get("response") if isinstance(result, dict) else None
                        if isinstance(text, str):
                            self.reply(200, {"response": text})
                        else:
                            self.reply(502, {"error": "invalid upstream reply"})
                finally:
                    if acquired:
                        busy.release()
                    else:
                        with queue_lock:
                            state["queued"] = max(0, state["queued"] - 1)
            except Exception:
                try:
                    self.reply(500, {"error": "internal proxy error"})
                except OSError:
                    pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    timeout_val = int(os.environ.get("OLLAMA_PROXY_TIMEOUT") or os.environ.get("OLLAMA_TIMEOUT") or "120")
    server = make_server(_load_local_token(), timeout=timeout_val)
    print("Ollama proxy listening on 127.0.0.1:8787", flush=True)
    server.serve_forever()
