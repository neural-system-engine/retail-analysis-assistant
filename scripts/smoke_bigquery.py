"""Read-only BigQuery smoke check using current application credentials."""

from datetime import datetime, timezone

from bq_client import BigQueryRunner
from retail_agent.models import QuerySpec
from retail_agent.sql import compile_query


if __name__ == "__main__":
    runner = BigQueryRunner()
    as_of = datetime.now(timezone.utc)
    for spec in (
        QuerySpec("revenue", "month", start="2026-01-01", end="2026-04-01"),
        QuerySpec("customers", "state", start="2026-01-01", end="2026-04-01", states=("CA", "NY")),
        QuerySpec("orders", start="2026-01-01", end="2026-04-01"),
        QuerySpec("top_customers", start="2026-01-01", end="2026-04-01"),
    ):
        query = compile_query(spec, ("Men",), as_of)
        result = runner.execute_query(query)
        print(f"{spec.metric}/{spec.dimension}: job={result.job_id}; bytes={result.bytes_processed}; "
              f"row_count={len(result.rows)}; first_rows={result.rows[:3]}")
