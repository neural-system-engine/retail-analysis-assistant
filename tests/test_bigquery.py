import unittest
from datetime import datetime, timezone

from bq_client import BigQueryRunner, QueryBudgetExceeded
from retail_agent.models import QuerySpec
from retail_agent.sql import compile_query


class FakeJob:
    def __init__(self, bytes_processed, rows=()):
        self.total_bytes_processed = bytes_processed
        self.job_id = "job-123"
        self.rows = rows

    def result(self, **kwargs):
        return self.rows


class FakeClient:
    def __init__(self, estimate, rows=()):
        self.estimate = estimate
        self.rows = rows
        self.calls = []

    def query(self, sql, *, job_config, location, timeout=None):
        self.calls.append(job_config)
        if job_config.dry_run:
            return FakeJob(self.estimate)
        return FakeJob(self.estimate, self.rows)


class BigQueryBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.query = compile_query(QuerySpec("revenue"), ("Men",), datetime(2026, 12, 13, tzinfo=timezone.utc))

    def test_over_budget_query_is_rejected_before_execution(self):
        client = FakeClient(150_000_000)
        runner = BigQueryRunner(project_id="assessment", client=client, max_bytes_billed=100_000_000)
        with self.assertRaises(QueryBudgetExceeded):
            runner.execute_query(self.query)
        self.assertEqual(len(client.calls), 1)
        self.assertTrue(client.calls[0].dry_run)

    def test_zero_budget_cannot_disable_guard(self):
        with self.assertRaises(ValueError):
            BigQueryRunner(client=FakeClient(0), max_bytes_billed=0)

    def test_query_uses_parameters_and_returns_bounded_rows(self):
        client = FakeClient(20_000_000, rows=({"value": 150.0},))
        runner = BigQueryRunner(project_id="assessment", client=client)
        result = runner.execute_query(self.query)
        self.assertEqual(result.rows, ({"value": 150.0},))
        self.assertEqual(result.job_id, "job-123")
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(client.calls[1].maximum_bytes_billed, 100_000_000)
        names = {parameter.name for parameter in client.calls[1].query_parameters}
        self.assertIn("allowed_departments", names)
        self.assertIn("as_of", names)

    def test_table_schema_rejects_unapproved_table(self):
        runner = BigQueryRunner(project_id="assessment", client=FakeClient(0))
        with self.assertRaises(ValueError):
            runner.get_table_schema("private_table")

    def test_catalog_suggestions_are_department_scoped_and_budgeted(self):
        client = FakeClient(20_000, rows=({"name": "Classic Tee"},))
        runner = BigQueryRunner(client=client)
        self.assertEqual(runner.find_product_candidates(("Classic Te",), ("Men",)), ("Classic Tee",))
        self.assertEqual(len(client.calls), 2)
        parameters = {parameter.name: parameter for parameter in client.calls[1].query_parameters}
        self.assertEqual(parameters["departments"].values, ["Men"])


if __name__ == "__main__":
    unittest.main()
