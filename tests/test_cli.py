import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from retail_agent.agent import Agent
from retail_agent.cli import run_chat
from retail_agent.fixture import FixtureRunner
from retail_agent.planner import MockPlanner
from retail_agent.store import Store


class CliTests(unittest.TestCase):
    def test_offline_chat_logs_in_and_answers(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "app.sqlite")
            store.seed_demo_user("ops_men", "secret", "Men")
            agent = Agent(MockPlanner(), FixtureRunner(), store,
                          now=lambda: datetime(2026, 12, 13, tzinfo=timezone.utc))
            inputs = iter(("ops_men", "What is revenue in Q1 2026?", "/exit"))
            outputs = []
            run_chat(store, agent, input_fn=lambda _: next(inputs),
                     password_fn=lambda _: "secret", output_fn=outputs.append)
            self.assertTrue(any("$150.00" in line for line in outputs))
            self.assertTrue(any("fixture" in line.lower() for line in outputs))


if __name__ == "__main__":
    unittest.main()
