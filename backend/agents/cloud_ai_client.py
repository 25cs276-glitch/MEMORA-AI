"""Zero-cost cloud AI (OpenRouter free-tier) client and unified AI provider router."""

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

from agents.ollama_client import OllamaClient, _NoRedirect, is_ollama_enabled
from privacy import redact_sensitive_text

logger = logging.getLogger("memora.cloud_ai")

_ENABLED_VALUES = {"1", "true", "yes", "on"}
DEFAULT_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
DEFAULT_OPENROUTER_FREE_MODEL = "google/gemma-4-26b-a4b-it:free"
OPENROUTER_FREE_ROUTER = "openrouter/free"

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def is_free_model_id(model_id: str | None) -> bool:
    """Return True only for OpenRouter zero-cost free-tier model identifiers."""
    value = (model_id or "").strip()
    if not value:
        return False
    return value == OPENROUTER_FREE_ROUTER or value.endswith(":free")


def is_cloud_ai_enabled() -> bool:
    explicit = os.getenv("MEMORA_CLOUD_AI_ENABLED")
    if explicit is not None and explicit.strip():
        return explicit.strip().lower() in _ENABLED_VALUES
    provider = os.getenv("MEMORA_AI_PROVIDER", "auto").strip().lower()
    if provider == "openrouter":
        return True
    return bool(os.getenv("OPENROUTER_API_KEY", "").strip())


def allow_paid_ai() -> bool:
    return os.getenv("MEMORA_ALLOW_PAID_AI", "false").strip().lower() in _ENABLED_VALUES


def get_configured_ai_provider() -> str:
    """Resolve active AI generation provider from environment ('openrouter', 'ollama', 'none')."""
    provider = os.getenv("MEMORA_AI_PROVIDER", "auto").strip().lower()
    if provider in {"none", "disabled", "off", "false"}:
        return "none"
    if provider == "openrouter":
        return "openrouter" if is_cloud_ai_enabled() else "none"
    if provider == "ollama":
        return "ollama" if is_ollama_enabled() else "none"
    if is_cloud_ai_enabled() and os.getenv("OPENROUTER_API_KEY", "").strip():
        return "openrouter"
    if is_ollama_enabled():
        return "ollama"
    return "none"


def _extract_message_content(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0]
    if not isinstance(first, dict):
        return ""
    message = first.get("message")
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts).strip()
    return ""


