"""Compile a small, audited analysis vocabulary into BigQuery SQL."""

from datetime import date, datetime, time, timezone

from .geography import normalize_state
from .models import CompiledQuery, QuerySpec


DATASET = "bigquery-public-data.thelook_ecommerce"


class QueryRejected(ValueError):
    """The requested analysis is outside the supported, authorized vocabulary."""


METRICS = {
    "revenue": "ROUND(SUM(CAST(sale_price AS NUMERIC)), 2)",
    "units": "COUNT(*)",
    "orders": "COUNT(DISTINCT order_id)",
    "customers": "COUNT(DISTINCT user_id)",
    "aov": "ROUND(SAFE_DIVIDE(SUM(CAST(sale_price AS NUMERIC)), COUNT(DISTINCT order_id)), 2)",
}
DIMENSIONS = {
    "none": None,
    "month": "DATE_TRUNC(DATE(created_at), MONTH)",
    "state": "state",
    "product": "product_name",
    "brand": "brand",
    "category": "category",
    "department": "department",
}


def _midnight(value: str | None, default: date) -> datetime:
    try:
        day = date.fromisoformat(value) if value else default
    except ValueError as exc:
        raise QueryRejected("Dates must use YYYY-MM-DD.") from exc
    return datetime.combine(day, time.min, timezone.utc)


def compile_query(spec: QuerySpec, allowed_departments: tuple[str, ...], as_of: datetime) -> CompiledQuery:
    if not allowed_departments:
        raise QueryRejected("No products are assigned to this account.")
    if spec.metric not in METRICS and spec.metric != "top_customers":
        raise QueryRejected("Unsupported metric.")
    if spec.dimension not in DIMENSIONS or (spec.metric == "top_customers" and spec.dimension != "none"):
        raise QueryRejected("Unsupported breakdown.")
    if set(spec.departments) - set(allowed_departments):
        raise QueryRejected("That department is outside your product access.")
    if len(spec.states) > 10 or len(spec.products) > 10:
        raise QueryRejected("Too many filters in one query.")
    if as_of.tzinfo is None:
        raise QueryRejected("As-of time must include a timezone.")

    start_at = _midnight(spec.start, date(2019, 1, 1))
    end_at = _midnight(spec.end, date(2100, 1, 1))
    if start_at >= end_at:
        raise QueryRejected("The end date must be after the start date.")
    if start_at > as_of:
        raise QueryRejected("The requested period starts in the future.")

    departments = spec.departments or allowed_departments
    parameters = {
        "allowed_departments": tuple(departments),
        "start_at": start_at,
        "end_at": end_at,
        "as_of": as_of.astimezone(timezone.utc),
    }
    needs_users = spec.dimension == "state" or bool(spec.states)
    needs_orders = spec.metric in {"orders", "aov"}
    state_select = ", u.state AS state" if needs_users else ""
    user_join = f"\n  JOIN `{DATASET}.users` u ON u.id = oi.user_id" if needs_users else ""
    order_join = (f"\n  JOIN `{DATASET}.orders` o ON o.order_id = oi.order_id AND o.user_id = oi.user_id"
                  if needs_orders else "")
    order_id = "o.order_id" if needs_orders else "oi.order_id"
    filters = [
        "oi.status = 'Complete'",
        "p.department IN UNNEST(@allowed_departments)",
        "oi.created_at >= @start_at",
        "oi.created_at < @end_at",
        "oi.created_at <= @as_of",
    ]
    if spec.states:
        parameters["states"] = tuple(normalize_state(value) for value in spec.states)
        filters.append("u.state IN UNNEST(@states)")
    if spec.products:
        parameters["products"] = tuple(name.casefold() for name in spec.products)
        filters.append("LOWER(p.name) IN UNNEST(@products)")

    scoped = f"""WITH scoped AS (
  SELECT {order_id} AS order_id, oi.user_id, oi.sale_price, oi.created_at,
         p.name AS product_name, p.brand, p.category, p.department{state_select}
  FROM `{DATASET}.order_items` oi
  JOIN `{DATASET}.products` p ON p.id = oi.product_id{order_join}{user_join}
  WHERE {' AND '.join(filters)}
)"""
    if spec.metric == "top_customers":
        sql = scoped + """
, customer_spend AS (
  SELECT user_id, ROUND(SUM(CAST(sale_price AS NUMERIC)), 2) AS spend
  FROM scoped GROUP BY user_id
)
SELECT ROW_NUMBER() OVER (ORDER BY spend DESC) AS rank, spend
FROM customer_spend ORDER BY spend DESC LIMIT 10"""
        columns = ("rank", "spend")
    else:
        expression = METRICS[spec.metric]
        dimension = DIMENSIONS[spec.dimension]
        if dimension:
            sql = scoped + f"\nSELECT {dimension} AS dimension, {expression} AS value FROM scoped GROUP BY 1 ORDER BY 1 LIMIT 100"
            columns = ("dimension", "value")
        else:
            sql = scoped + f"\nSELECT {expression} AS value FROM scoped"
            columns = ("value",)
    return CompiledQuery(sql=sql, parameters=parameters, output_columns=columns, spec=spec)
