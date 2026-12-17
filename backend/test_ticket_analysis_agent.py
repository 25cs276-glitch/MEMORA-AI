
from agents.ticket_analysis_agent import TicketAnalysisAgent

agent = TicketAnalysisAgent()

result = agent.analyze_ticket(
    title="Website is loading very slowly",
    description="The website takes too long to load and frequently freezes.",
    provided_category=None
)

print("\nTICKET ANALYSIS RESULT")
print("----------------------")

for key, value in result.items():
    print(f"{key}: {value}")
