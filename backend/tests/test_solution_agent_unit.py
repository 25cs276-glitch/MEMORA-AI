from agents.solution_agent import SolutionAgent


def test_reuses_existing_verified_memory():
    agent = SolutionAgent()

    class MockMemory:
        solution = "1. Reset network adapter.\n2. Escalate to IT helpdesk if needed."

    res = agent.generate_solution(
        title="Wi-Fi broken",
        description="Wi-Fi disconnects",
        category="Network Issue",
        retrieved_memory=MockMemory(),
    )
    assert res["source"] == "Collective Memory"
    assert res["memory_used"] is True
    assert res["requires_investigation"] is False
    assert res["generated"] is False


def test_ollama_generation_valid_structure(monkeypatch):
    agent = SolutionAgent()
    valid_response = (
        "Problem:\nWi-Fi keeps dropping.\n\n"
        "Recommended Steps:\n"
        "1. Forget and rejoin the campus Wi-Fi network.\n"
        "2. Run Windows Network Troubleshooter.\n"
        "3. Update the wireless driver if available.\n\n"
        "Escalation:\nContact campus IT helpdesk if disconnects persist."
    )
    monkeypatch.setattr(agent, "call_ollama", lambda *_args, **_kwargs: valid_response)

    res = agent.generate_solution(
        title="Wi-Fi disconnects",
        description="Connection drops in library.",
        category="Network Issue",
        retrieved_memory=None,
    )
    assert res["source"] == "Ollama"
    assert res["generated"] is True
    assert res["requires_investigation"] is True
    assert res["validation"]["valid"] is True


def test_ollama_unavailable_returns_fallback(monkeypatch):
    agent = SolutionAgent()

    def raise_conn(*_args, **_kwargs):
        raise ConnectionError("Ollama unreachable")

    monkeypatch.setattr(agent, "call_ollama", raise_conn)
    res = agent.generate_solution(
        title="Printer jammed",
        description="Printer error",
        category="Hardware Issue",
        retrieved_memory=None,
    )
    assert res["source"] == "Human Investigation"
    assert res["generation_method"] == "fallback"
    assert res["requires_investigation"] is True


def test_ollama_timeout_returns_fallback(monkeypatch):
    agent = SolutionAgent()

    def raise_timeout(*_args, **_kwargs):
        raise TimeoutError("Timed out")

    monkeypatch.setattr(agent, "call_ollama", raise_timeout)
    res = agent.generate_solution(
        title="Slow portal",
        description="Website times out",
        category="Website Performance",
        retrieved_memory=None,
    )
    assert res["source"] == "Human Investigation"
    assert res["generation_method"] == "fallback"


def test_invalid_dangerous_or_repeated_response_fails_validation(monkeypatch):
    agent = SolutionAgent()
    bad_response = (
        "1. Restart the router immediately.\n"
        "2. Disable antivirus and firewall to test.\n"
        "Escalate to IT support if needed."
    )
    monkeypatch.setattr(agent, "call_ollama", lambda *_args, **_kwargs: bad_response)

    res = agent.generate_solution(
        title="No internet",
        description="I already restarted the router twice.",
        category="Network Issue",
        retrieved_memory=None,
    )
    assert res["source"] == "Human Investigation"
    assert res["generation_method"] == "validation_failed"
    assert res["validation"]["valid"] is False
    assert any("antivirus" in issue.lower() for issue in res["validation"]["issues"])
