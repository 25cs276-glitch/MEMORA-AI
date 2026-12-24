"""Ollama integration tests: proxy security, concurrency/queueing, retries, analysis, and live inference."""

import json
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from ollama_proxy import make_server  # noqa: E402

from agents.ollama_client import OllamaClient  # noqa: E402
from agents.solution_agent import SolutionAgent  # noqa: E402
from agents.ticket_analysis_agent import TicketAnalysisAgent  # noqa: E402

TOKEN = "t" * 40
GOOD_SOLUTION = (
    "Problem:\nVPN client fails to connect.\n\n"
    "Recommended Steps:\n"
    "1. Reconnect the VPN client and confirm MFA prompt.\n"
    "2. Switch from UDP to TCP fallback in preferences.\n\n"
    "Escalation:\nContact IT network support if the error persists."
)


def serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}"


@pytest.fixture
def stack():
    state = {
        "body": json.dumps({"response": GOOD_SOLUTION}).encode(),
        "models": [{"name": "qwen2.5:3b"}],
        "delay": 0.0,
        "fail_first": 0,
        "calls": 0,
    }

    class Fake(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/api/tags":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"models": state["models"]}).encode())
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            state["calls"] += 1
            self.rfile.read(int(self.headers["Content-Length"]))
            if state["delay"] > 0:
                time.sleep(state["delay"])
            if state["calls"] <= state["fail_first"]:
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b'{"error":"temporary overload"}')
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(state["body"])

        def log_message(self, *a):
            pass

    fake = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    proxy = make_server(TOKEN, upstream=serve(fake), port=0, max_concurrency=1, max_queue=2, queue_timeout=2.0)
    yield serve(proxy), state, fake
    proxy.shutdown()
    proxy.server_close()
    fake.shutdown()
    fake.server_close()


def _solution_run(url, monkeypatch, token=TOKEN, **client_kwargs):
    monkeypatch.setenv("OLLAMA_AUTH_TOKEN", token)
    monkeypatch.setenv("MEMORA_OLLAMA_ENABLED", "true")
    client = OllamaClient(ollama_url=url + "/api/generate", timeout=10, **client_kwargs)
    return SolutionAgent(ollama_client=client).generate_solution(
        "VPN fails", "Cannot connect", "Network Issue"
    )


def test_success_still_needs_review(stack, monkeypatch):
    result = _solution_run(stack[0], monkeypatch)
    assert result["generated"] is True
    assert result["requires_investigation"] is True


def test_model_availability_check_reports_present_and_missing_models(stack, monkeypatch):
    url, state, _ = stack
    monkeypatch.setenv("OLLAMA_AUTH_TOKEN", TOKEN)
    monkeypatch.setenv("MEMORA_OLLAMA_ENABLED", "true")
    client = OllamaClient(ollama_url=url + "/api/generate", model="qwen2.5:3b")
    status = client.check_status()
    assert status["reachable"] is True
    assert status["model_available"] is True
    assert "qwen2.5:3b" in status["available_models"]

    state["models"] = [{"name": "other-model:7b"}]
    missing = client.check_status()
    assert missing["reachable"] is True
    assert missing["model_available"] is False


@pytest.mark.parametrize("body", [b"not json", b"{}", b'{"response": ""}', b'{"response": 5}', b"[]"])
def test_invalid_replies_fall_back(stack, monkeypatch, body):
    stack[1]["body"] = body
    assert _solution_run(stack[0], monkeypatch, max_retries=0)["generation_method"] == "fallback"


@pytest.mark.parametrize("case", ["wrong_token", "refused", "insecure", "upstream_down"])
def test_connection_failures_hide_url_and_token(stack, monkeypatch, case):
    url, _, fake = stack
    if case == "upstream_down":
        fake.shutdown()
        fake.server_close()
    target = {"refused": "http://127.0.0.1:1", "insecure": "http://secret.example"}.get(case, url)
    result = _solution_run(target, monkeypatch, "w" * 40 if case == "wrong_token" else TOKEN, max_retries=0)
    assert result["generation_method"] == "fallback"
    text = json.dumps(result)
    assert "http" not in text and TOKEN not in text


def test_timeout_falls_back(monkeypatch):
    def slow(*a, **k):
        raise TimeoutError

    monkeypatch.setattr(SolutionAgent, "open_url", slow)
    assert _solution_run("https://laptop.example", monkeypatch, max_retries=0)["error"] == "TimeoutError"


def test_transient_retry_recovers_within_deadline(stack, monkeypatch):
    _, state, _ = stack
    # Upstream returns 503 -> proxy converts to 502; OllamaClient retries once cleanly.
    state["fail_first"] = 1
    result = _solution_run(stack[0], monkeypatch, max_retries=1)
    assert result["generated"] is True
    assert state["calls"] == 2


