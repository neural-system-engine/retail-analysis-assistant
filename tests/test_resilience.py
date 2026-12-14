import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from google.api_core.exceptions import ServiceUnavailable

from retail_agent.agent import Agent
from retail_agent.fixture import FixtureRunner
from retail_agent.models import QuerySpec, User
from retail_agent.planner import GeminiPlanner, MockPlanner
from retail_agent.store import Store
from retail_agent.telemetry import EventLogger


AS_OF = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


class FakeInteractions:
    def __init__(self, output=None, error=None):
        self.output = output
        self.error = error
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(output_text=self.output)


class FlakyRunner:
    def __init__(self):
        self.calls = 0

    def execute_query(self, query):
        self.calls += 1
        if self.calls == 1:
            raise ServiceUnavailable("temporary")
        return FixtureRunner().execute_query(query)


class ResilienceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.store = Store(self.folder / "app.sqlite")
        self.user = User("ops_men", ("Men",))

    def tearDown(self):
        self.temp.cleanup()

    def test_gemini_adapter_parses_typed_plan_without_executing_sql(self):
        interactions = FakeInteractions(json.dumps({
            "kind": "analysis", "queries": [{"metric": "revenue", "dimension": "month",
                                            "start": "2026-01-01", "end": "2026-04-01"}]
        }))
        planner = GeminiPlanner("fake-key", "gemini-3.8-flash",
                                client=SimpleNamespace(interactions=interactions))
        plan = planner.plan("Monthly revenue in Q1 2026")
        self.assertEqual(plan.queries[0], QuerySpec("revenue", "month", "2026-01-01", "2026-04-01"))
        self.assertEqual(interactions.calls[0]["response_format"]["mime_type"], "application/json")

    def test_gemini_403_is_actionable_and_session_survives(self):
        interactions = FakeInteractions(error=RuntimeError("403 permission_denied"))
        planner = GeminiPlanner("fake-key", "gemini-3.8-flash",
                                client=SimpleNamespace(interactions=interactions))
        agent = Agent(planner, FixtureRunner(), self.store, now=lambda: AS_OF)
        answer = agent.ask(self.user, "s1", "Revenue in Q1 2026?")
        self.assertIn("Switch to mock mode", answer)

    def test_transient_query_error_retries_once_and_logs_no_prompt(self):
        runner = FlakyRunner()
        log_path = self.folder / "events.jsonl"
        agent = Agent(MockPlanner(), runner, self.store, now=lambda: AS_OF,
                      logger=EventLogger(log_path))
        answer = agent.ask(self.user, "s1", "Revenue in Q1 2026 for Client SecretXYZ?")
        self.assertIn("$150.00", answer)
        self.assertEqual(runner.calls, 2)
        log_text = log_path.read_text(encoding="utf-8")
        self.assertIn("query_retry", log_text)
        self.assertNotIn("SecretXYZ", log_text)
        self.assertNotIn("Revenue in Q1", log_text)


if __name__ == "__main__":
    unittest.main()
