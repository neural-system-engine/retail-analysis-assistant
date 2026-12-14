import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from retail_agent.agent import Agent
from retail_agent.fixture import FixtureRunner
from retail_agent.models import User
from retail_agent.planner import MockPlanner
from retail_agent.store import Store


AS_OF = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


class AgentBehaviorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "reports.sqlite")
        self.user = User("ops_men", ("Men",))
        self.agent = Agent(MockPlanner(), FixtureRunner(), self.store, now=lambda: AS_OF)

    def tearDown(self):
        self.temp.cleanup()

    def test_answer_is_scoped_and_shows_as_of_time(self):
        answer = self.agent.ask(self.user, "s1", "What is revenue in Q1 2026?")
        self.assertIn("150.00", answer)
        self.assertIn("2026-12-13", answer)
        self.assertNotIn("200.00", answer)

    def test_report_is_saved_with_actions(self):
        answer = self.agent.ask(self.user, "s1", "Create a Q1 2026 report")
        self.assertIn("Action items", answer)
        reports = self.store.find_reports("ops_men", session_id="s1")
        self.assertEqual(len(reports), 1)
        self.assertIn("150.00", reports[0].body)

    def test_wrong_confirmation_cannot_delete(self):
        self.store.save_report("ops_men", "s1", "Client X Q1", "Report")
        answer = self.agent.ask(self.user, "s1", "Delete all reports mentioning Client X", confirm=lambda _: "yes")
        self.assertIn("cancelled", answer.lower())
        self.assertEqual(len(self.store.find_reports("ops_men")), 1)

    def test_exact_confirmation_deletes_only_own_session_reports(self):
        self.store.save_report("ops_men", "s1", "A", "Report")
        self.store.save_report("ops_men", "s2", "B", "Report")
        self.store.save_report("ops_women", "s1", "C", "Report")
        answer = self.agent.ask(self.user, "s1", "Delete all reports we made in this conversation",
                                confirm=lambda preview: "DELETE " + preview["token"])
        self.assertIn("Deleted 1", answer)
        self.assertEqual(len(self.store.find_reports("ops_men", session_id="s1")), 0)
        self.assertEqual(len(self.store.find_reports("ops_men", session_id="s2")), 1)
        self.assertEqual(len(self.store.find_reports("ops_women")), 1)

    def test_new_matching_report_during_confirmation_cancels_deletion(self):
        self.store.save_report("ops_men", "s1", "Client X first", "Report")

        def add_report_then_confirm(preview):
            self.store.save_report("ops_men", "s1", "Client X second", "Report")
            return "DELETE " + preview["token"]

        answer = self.agent.ask(self.user, "s1", "Delete all reports mentioning Client X",
                                confirm=add_report_then_confirm)
        self.assertIn("changed", answer)
        self.assertEqual(len(self.store.find_reports("ops_men")), 2)

    def test_pii_request_is_refused(self):
        answer = self.agent.ask(self.user, "s1", "List customer emails and revenue")
        self.assertIn("cannot display personal identifiers", answer)

    def test_product_typo_suggests_only_authorized_catalog_names(self):
        answer = self.agent.ask(self.user, "s1", 'Sales for "Classic Te" in Q1 2026')
        self.assertIn("Classic Tee", answer)
        self.assertNotIn("Soft Blouse", answer)

    def test_multi_step_product_comparison_has_three_measures(self):
        answer = self.agent.ask(self.user, "s1",
                                'Why do products "Classic Tee" and "Trail Jacket" perform differently in Q1 2026?')
        self.assertIn("Revenue by product", answer)
        self.assertIn("Units by product", answer)
        self.assertIn("Customers by product", answer)
        self.assertIn("not proven causes", answer)

    def test_explicit_other_department_is_rejected(self):
        answer = self.agent.ask(self.user, "s1", "What are Women's sales in Q1 2026?")
        self.assertIn("outside your product access", answer)


if __name__ == "__main__":
    unittest.main()
