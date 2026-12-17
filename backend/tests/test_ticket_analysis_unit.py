from agents.ticket_analysis_agent import TicketAnalysisAgent


def test_network_problem_classification():
    agent = TicketAnalysisAgent()
    res = agent.analyze_ticket(
        title="Campus Wi-Fi disconnects frequently",
        description="My laptop internet connection drops every few minutes.",
        provided_category="General Support",
    )
    assert res["category"] == "Network Issue"
    assert res["category_corrected"] is True
    assert res["priority"] in {"Low", "Medium", "High", "Critical"}
    assert "wifi" in res["entities"] or "laptop" in res["entities"]


def test_hardware_problem_classification():
    agent = TicketAnalysisAgent()
    res = agent.analyze_ticket(
        title="Laptop overheating and fan noise",
        description="The laptop battery gets very hot and fan runs loudly.",
        provided_category="Hardware Issue",
    )
    assert res["category"] == "Hardware Issue"
    assert res["category_corrected"] is False


def test_account_access_classification():
    agent = TicketAnalysisAgent()
    res = agent.analyze_ticket(
        title="Cannot login after password reset",
        description="My account is locked and password is not accepted.",
        provided_category="Other",
    )
    assert res["category"] == "Account Access"
    assert res["category_corrected"] is True


def test_software_installation_classification():
    agent = TicketAnalysisAgent()
    res = agent.analyze_ticket(
        title="Application installation failed",
        description="The software installer crashes during setup on Windows.",
        provided_category="Software Issue",
    )
    assert res["category"] == "Software Issue"


def test_website_performance_classification():
    agent = TicketAnalysisAgent()
    res = agent.analyze_ticket(
        title="Student portal webpage loading slowly",
        description="The website takes too long to load and gives 504 gateway timeout.",
        provided_category="Website Performance",
    )
    assert res["category"] == "Website Performance"


def test_ambiguous_ticket_preserves_meaningful_category():
    agent = TicketAnalysisAgent()
    res = agent.analyze_ticket(
        title="Need assistance with error",
        description="Something went wrong this morning when I checked it.",
        provided_category="Hardware Issue",
    )
    # Generic single keyword 'error' should NOT override a meaningful user category
    assert res["category"] == "Hardware Issue"
    assert res["category_corrected"] is False


def test_clearly_wrong_user_category_is_corrected():
    agent = TicketAnalysisAgent()
    res = agent.analyze_ticket(
        title="Unable to login to email portal",
        description="Forgot password, reset password link gives access denied and account locked.",
        provided_category="Hardware Issue",
    )
    assert res["category"] == "Account Access"
    assert res["category_corrected"] is True


def test_priority_levels():
    agent = TicketAnalysisAgent()
    crit = agent.analyze_ticket(
        "Campus-wide network outage",
        "All users are offline and business stopped.",
        "Network Issue",
    )
    low = agent.analyze_ticket(
        "How to change email signature",
        "Minor cosmetic question when convenient.",
        "General Support",
    )
    assert crit["priority"] == "Critical"
    assert low["priority"] == "Low"
