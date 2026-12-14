import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from retail_agent.models import QuerySpec
from retail_agent.planner import MockPlanner
from retail_agent.sql import QueryRejected, compile_query
from retail_agent.store import Store
from retail_agent.fixture import FixtureRunner


AS_OF = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


class QuerySafetyTests(unittest.TestCase):
    def test_compiled_sales_query_scopes_department_status_and_time(self):
        query = compile_query(
            QuerySpec(metric="revenue", dimension="state", start="2026-01-01", end="2026-04-01", states=("CA", "NY")),
            allowed_departments=("Men",),
            as_of=AS_OF,
        )
        self.assertIn("p.department IN UNNEST(@allowed_departments)", query.sql)
        self.assertIn("oi.status = 'Complete'", query.sql)
        self.assertIn("oi.created_at <= @as_of", query.sql)
        self.assertIn("u.state IN UNNEST(@states)", query.sql)
        self.assertEqual(query.parameters["allowed_departments"], ("Men",))
        self.assertEqual(query.parameters["states"], ("California", "New York"))
        self.assertNotIn("email", query.sql.lower())
        self.assertNotIn("first_name", query.sql.lower())

    def test_requested_department_outside_entitlement_is_rejected(self):
        with self.assertRaises(QueryRejected):
            compile_query(
                QuerySpec(metric="revenue", departments=("Women",)),
                allowed_departments=("Men",),
                as_of=AS_OF,
            )

    def test_top_customer_query_returns_anonymous_rank_and_spend(self):
        query = compile_query(QuerySpec(metric="top_customers"), ("Women",), AS_OF)
        self.assertIn("ROW_NUMBER()", query.sql)
        self.assertIn("rank", query.output_columns)
        self.assertEqual(query.output_columns, ("rank", "spend"))
        self.assertNotIn("user_id", query.output_columns)

    def test_order_metrics_join_orders_table(self):
        query = compile_query(QuerySpec(metric="orders"), ("Men",), AS_OF)
        self.assertIn("thelook_ecommerce.orders` o", query.sql)
        self.assertIn("o.user_id = oi.user_id", query.sql)

    def test_fixture_runner_applies_department_status_and_as_of(self):
        query = compile_query(QuerySpec(metric="revenue", start="2026-01-01", end="2026-04-01"), ("Men",), AS_OF)
        result = FixtureRunner().execute_query(query)
        self.assertEqual(result.rows, ({"value": 150.0},))


class PlannerTests(unittest.TestCase):
    def test_mock_plans_state_comparison(self):
        plan = MockPlanner().plan("Compare revenue in states CA and NY", ())
        self.assertEqual(plan.kind, "analysis")
        self.assertEqual(plan.queries[0].dimension, "state")
        self.assertEqual(plan.queries[0].states, ("CA", "NY"))

    def test_mock_asks_for_churn_definition(self):
        plan = MockPlanner().plan("Why did churn spike last month?", ())
        self.assertEqual(plan.kind, "clarify")
        self.assertIn("churn", plan.message.lower())


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "agent.sqlite")

    def tearDown(self):
        self.temp.cleanup()

    def test_login_and_department_isolation(self):
        self.store.seed_demo_user("ops_men", "correct password", "Men")
        self.assertIsNone(self.store.authenticate("ops_men", "wrong password"))
        user = self.store.authenticate("ops_men", "correct password")
        self.assertEqual(user.departments, ("Men",))

    def test_report_delete_is_owner_scoped(self):
        own = self.store.save_report("alice", "session-a", "Q1 Client X", "Private report")
        other = self.store.save_report("bob", "session-a", "Q1 Client X", "Other report")
        matches = self.store.find_reports("alice", contains="Client X")
        self.assertEqual([report.id for report in matches], [own.id])
        self.assertEqual(self.store.delete_reports("alice", [own.id, other.id]), 1)
        self.assertEqual(len(self.store.find_reports("bob")), 1)


if __name__ == "__main__":
    unittest.main()
