"""Read-only BigQuery boundary for compiled, department-scoped analysis queries."""

from __future__ import annotations

from typing import Any

import google.auth
from google.cloud import bigquery

from retail_agent.models import CompiledQuery, QueryResult


class QueryBudgetExceeded(RuntimeError):
    pass


class ResultLimitExceeded(RuntimeError):
    pass


class BigQueryRunner:
    DATASET = "bigquery-public-data.thelook_ecommerce"
    TABLES = {"orders", "order_items", "products", "users"}

    def __init__(self, project_id: str | None = None, *, client: Any = None,
                 max_bytes_billed: int = 100_000_000, max_rows: int = 100,
                 timeout: int = 30):
        if max_bytes_billed <= 0 or not 1 <= max_rows <= 100 or not 1 <= timeout <= 120:
            raise ValueError("BigQuery byte cap, row cap (1–100), and timeout (1–120s) must be positive and bounded.")
        if client is not None:
            self.client = client
        elif project_id:
            self.client = bigquery.Client(project=project_id)
        else:
            credentials, discovered_project = google.auth.default()
            billing_project = discovered_project or getattr(credentials, "quota_project_id", None)
            if not billing_project:
                raise ValueError("Set GOOGLE_CLOUD_PROJECT to the project for BigQuery jobs.")
            self.client = bigquery.Client(project=billing_project, credentials=credentials)
        self.max_bytes_billed = max_bytes_billed
        self.max_rows = max_rows
        self.timeout = timeout

    @staticmethod
    def _parameters(query: CompiledQuery) -> list[Any]:
        result = []
        for name, value in query.parameters.items():
            if isinstance(value, tuple):
                result.append(bigquery.ArrayQueryParameter(name, "STRING", list(value)))
            else:
                result.append(bigquery.ScalarQueryParameter(name, "TIMESTAMP", value))
        return result

    def execute_query(self, query: CompiledQuery) -> QueryResult:
        if not isinstance(query, CompiledQuery):
            raise TypeError("Only compiled analysis queries may be executed.")
        parameters = self._parameters(query)
        dry_config = bigquery.QueryJobConfig(dry_run=True, use_query_cache=False,
                                              query_parameters=parameters)
        dry_job = self.client.query(query.sql, job_config=dry_config, location="US", timeout=self.timeout)
        estimate = int(dry_job.total_bytes_processed or 0)
        if estimate > self.max_bytes_billed:
            raise QueryBudgetExceeded(f"Query estimate {estimate} bytes exceeds the configured cap.")
        config = bigquery.QueryJobConfig(use_legacy_sql=False,
                                         maximum_bytes_billed=self.max_bytes_billed,
                                         query_parameters=parameters)
        job = self.client.query(query.sql, job_config=config, location="US", timeout=self.timeout)
        rows = tuple(dict(row.items()) for row in job.result(timeout=self.timeout, max_results=self.max_rows + 1))
        if len(rows) > self.max_rows:
            raise ResultLimitExceeded(f"Query returned more than {self.max_rows} rows.")
        return QueryResult(rows, job_id=job.job_id,
                           bytes_processed=int(job.total_bytes_processed or 0))

    def get_table_schema(self, table_name: str) -> list[dict[str, str]]:
        if table_name not in self.TABLES:
            raise ValueError("Table is outside the approved dataset vocabulary.")
        table = self.client.get_table(f"{self.DATASET}.{table_name}", timeout=self.timeout)
        return [{"name": field.name, "type": field.field_type,
                 "mode": field.mode, "description": field.description or ""}
                for field in table.schema]

    def find_product_candidates(self, products: tuple[str, ...], departments: tuple[str, ...]) -> tuple[str, ...]:
        """Search only the caller's catalog for possible spelling corrections."""
        if not products or not departments:
            return ()
        prefix = products[0].strip().casefold()[:3]
        if not prefix:
            return ()
        sql = f"""SELECT DISTINCT name FROM `{self.DATASET}.products`
                   WHERE department IN UNNEST(@departments)
                     AND STARTS_WITH(LOWER(name), @prefix)
                   ORDER BY name LIMIT 5"""
        parameters = [bigquery.ArrayQueryParameter("departments", "STRING", list(departments)),
                      bigquery.ScalarQueryParameter("prefix", "STRING", prefix)]
        dry = self.client.query(sql, job_config=bigquery.QueryJobConfig(
            dry_run=True, use_query_cache=False, query_parameters=parameters), location="US", timeout=self.timeout)
        estimate = int(dry.total_bytes_processed or 0)
        if estimate > self.max_bytes_billed:
            raise QueryBudgetExceeded(f"Catalog estimate {estimate} bytes exceeds the configured cap.")
        job = self.client.query(sql, job_config=bigquery.QueryJobConfig(
            maximum_bytes_billed=self.max_bytes_billed, query_parameters=parameters), location="US", timeout=self.timeout)
        return tuple(row["name"] for row in job.result(timeout=self.timeout, max_results=5))
