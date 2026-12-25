"""Tests for zero-cost OpenRouter Cloud AI integration, provider routing, privacy redaction, and safe fallbacks."""

import io
import json
from types import SimpleNamespace
import urllib.error

import pytest

from agents.cloud_ai_client import (
    AIClientRouter,
    OpenRouterClient,
    get_configured_ai_provider,
    is_free_model_id,
)
from agents.memory_retrieval_agent import MemoryRetrievalAgent
from agents.orchestrator import MEMORAOrchestrator
from agents.solution_agent import SolutionAgent
from agents.ticket_analysis_agent import TicketAnalysisAgent
from agents.verification_agent import VerificationAgent
from models import CollectiveMemory


class _DummyResp:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self, *_args):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def _http_err(code: int, url: str = "https://openrouter.ai/api/v1/chat/completions"):
    return urllib.error.HTTPError(url, code, f"HTTP {code}", hdrs=None, fp=io.BytesIO(b"{}"))


def test_free_only_guardrail_blocks_paid_models(monkeypatch):
    monkeypatch.setenv("MEMORA_ALLOW_PAID_AI", "false")
    monkeypatch.setenv("MEMORA_CLOUD_AI_ENABLED", "true")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-test-key-123456")

    assert is_free_model_id("google/gemma-4-26b-a4b-it:free") is True
    assert is_free_model_id("openrouter/free") is True
    assert is_free_model_id("openai/gpt-4o") is False

    paid_client = OpenRouterClient(model="openai/gpt-4o")
    with pytest.raises(ValueError, match="Paid AI models are blocked"):
        paid_client.generate(
            system_prompt="Help",
            prompt="Printer broken",
            open_fn=lambda *_a, **_kw: pytest.fail("Should never call network for paid model"),
        )


def test_provider_routing_and_laptop_independence(monkeypatch):
    monkeypatch.setenv("MEMORA_AI_PROVIDER", "openrouter")
    monkeypatch.setenv("MEMORA_CLOUD_AI_ENABLED", "true")
    monkeypatch.setenv("MEMORA_OLLAMA_ENABLED", "false")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-secret-token")

    assert get_configured_ai_provider() == "openrouter"
    router = AIClientRouter()
    assert router.provider_name == "openrouter"
    assert router.is_enabled() is True

    monkeypatch.setenv("MEMORA_AI_PROVIDER", "none")
    assert get_configured_ai_provider() == "none"
    with pytest.raises(ConnectionError, match="disabled"):
        router.generate(system_prompt="s", prompt="p")


def test_openrouter_rejects_cleartext_http_url(monkeypatch):
    monkeypatch.setenv("MEMORA_CLOUD_AI_ENABLED", "true")
    monkeypatch.setenv("MEMORA_ALLOW_PAID_AI", "false")
    client = OpenRouterClient(
        api_key="or-secret-value-999",
        api_url="http://openrouter.ai/api/v1/chat/completions",
    )
    with pytest.raises(ConnectionError, match="HTTPS"):
        client.generate(system_prompt="sys", prompt="usr")


def test_openrouter_status_verifies_zero_pricing_without_leaking_key(monkeypatch):
    monkeypatch.setenv("MEMORA_CLOUD_AI_ENABLED", "true")
    monkeypatch.setenv("MEMORA_ALLOW_PAID_AI", "false")
    secret = "or-super-secret-value-do-not-leak"
    client = OpenRouterClient(api_key=secret, model="google/gemma-4-26b-a4b-it:free")

    def fake_models_open(_req, _timeout):
        return _DummyResp({
            "data": [
                {
                    "id": "google/gemma-4-26b-a4b-it:free",
                    "pricing": {"prompt": "0", "completion": "0"},
                }
            ]
        })

    status = client.check_status(open_fn=fake_models_open)
    assert status["provider"] == "openrouter"
    assert status["enabled"] is True
    assert status["reachable"] is True
    assert status["model_available"] is True
    assert status["free_only"] is True
    assert status["free_verified"] is True
    assert secret not in json.dumps(status)

    missing_key_status = OpenRouterClient(api_key="").check_status(open_fn=fake_models_open)
    assert missing_key_status["reachable"] is False
    assert missing_key_status["key_configured"] is False