def test_concurrency_queue_limit_enforced(monkeypatch):
    monkeypatch.setenv("MEMORA_OLLAMA_ENABLED", "true")
    monkeypatch.delenv("OLLAMA_AUTH_TOKEN", raising=False)
    entered = threading.Event()
    release = threading.Event()

    class SlowResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, *_args):
            entered.set()
            release.wait(timeout=5)
            return json.dumps({"response": GOOD_SOLUTION}).encode()

    client = OllamaClient(
        ollama_url="http://127.0.0.1:11434/api/generate",
        timeout=5,
        max_concurrency=1,
        max_queue=1,
        queue_timeout=0.3,
        max_retries=0,
    )
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            f1 = pool.submit(client.generate, system_prompt="s", prompt="p1", open_fn=lambda *a: SlowResp())
            assert entered.wait(timeout=2)
            f2 = pool.submit(client.generate, system_prompt="s", prompt="p2", open_fn=lambda *a: SlowResp())
            time.sleep(0.05)
            f3 = pool.submit(client.generate, system_prompt="s", prompt="p3", open_fn=lambda *a: SlowResp())
            with pytest.raises(TimeoutError):
                f2.result(timeout=3)
            with pytest.raises(TimeoutError):
                f3.result(timeout=3)
            release.set()
            assert f1.result(timeout=3) == GOOD_SOLUTION
    finally:
        release.set()


def test_ticket_analysis_with_ollama_validates_json_and_falls_back(stack, monkeypatch):
    url, state, _ = stack
    monkeypatch.setenv("OLLAMA_AUTH_TOKEN", TOKEN)
    monkeypatch.setenv("MEMORA_OLLAMA_ENABLED", "true")
    monkeypatch.setenv("MEMORA_OLLAMA_ANALYSIS_ENABLED", "true")
    client = OllamaClient(ollama_url=url + "/api/generate", timeout=5, max_retries=0)
    analyzer = TicketAnalysisAgent(ollama_client=client, use_ollama=True)

    state["body"] = json.dumps({
        "response": json.dumps({
            "category": "Network Issue",
            "priority": "High",
            "entities": ["vpn", "router"],
            "symptoms": ["disconnects"],
            "reason": "Off-campus VPN tunnel keeps dropping.",
        })
    }).encode()
    res = analyzer.analyze_ticket(
        "Tunnel drops at home",
        "Remote tunnel keeps dropping after 2 minutes.",
        provided_category="General Support",
    )
    assert res["ollama_used"] is True
    assert res["analysis_method"] == "ollama_assisted"
    assert res["category"] == "Network Issue"
    assert res["priority"] == "High"

    # Malformed JSON or invalid category must safely fall back to rules
    state["body"] = json.dumps({"response": '{"category": "HackedCategory", "priority": "Ultra"}'}).encode()
    fallback = analyzer.analyze_ticket(
        "Campus Wi-Fi disconnects",
        "Laptop internet drops frequently.",
        provided_category="General Support",
    )
    assert fallback["ollama_used"] is False
    assert fallback["analysis_method"] == "rules_fallback"
    assert fallback["category"] == "Network Issue"


@pytest.mark.parametrize("path,data,token,status", [
    ("/api/generate", b"{}", "", 401),
    ("/api/pull", b"{}", TOKEN, 404),
    ("/api/generate", b'{"model":"other","prompt":"x"}', TOKEN, 400),
    ("/api/generate", b"x" * 40000, TOKEN, 413),
])
def test_proxy_restrictions(stack, path, data, token, status):
    request = urllib.request.Request(
        stack[0] + path,
        data=data,
        headers={"Authorization": f"Bearer {token}"},
    )
    with pytest.raises((urllib.error.HTTPError, ConnectionError, urllib.error.URLError)) as error:
        urllib.request.urlopen(request, timeout=5)
    if isinstance(error.value, urllib.error.HTTPError):
        assert error.value.code == status
    else:
        assert status == 413


def test_weak_token_rejected():
    with pytest.raises(ValueError):
        make_server("short", port=0)


def test_live_ollama_status_analysis_and_generation_if_running(monkeypatch):
    monkeypatch.delenv("OLLAMA_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("MEMORA_OLLAMA_ENABLED", "true")
    monkeypatch.setenv("MEMORA_OLLAMA_ANALYSIS_ENABLED", "true")
    client = OllamaClient(timeout=60)
    status = client.check_status(timeout=2.0)
    if not status["reachable"] or not status["model_available"]:
        pytest.skip("Local Ollama or qwen2.5:3b is not running in this environment.")

    analyzer = TicketAnalysisAgent(ollama_client=client, use_ollama=True, analysis_timeout=30)
    analysis = analyzer.analyze_ticket(
        "Classroom HDMI projector displays no signal",
        "Connected laptop via HDMI in Room 204 and projector shows no signal.",
        provided_category="General Support",
    )
    assert analysis["category"] in TicketAnalysisAgent.CANONICAL_CATEGORIES
    assert analysis["priority"] in TicketAnalysisAgent.VALID_PRIORITIES

    solver = SolutionAgent(ollama_client=client)
    sol = solver.generate_solution(
        "Classroom HDMI projector displays no signal",
        "Connected laptop via HDMI in Room 204; I already restarted the laptop.",
        analysis["category"],
    )
    assert sol["generated"] is True
    assert sol["source"] == "Ollama"
    assert sol["requires_investigation"] is True
    assert sol["validation"]["valid"] is True