class OpenRouterClient:
    """Zero-cost, bounded-concurrency OpenRouter Chat Completions client."""

    provider_name = "openrouter"
    provider_label = "OpenRouter"
    mode = "cloud"

    def __init__(
        self,
        api_key: str | None = None,
        api_url: str | None = None,
        models_url: str | None = None,
        model: str | None = None,
        timeout: int | None = None,
        max_concurrency: int | None = None,
        max_queue: int | None = None,
        queue_timeout: float | None = None,
        max_retries: int | None = None,
        allow_paid: bool | None = None,
        fallback_to_free_router: bool | None = None,
    ):
        self._explicit_api_key = api_key
        self.api_url = (api_url or os.getenv("OPENROUTER_URL", DEFAULT_OPENROUTER_URL)).strip()
        self.models_url = (models_url or os.getenv("OPENROUTER_MODELS_URL", DEFAULT_OPENROUTER_MODELS_URL)).strip()
        self.model = (model or os.getenv("OPENROUTER_MODEL", DEFAULT_OPENROUTER_FREE_MODEL)).strip()
        self.timeout = int(timeout or os.getenv("OPENROUTER_TIMEOUT", "45"))
        self.max_concurrency = max(
            1, int(max_concurrency or os.getenv("OPENROUTER_MAX_CONCURRENCY", "4"))
        )
        self.max_queue = max(
            0, int(max_queue if max_queue is not None else os.getenv("OPENROUTER_MAX_QUEUE", "16"))
        )
        self.queue_timeout = max(
            0.1, float(queue_timeout or os.getenv("OPENROUTER_QUEUE_TIMEOUT", "20"))
        )
        self.max_retries = max(
            0, int(max_retries if max_retries is not None else os.getenv("OPENROUTER_MAX_RETRIES", "1"))
        )
        self._explicit_allow_paid = allow_paid
        if fallback_to_free_router is None:
            raw_fb = os.getenv("OPENROUTER_FALLBACK_FREE_ROUTER", "true")
            self.fallback_to_free_router = raw_fb.strip().lower() in _ENABLED_VALUES
        else:
            self.fallback_to_free_router = bool(fallback_to_free_router)

        self._semaphore = threading.Semaphore(self.max_concurrency)
        self._state_lock = threading.Lock()
        self._active_requests = 0
        self._queued_requests = 0

    @property
    def api_key(self) -> str:
        if self._explicit_api_key is not None:
            return self._explicit_api_key.strip()
        return os.getenv("OPENROUTER_API_KEY", "").strip()

    @property
    def allow_paid_ai(self) -> bool:
        if self._explicit_allow_paid is not None:
            return bool(self._explicit_allow_paid)
        return allow_paid_ai()

    @staticmethod
    def open_url(request: urllib.request.Request, timeout: float):
        return _OPENER.open(request, timeout=timeout)

    def _validate_url(self, url: str) -> None:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https":
            raise ConnectionError("Refusing to send OpenRouter credentials without HTTPS.")

    def _assert_free_model(self, model_id: str) -> None:
        if not self.allow_paid_ai and not is_free_model_id(model_id):
            raise ValueError(
                f"Paid AI models are blocked (MEMORA_ALLOW_PAID_AI=false): {model_id!r}."
            )

    def auth_headers(self) -> dict[str, str]:
        key = self.api_key
        if not key:
            raise ConnectionError("OpenRouter API key is not configured.")
        self._validate_url(self.api_url)
        site_url = os.getenv("OPENROUTER_SITE_URL", "https://memora-ai-ten.vercel.app").strip()
        app_name = os.getenv("OPENROUTER_APP_NAME", "MEMORA AI").strip()
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "MEMORA-AI/1.0",
        }
        if site_url:
            headers["HTTP-Referer"] = site_url
        if app_name:
            headers["X-Title"] = app_name
        return headers

    def check_status(self, timeout: float = 4.0, open_fn=None) -> dict[str, Any]:
        """Check OpenRouter free-tier configuration and zero-cost catalog availability without spending tokens."""
        enabled = is_cloud_ai_enabled()
        key_configured = bool(self.api_key)
        free_only = not self.allow_paid_ai
        if not enabled:
            return {
                "provider": "openrouter",
                "mode": "cloud",
                "enabled": False,
                "reachable": False,
                "model": self.model,
                "model_available": False,
                "free_only": free_only,
                "free_verified": False,
                "key_configured": key_configured,
                "reason": "Cloud AI is disabled.",
            }
        if free_only and not is_free_model_id(self.model):
            return {
                "provider": "openrouter",
                "mode": "cloud",
                "enabled": True,
                "reachable": False,
                "model": self.model,
                "model_available": False,
                "free_only": True,
                "free_verified": False,
                "key_configured": key_configured,
                "reason": "Configured model does not satisfy zero-cost policy.",
            }
        if not key_configured:
            return {
                "provider": "openrouter",
                "mode": "cloud",
                "enabled": True,
                "reachable": False,
                "model": self.model,
                "model_available": False,
                "free_only": free_only,
                "free_verified": False,
                "key_configured": False,
                "reason": "OPENROUTER_API_KEY is not configured.",
            }

        opener = open_fn or self.open_url
        try:
            self._validate_url(self.models_url)
            req = urllib.request.Request(
                self.models_url,
                headers={"User-Agent": "MEMORA-AI/1.0"},
                method="GET",
            )
            with opener(req, timeout) as resp:
                raw = resp.read(2_097_152).decode("utf-8")
            data = json.loads(raw)
            models = data.get("data", []) if isinstance(data, dict) else []
            entry = next(
                (m for m in models if isinstance(m, dict) and m.get("id") == self.model),
                None,
            )
            pricing = (entry or {}).get("pricing") or {}
            is_zero_priced = (
                entry is not None
                and str(pricing.get("prompt", "")) == "0"
                and str(pricing.get("completion", "")) == "0"
            )
            return {
                "provider": "openrouter",
                "mode": "cloud",
                "enabled": True,
                "reachable": True,
                "model": self.model,
                "model_available": entry is not None and (not free_only or is_zero_priced),
                "free_only": free_only,
                "free_verified": is_zero_priced,
                "key_configured": True,
                "reason": None if entry is not None else "Configured free model not found in live OpenRouter catalog.",
            }
        except Exception as exc:
            return {
                "provider": "openrouter",
                "mode": "cloud",
                "enabled": True,
                "reachable": False,
                "model": self.model,
                "model_available": False,
                "free_only": free_only,
                "free_verified": False,
                "key_configured": True,
                "reason": type(exc).__name__,
            }

    def _post_chat(
        self,
        *,
        model_id: str,
        system_prompt: str,
        prompt: str,
        num_predict: int,
        temperature: float,
        response_format: str | None,
        headers: dict[str, str],
        deadline: float,
        effective_timeout: float,
        opener,
    ) -> str:
        self._assert_free_model(model_id)

        safe_system = redact_sensitive_text(system_prompt) or system_prompt
        safe_prompt = redact_sensitive_text(prompt) or prompt
        effective_max_tokens = max(int(num_predict), 1400)
        merge_system_as_user = False

        def build_body(merge_system: bool) -> bytes:
            messages = (
                [{"role": "user", "content": f"{safe_system.strip()}\n\n{safe_prompt}"}]
                if merge_system
                else [
                    {"role": "system", "content": safe_system},
                    {"role": "user", "content": safe_prompt},
                ]
            )
            payload: dict[str, Any] = {
                "model": model_id,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": effective_max_tokens,
            }
            if response_format == "json":
                payload["response_format"] = {"type": "json_object"}
            return json.dumps(payload, ensure_ascii=False).encode("utf-8")

        last_exc: Exception | None = None
        start_time = time.monotonic()

        for attempt in range(self.max_retries + 2):
            remaining = deadline - time.monotonic()
            if remaining <= 0.2:
                raise TimeoutError(f"OpenRouter request timed out after {effective_timeout:.0f}s.")
            request = urllib.request.Request(
                self.api_url,
                data=build_body(merge_system_as_user),
                headers=headers,
                method="POST",
            )
            try:
                with opener(request, remaining) as response:
                    raw_body = response.read(524_288).decode("utf-8")
                break
            except (TimeoutError, socket.timeout) as exc:
                logger.warning("OpenRouter timeout (model=%s, timeout=%.1fs)", model_id, effective_timeout)
                raise TimeoutError(
                    f"OpenRouter request timed out after {effective_timeout:.0f}s."
                ) from exc
            except urllib.error.HTTPError as exc:
                err_detail = ""
                try:
                    raw_err = exc.read(512).decode("utf-8", "ignore")
                    parsed_err = json.loads(raw_err)
                    err_obj = parsed_err.get("error") if isinstance(parsed_err, dict) else None
                    if isinstance(err_obj, dict) and err_obj.get("message"):
                        err_detail = str(err_obj["message"])[:180]
                except Exception:
                    err_detail = ""
                err_detail = (redact_sensitive_text(err_detail) or "").replace("\n", " ")
                logger.warning(
                    "OpenRouter HTTP %s (model=%s): %s",
                    exc.code,
                    model_id,
                    err_detail or "no error detail",
                )
                if exc.code in {401, 403}:
                    raise ConnectionError("OpenRouter authentication failed.") from None
                if exc.code == 402:
                    raise ConnectionError(
                        "OpenRouter free quota or account balance unavailable; paid models are disabled."
                    ) from None
                if exc.code == 404:
                    raise ConnectionError(f"OpenRouter model {model_id} is unavailable (HTTP 404).") from None
                if (
                    exc.code == 400
                    and not merge_system_as_user
                    and any(k in err_detail.lower() for k in ("developer instruction", "system"))
                    and (deadline - time.monotonic()) > 1.5
                ):
                    merge_system_as_user = True
                    continue
                if exc.code in {429, 502, 503, 504} and attempt < self.max_retries:
                    last_exc = exc
                    sleep_for = min(0.6 * (attempt + 1), max(0.0, deadline - time.monotonic() - 0.5))
                    if sleep_for > 0:
                        time.sleep(sleep_for)
                    continue
                if exc.code == 429:
                    raise TimeoutError("OpenRouter free-tier rate limit exceeded (HTTP 429).") from None
                raise ConnectionError(f"OpenRouter service returned HTTP {exc.code}.") from None
            except urllib.error.URLError as exc:
                last_exc = exc
                logger.warning("OpenRouter network error (model=%s): %s", model_id, type(exc).__name__)
                if attempt < self.max_retries and (deadline - time.monotonic()) > 1.5:
                    time.sleep(0.3)
                    continue
                raise ConnectionError("OpenRouter service is unavailable.") from None
        else:
            raise ConnectionError("OpenRouter service is unavailable.") from last_exc

        try:
            result = json.loads(raw_body)
        except json.JSONDecodeError as exc:
            logger.warning("OpenRouter invalid JSON (model=%s)", model_id)
            raise ValueError("OpenRouter returned invalid JSON.") from exc

        if isinstance(result, dict) and result.get("error"):
            err = result.get("error")
            code = err.get("code") if isinstance(err, dict) else None
            msg = str(err.get("message") or "")[:180] if isinstance(err, dict) else ""
            logger.warning("OpenRouter payload error (model=%s, code=%s): %s", model_id, code, msg)
            if code in {401, 403}:
                raise ConnectionError("OpenRouter authentication failed.")
            if code == 402:
                raise ConnectionError("OpenRouter free quota or balance exhausted; paid fallback blocked.")
            if code == 429:
                raise TimeoutError("OpenRouter free-tier rate limit exceeded.")
            raise RuntimeError("OpenRouter model error.")

        text = _extract_message_content(result)
        if not text:
            logger.warning("OpenRouter empty response content (model=%s)", model_id)
            raise ValueError("OpenRouter returned an empty response.")
        logger.info(
            "OpenRouter generation succeeded (model=%s, elapsed_ms=%.0f)",
            model_id,
            (time.monotonic() - start_time) * 1000,
        )
        return text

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
        """Execute a queued, concurrency-limited, zero-cost OpenRouter Chat Completions request."""
        if not is_cloud_ai_enabled():
            raise ConnectionError("Cloud AI is disabled for this deployment.")
        self._assert_free_model(self.model)

        headers = self.auth_headers()
        effective_timeout = float(timeout or self.timeout)
        deadline = time.monotonic() + effective_timeout
        opener = open_fn or self.open_url

        with self._state_lock:
            if self._queued_requests >= self.max_queue and self._active_requests >= self.max_concurrency:
                raise TimeoutError("OpenRouter request queue is full.")
            self._queued_requests += 1

        acquired = False
        try:
            wait_limit = min(self.queue_timeout, max(0.1, deadline - time.monotonic()))
            acquired = self._semaphore.acquire(timeout=wait_limit)
            if not acquired:
                raise TimeoutError("OpenRouter request timed out waiting in queue.")

            with self._state_lock:
                self._queued_requests = max(0, self._queued_requests - 1)
                self._active_requests += 1

            try:
                return self._post_chat(
                    model_id=self.model,
                    system_prompt=system_prompt,
                    prompt=prompt,
                    num_predict=num_predict,
                    temperature=temperature,
                    response_format=response_format,
                    headers=headers,
                    deadline=deadline,
                    effective_timeout=effective_timeout,
                    opener=opener,
                )
            except (ConnectionError, TimeoutError, RuntimeError, ValueError) as primary_exc:
                # Never retry auth (401/403), billing (402), or paid-model policy errors.
                msg = str(primary_exc).lower()
                if (
                    not self.fallback_to_free_router
                    or self.model == OPENROUTER_FREE_ROUTER
                    or "paid ai models" in msg
                    or "authentication" in msg
                    or "quota" in msg
                    or "balance" in msg
                    or (deadline - time.monotonic()) < 3.0
                ):
                    raise
                return self._post_chat(
                    model_id=OPENROUTER_FREE_ROUTER,
                    system_prompt=system_prompt,
                    prompt=prompt,
                    num_predict=num_predict,
                    temperature=temperature,
                    response_format=response_format,
                    headers=headers,
                    deadline=deadline,
                    effective_timeout=effective_timeout,
                    opener=opener,
                )
        finally:
            if acquired:
                with self._state_lock:
                    self._active_requests = max(0, self._active_requests - 1)
                self._semaphore.release()
            else:
                with self._state_lock:
                    self._queued_requests = max(0, self._queued_requests - 1)


