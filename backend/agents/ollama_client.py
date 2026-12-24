"""Thread-safe Ollama client with concurrency limits, queue handling, retries, and model checks."""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

logger = logging.getLogger("memora.ollama")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # Never forward Bearer tokens on HTTP redirects.


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)

_ENABLED_VALUES = {"1", "true", "yes", "on"}


def is_ollama_enabled() -> bool:
    return os.getenv("MEMORA_OLLAMA_ENABLED", "true").strip().lower() in _ENABLED_VALUES


class OllamaClient:
    """Bounded-concurrency, retry-capable Ollama HTTP client."""

    def __init__(
        self,
        ollama_url: str | None = None,
        model: str | None = None,
        timeout: int | None = None,
        max_concurrency: int | None = None,
        max_queue: int | None = None,
        queue_timeout: float | None = None,
        max_retries: int | None = None,
    ):
        self.ollama_url = ollama_url or os.getenv(
            "OLLAMA_URL", "http://localhost:11434/api/generate"
        )
        self.model = model or os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
        self.timeout = int(timeout or os.getenv("OLLAMA_TIMEOUT", "90"))
        self.max_concurrency = max(
            1, int(max_concurrency or os.getenv("OLLAMA_MAX_CONCURRENCY", "2"))
        )
        self.max_queue = max(0, int(max_queue if max_queue is not None else os.getenv("OLLAMA_MAX_QUEUE", "8")))
        self.queue_timeout = max(
            0.1, float(queue_timeout or os.getenv("OLLAMA_QUEUE_TIMEOUT", "20"))
        )
        self.max_retries = max(
            0, int(max_retries if max_retries is not None else os.getenv("OLLAMA_MAX_RETRIES", "1"))
        )
        self._semaphore = threading.Semaphore(self.max_concurrency)
        self._state_lock = threading.Lock()
        self._active_requests = 0
        self._queued_requests = 0

    def auth_headers(self) -> dict[str, str]:
        token = os.getenv("OLLAMA_AUTH_TOKEN", "").strip()
        if not token:
            return {}
        parsed = urllib.parse.urlsplit(self.ollama_url)
        if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1"}:
            raise ConnectionError("Refusing to send the Ollama token without HTTPS.")
        return {"Authorization": f"Bearer {token}"}

    @staticmethod
    def open_url(request: urllib.request.Request, timeout: float):
        return _OPENER.open(request, timeout=timeout)

    def _tags_url(self) -> str:
        parsed = urllib.parse.urlsplit(self.ollama_url)
        host = "127.0.0.1" if parsed.hostname == "localhost" else parsed.hostname
        netloc = f"{host}:{parsed.port}" if parsed.port else (host or "")
        path = parsed.path or "/api/generate"
        if path.endswith("/api/generate"):
            path = path[: -len("/api/generate")] + "/api/tags"
        elif not path.endswith("/api/tags"):
            path = path.rstrip("/") + "/api/tags"
        return urllib.parse.urlunsplit((parsed.scheme, netloc, path, "", ""))

    def queue_metrics(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                "max_concurrency": self.max_concurrency,
                "max_queue": self.max_queue,
                "active_requests": self._active_requests,
                "queued_requests": self._queued_requests,
            }

    def check_status(self, *, timeout: float = 3.0) -> dict[str, Any]:
        """Verify Ollama reachability and whether the configured model is installed."""
        metrics = self.queue_metrics()
        if not is_ollama_enabled():
            return {
                "enabled": False,
                "reachable": False,
                "model": self.model,
                "model_available": False,
                "available_models": [],
                "auth_configured": bool(os.getenv("OLLAMA_AUTH_TOKEN", "").strip()),
                **metrics,
            }
        try:
            headers = self.auth_headers()
            req = urllib.request.Request(self._tags_url(), headers=headers, method="GET")
            with self.open_url(req, timeout) as resp:
                raw = resp.read(262_144).decode("utf-8", errors="replace")
                reachable = resp.status == 200
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return {
                "enabled": True,
                "reachable": False,
                "model": self.model,
                "model_available": False,
                "available_models": [],
                "auth_configured": bool(os.getenv("OLLAMA_AUTH_TOKEN", "").strip()),
                **metrics,
            }

        available_models: list[str] = []
        try:
            payload = json.loads(raw) if raw else {}
            models = payload.get("models", []) if isinstance(payload, dict) else []
            for item in models:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    available_models.append(item["name"])
        except (json.JSONDecodeError, TypeError):
            available_models = []

        target = self.model.strip()
        model_available = any(
            name == target or (":" not in target and name.split(":", 1)[0] == target)
            for name in available_models
        )
        return {
            "enabled": True,
            "reachable": reachable,
            "model": self.model,
            "model_available": model_available,
            "available_models": available_models,
            "auth_configured": bool(os.getenv("OLLAMA_AUTH_TOKEN", "").strip()),
            **metrics,
        }

    def generate(
        self,
        *,
        system_prompt: str,
        prompt: str,
        timeout: float | None = None,
        num_predict: int = 450,
        temperature: float = 0.1,
        response_format: str | None = None,
        open_fn=None,
    ) -> str:
        """Execute a queued, concurrency-limited, retryable Ollama /api/generate call."""
        if not is_ollama_enabled():
            raise ConnectionError("Ollama is disabled for this deployment.")

        effective_timeout = float(timeout or self.timeout)
        deadline = time.monotonic() + effective_timeout
        opener = open_fn or self.open_url

        with self._state_lock:
            if self._queued_requests >= self.max_queue and self._active_requests >= self.max_concurrency:
                raise TimeoutError("Ollama request queue is full.")
            self._queued_requests += 1

        acquired = False
        try:
            wait_limit = min(self.queue_timeout, max(0.1, deadline - time.monotonic()))
            acquired = self._semaphore.acquire(timeout=wait_limit)
            if not acquired:
                raise TimeoutError("Ollama request timed out waiting in queue.")

            with self._state_lock:
                self._queued_requests = max(0, self._queued_requests - 1)
                self._active_requests += 1

            payload: dict[str, Any] = {
                "model": self.model,
                "system": system_prompt,
                "prompt": prompt,
                "stream": False,
                "options": {
                    "temperature": temperature,
                    "num_predict": num_predict,
                },
            }
            if response_format:
                payload["format"] = response_format

            body_bytes = json.dumps(payload).encode("utf-8")
            headers = {"Content-Type": "application/json", **self.auth_headers()}

            last_exc: Exception | None = None
            for attempt in range(self.max_retries + 1):
                remaining = deadline - time.monotonic()
                if remaining <= 0.2:
                    raise TimeoutError(f"Ollama request timed out after {effective_timeout:.0f}s.")
                request = urllib.request.Request(
                    self.ollama_url,
                    data=body_bytes,
                    headers=headers,
                    method="POST",
                )
                try:
                    with opener(request, remaining) as response:
                        raw_body = response.read(524_288).decode("utf-8")
                    break
                except (TimeoutError, socket.timeout) as exc:
                    raise TimeoutError(
                        f"Ollama request timed out after {effective_timeout:.0f}s."
                    ) from exc
                except urllib.error.HTTPError as exc:
                    if exc.code in {429, 502, 503, 504} and attempt < self.max_retries:
                        last_exc = exc
                        sleep_for = min(0.5 * (attempt + 1), max(0.0, deadline - time.monotonic() - 0.5))
                        if sleep_for > 0:
                            time.sleep(sleep_for)
                        continue
                    if exc.code in {401, 403}:
                        raise ConnectionError("Ollama authentication failed.") from None
                    raise ConnectionError(f"Ollama service returned HTTP {exc.code}.") from None
                except urllib.error.URLError as exc:
                    last_exc = exc
                    if attempt < self.max_retries and (deadline - time.monotonic()) > 1.5:
                        time.sleep(0.3)
                        continue
                    raise ConnectionError("Ollama service is unavailable.") from None
            else:
                raise ConnectionError("Ollama service is unavailable.") from last_exc

            try:
                result = json.loads(raw_body)
            except json.JSONDecodeError as exc:
                raise ValueError("Ollama returned invalid JSON.") from exc

            if isinstance(result, dict) and result.get("error"):
                raise RuntimeError("Ollama model error.")

            response_text = result.get("response") if isinstance(result, dict) else None
            text = response_text.strip() if isinstance(response_text, str) else ""
            if not text:
                raise ValueError("Ollama returned an empty response.")
            return text
        finally:
            if acquired:
                with self._state_lock:
                    self._active_requests = max(0, self._active_requests - 1)
                self._semaphore.release()
            else:
                with self._state_lock:
                    self._queued_requests = max(0, self._queued_requests - 1)
