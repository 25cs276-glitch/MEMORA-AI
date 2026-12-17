
from agents.ticket_analysis_agent import TicketAnalysisAgent


agent = TicketAnalysisAgent()

test_cases = [
    {
        "name": "Account Access",
        "title": "Unable to login",
        "description": "My password is not accepted and account is locked.",
        "category": "Account Access",
        "expected": "Account Access"
    },
    {
        "name": "Hardware Issue",
        "title": "Laptop overheating",
        "description": "Laptop fan makes noise and battery gets hot.",
        "category": "Hardware Issue",
        "expected": "Hardware Issue"
    },
    {
        "name": "Network Issue",
        "title": "WiFi disconnects",
        "description": "Internet connection drops frequently.",
        "category": "Network Issue",
        "expected": "Network Issue"
    },
    {
        "name": "Software Issue",
        "title": "Application installation failed",
        "description": "The software installer crashes during setup.",
        "category": "Software Issue",
        "expected": "Software Issue"
    },
    {
        "name": "Website Performance",
        "title": "Website loading slowly",
        "description": "Webpage takes too long to load.",
        "category": "Website Performance",
        "expected": "Website Performance"
    },
    {
        "name": "General Support",
        "title": "Need technical assistance",
        "description": "I need help with an unknown technical problem.",
        "category": "Other",
        "expected": "General Support"
    }
]

passed = 0
failed = 0

print("\nMEMORA AI - TICKET ANALYSIS TESTS")
print("-" * 45)

for test in test_cases:

    result = agent.analyze_ticket(
        title=test["title"],
        description=test["description"],
        provided_category=test["category"]
    )

    actual = result["category"]

    if actual == test["expected"]:
        print(f"PASS: {test['name']}")
        passed += 1
    else:
        print(f"FAIL: {test['name']}")
        print(f"Expected: {test['expected']}")
        print(f"Actual: {actual}")
        failed += 1

print("-" * 45)
print(f"Passed: {passed}")
print(f"Failed: {failed}")
print(f"Total: {len(test_cases)}")