class AIClientRouter:
    """Unified provider abstraction selecting zero-cost Cloud AI or local Ollama safely."""

    def __init__(
        self,
        *,
        openrouter_client: OpenRouterClient | None = None,
        ollama_client: OllamaClient | None = None,
    ):
        self.openrouter_client = openrouter_client or OpenRouterClient()
        self.ollama_client = ollama_client or OllamaClient()

    @property
    def provider_name(self) -> str:
        return get_configured_ai_provider()

    @property
    def provider_label(self) -> str:
        provider = self.provider_name
        if provider == "openrouter":
            return "OpenRouter"
        if provider == "ollama":
            return "Ollama"
        return "Human Investigation"

    @property
    def active_client(self):
        provider = self.provider_name
        if provider == "openrouter":
            return self.openrouter_client
        if provider == "ollama":
            return self.ollama_client
        return None

    @property
    def model(self) -> str | None:
        client = self.active_client
        return client.model if client is not None else None

    @property
    def timeout(self) -> int:
        client = self.active_client
        return client.timeout if client is not None else self.ollama_client.timeout

    @property
    def ollama_url(self) -> str:
        return self.ollama_client.ollama_url

    def is_enabled(self) -> bool:
        return self.provider_name != "none"

    def auth_headers(self) -> dict[str, str]:
        client = self.active_client
        if client is None:
            return {}
        return client.auth_headers()

    def open_url(self, request: urllib.request.Request, timeout: float):
        client = self.active_client
        if client is not None and hasattr(client, "open_url"):
            return client.open_url(request, timeout)
        return OllamaClient.open_url(request, timeout)

    def check_status(self, timeout: float = 3.0) -> dict[str, Any]:
        provider = self.provider_name
        if provider == "openrouter":
            return self.openrouter_client.check_status(timeout=timeout)
        if provider == "ollama":
            info = self.ollama_client.check_status(timeout=timeout)
            return {
                "provider": "ollama",
                "mode": "local",
                **info,
                "free_only": True,
                "free_verified": True,
            }
        return {
            "provider": "none",
            "mode": "disabled",
            "enabled": False,
            "reachable": False,
            "model": None,
            "model_available": False,
            "free_only": not allow_paid_ai(),
            "free_verified": False,
            "key_configured": False,
            "reason": "AI generation is disabled for this deployment.",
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
        client = self.active_client
        if client is None:
            raise ConnectionError("AI generation is disabled for this deployment.")
        return client.generate(
            system_prompt=system_prompt,
            prompt=prompt,
            timeout=timeout,
            num_predict=num_predict,
            temperature=temperature,
            response_format=response_format,
            open_fn=open_fn,
        )