@pytest.mark.parametrize(
    ("code", "expected_msg"),
    [
        (401, "authentication failed"),
        (403, "authentication failed"),
        (402, "paid models are disabled"),
        (429, "rate limit exceeded"),
        (503, "HTTP 503"),
    ],
)
def test_openrouter_error_codes_never_leak_key_or_switch_to_paid(monkeypatch, code, expected_msg):
    monkeypatch.setenv("MEMORA_CLOUD_AI_ENABLED", "true")
    monkeypatch.setenv("MEMORA_ALLOW_PAID_AI", "false")
    secret = "or-key-never-leak-xyz"
    models_attempted = []

    def fake_open(req, _timeout):
        body = json.loads(req.data.decode("utf-8"))
        models_attempted.append(body["model"])
        raise _http_err(code)

    client = OpenRouterClient(
        api_key=secret,
        model="google/gemma-4-26b-a4b-it:free",
        max_retries=0,
        fallback_to_free_router=True,
    )
    with pytest.raises(Exception) as exc_info:
        client.generate(system_prompt="s", prompt="p", open_fn=fake_open)

    assert expected_msg in str(exc_info.value)
    assert secret not in str(exc_info.value)
    assert all(is_free_model_id(m) for m in models_attempted)
    if code in {401, 402, 403}:
        assert models_attempted == ["google/gemma-4-26b-a4b-it:free"]


def test_openrouter_timeout_invalid_json_and_empty_reply_fall_back(monkeypatch):
    monkeypatch.setenv("MEMORA_CLOUD_AI_ENABLED", "true")
    monkeypatch.setenv("MEMORA_ALLOW_PAID_AI", "false")

    class RawResp:
        def __init__(self, raw: bytes):
            self._raw = raw
        def read(self, *_):
            return self._raw
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False

    for bad in (b"not-json", b'{"choices":[{"message":{"content":""}}]}'):
        client = OpenRouterClient(
            api_key="or-test",
            model="openrouter/free",
            max_retries=0,
            fallback_to_free_router=False,
        )
        agent = SolutionAgent(ollama_client=client)
        monkeypatch.setattr(agent, "open_url", lambda *_a, _b=bad, **_k: RawResp(_b))
        res = agent.generate_solution("VPN error", "VPN drops on Windows", "Network Issue")
        assert res["generated"] is False
        assert res["source"] == "Human Investigation"
        assert res["generation_method"] == "fallback"

    def raise_timeout(*_a, **_k):
        raise TimeoutError("timed out")

    client2 = OpenRouterClient(api_key="or-test", model="openrouter/free", max_retries=0)
    agent2 = SolutionAgent(ollama_client=client2)
    monkeypatch.setattr(agent2, "open_url", raise_timeout)
    res2 = agent2.generate_solution("VPN error", "VPN drops", "Network Issue")
    assert res2["generated"] is False
    assert res2["source"] == "Human Investigation"


