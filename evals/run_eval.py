"""Small deterministic offline ranking evaluation; no API key required."""
import json
from pathlib import Path

from opportunity_agent.db import init_db, log_evaluation
from opportunity_agent.matching.ranker import rank
from opportunity_agent.models import Opportunity, ResumeProfile

cases = [json.loads(x) for x in Path(__file__).with_name("golden_cases.jsonl").read_text().splitlines() if x.strip()]
correct = 0
for case in cases:
    profile = ResumeProfile(**case["profile"])
    opportunity = Opportunity(id=1, company="Evaluation", url="https://example.com/eval", **case["opportunity"])
    result = rank(profile, opportunity)
    predicted = result.score >= 0.25
    correct += predicted == case["expected_relevant"]
    print(f"{case['case']}: score={result.score:.3f}, predicted={predicted}, expected={case['expected_relevant']}")
accuracy = correct / max(1, len(cases))
print(f"binary_accuracy={accuracy:.3f} ({correct}/{len(cases)})")
try:
    init_db(); log_evaluation("golden_cases", "binary_accuracy", accuracy, {"cases": len(cases)})
except Exception as exc:  # noqa: BLE001 - metric persistence is best-effort
    print(f"metric persistence skipped: {exc}")
if accuracy < 0.8:
    raise SystemExit("Evaluation threshold failed")