def test_orchestrator_openrouter_redacts_pii_generates_and_requires_review(db_session, monkeypatch):
    monkeypatch.setenv("MEMORA_AI_PROVIDER", "openrouter")
    monkeypatch.setenv("MEMORA_CLOUD_AI_ENABLED", "true")
    monkeypatch.setenv("MEMORA_ALLOW_PAID_AI", "false")
    monkeypatch.setenv("MEMORA_AI_ANALYSIS_ENABLED", "true")

    sent_prompts = []

    def fake_open(req, _timeout):
        payload = json.loads(req.data.decode("utf-8"))
        sent_prompts.append(payload)
        assert is_free_model_id(payload["model"])
        user_msg = payload["messages"][1]["content"]
        if payload.get("response_format", {}).get("type") == "json_object":
            return _DummyResp({
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "category": "Hardware Issue",
                            "priority": "High",
                            "entities": ["monitor", "hdmi"],
                            "symptoms": ["flickers"],
                            "reason": "External display disconnects via USB-C dock.",
                        })
                    }
                }]
            })
        assert "alice@college.edu" not in user_msg
        assert "555-234-5678" not in user_msg
        assert "SecretPass99" not in user_msg
        assert "[REDACTED_EMAIL]" in user_msg
        return _DummyResp({
            "choices": [{
                "message": {
                    "content": (
                        "Problem:\nExternal HDMI display flickers on USB-C dock.\n\n"
                        "Recommended Steps:\n"
                        "1. Test a different certified HDMI or USB-C cable.\n"
                        "2. Set refresh rate to 60Hz temporarily and update dock firmware.\n\n"
                        "Escalation:\nContact IT Hardware Support if flickering persists."
                    )
                }
            }]
        })

    monkeypatch.setattr(OpenRouterClient, "open_url", staticmethod(fake_open))
    router = AIClientRouter(openrouter_client=OpenRouterClient(api_key="or-test-key-000"))

    orchestrator = MEMORAOrchestrator(
        ticket_analysis_agent=TicketAnalysisAgent(ollama_client=router),
        memory_retrieval_agent=MemoryRetrievalAgent(lambda _: None, lambda *_: 0.0),
        solution_agent=SolutionAgent(ollama_client=router),
        verification_agent=VerificationAgent(),
        meko_client=SimpleNamespace(settings=SimpleNamespace(configured=False)),
    )

    out = orchestrator.process_ticket(
        title="Monitor flickers for alice@college.edu",
        description="Phone 555-234-5678, password=SecretPass99. External monitor flickers after sleep.",
        category="General Support",
        db=db_session,
    )
    assert out["ticket_analysis"]["analysis_method"] == "cloud_ai_assisted"
    assert out["ticket_analysis"]["category"] == "Hardware Issue"
    assert out["solution_source"] == "OpenRouter"
    assert out["generation_method"] == "openrouter"
    assert out["solution_details"]["generated"] is True
    assert out["verification"]["verified"] is False
    assert out["verification"]["decision"] == "needs_human_review"
    assert len(sent_prompts) == 2

    # Memory-first invariant: once a verified memory exists, exact repeat reuses memory without calling OpenRouter!
    db_session.add(
        CollectiveMemory(
            title="Monitor flickers for [REDACTED_EMAIL]",
            problem_pattern="Phone [REDACTED_PHONE], password=[REDACTED_SECRET]. External monitor flickers after sleep.",
            category="Hardware Issue",
            solution="1. Replace HDMI cable.\n2. Escalate to IT.",
            confidence=95,
            verified=True,
        )
    )
    db_session.commit()

    def fail_if_called(*_a, **_k):
        pytest.fail("Cloud AI should not be called when verified memory matches!")

    monkeypatch.delenv("MEMORA_AI_ANALYSIS_ENABLED", raising=False)
    monkeypatch.setattr(OpenRouterClient, "open_url", staticmethod(fail_if_called))
    reused = orchestrator.process_ticket(
        title="Monitor flickers for alice@college.edu",
        description="Phone 555-234-5678, password=SecretPass99. External monitor flickers after sleep.",
        category="Hardware Issue",
        db=db_session,
    )
    assert reused["memory_found"] is True
    assert reused["solution_source"] == "Collective Memory"
    assert reused["verification"]["verified"] is True


def test_openrouter_developer_instruction_retry_and_empty_content_fallback(monkeypatch):
    monkeypatch.setenv("MEMORA_CLOUD_AI_ENABLED", "true")
    monkeypatch.setenv("MEMORA_ALLOW_PAID_AI", "false")
    seen = []

    def dev_instruction_then_ok(req, _timeout):
        payload = json.loads(req.data.decode("utf-8"))
        seen.append(payload)
        if len(seen) == 1:
            raise urllib.error.HTTPError(
                req.full_url,
                400,
                "Bad Request",
                hdrs=None,
                fp=io.BytesIO(b'{"error":{"message":"Developer instruction is not enabled"}}'),
            )
        return _DummyResp({"choices": [{"message": {"content": "1. Merged prompt succeeded."}}]})

    client = OpenRouterClient(
        api_key="or-test",
        model="google/gemma-4-26b-a4b-it:free",
        fallback_to_free_router=False,
    )
    reply = client.generate(system_prompt="SYS", prompt="USR", open_fn=dev_instruction_then_ok)
    assert reply == "1. Merged prompt succeeded."
    assert len(seen) == 2
    assert len(seen[1]["messages"]) == 1
    assert seen[1]["messages"][0]["role"] == "user"
    assert seen[0]["max_tokens"] >= 1400

    # Empty response on primary free model falls back cleanly to $0 openrouter/free
    calls = []

    def empty_then_router(req, _timeout):
        payload = json.loads(req.data.decode("utf-8"))
        calls.append(payload["model"])
        if payload["model"] != "openrouter/free":
            return _DummyResp({"choices": [{"message": {"content": ""}}]})
        return _DummyResp({"choices": [{"message": {"content": "1. Free router step.\n2. Escalate."}}]})

    client2 = OpenRouterClient(
        api_key="or-test",
        model="google/gemma-4-26b-a4b-it:free",
        fallback_to_free_router=True,
    )
    assert "Free router step" in client2.generate(system_prompt="S", prompt="P", open_fn=empty_then_router)
    assert calls == ["google/gemma-4-26b-a4b-it:free", "openrouter/free"]
