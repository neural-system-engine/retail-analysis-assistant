"""Small synthetic data source for repeatable offline demonstrations."""

import difflib
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

from .models import CompiledQuery, QueryResult


UTC = timezone.utc
ITEMS = (
    {"id": 1, "order_id": 11, "user_id": 101, "product": "Classic Tee", "brand": "North", "category": "Tops", "department": "Men", "state": "California", "price": 100, "status": "Complete", "at": datetime(2026, 1, 15, tzinfo=UTC)},
    {"id": 2, "order_id": 12, "user_id": 102, "product": "Trail Jacket", "brand": "North", "category": "Outerwear", "department": "Men", "state": "New York", "price": 50, "status": "Complete", "at": datetime(2026, 2, 5, tzinfo=UTC)},
    {"id": 3, "order_id": 13, "user_id": 103, "product": "Soft Blouse", "brand": "South", "category": "Tops", "department": "Women", "state": "California", "price": 200, "status": "Complete", "at": datetime(2026, 2, 6, tzinfo=UTC)},
    {"id": 4, "order_id": 14, "user_id": 101, "product": "Classic Tee", "brand": "North", "category": "Tops", "department": "Men", "state": "California", "price": 75, "status": "Returned", "at": datetime(2026, 2, 7, tzinfo=UTC)},
    {"id": 5, "order_id": 15, "user_id": 101, "product": "Classic Tee", "brand": "North", "category": "Tops", "department": "Men", "state": "California", "price": 999, "status": "Complete", "at": datetime(2027, 1, 1, tzinfo=UTC)},
)


class FixtureRunner:
    def find_product_candidates(self, products: tuple[str, ...], departments: tuple[str, ...]) -> tuple[str, ...]:
        names = sorted({item["product"] for item in ITEMS if item["department"] in departments})
        matches = []
        for requested in products:
            matches.extend(difflib.get_close_matches(requested, names, n=5, cutoff=0.35))
        return tuple(dict.fromkeys(matches))[:5]

    def execute_query(self, query: CompiledQuery) -> QueryResult:
        p = query.parameters
        items = [item for item in ITEMS if item["status"] == "Complete"
                 and item["department"] in p["allowed_departments"]
                 and p["start_at"] <= item["at"] < p["end_at"]
                 and item["at"] <= p["as_of"]]
        if "states" in p:
            items = [item for item in items if item["state"] in p["states"]]
        if "products" in p:
            items = [item for item in items if item["product"].casefold() in p["products"]]
        if query.spec.metric == "top_customers":
            spend = defaultdict(Decimal)
            for item in items:
                spend[item["user_id"]] += Decimal(str(item["price"]))
            amounts = sorted(spend.values(), reverse=True)[:10]
            return QueryResult(tuple({"rank": index, "spend": float(amount)} for index, amount in enumerate(amounts, 1)))

        key = query.spec.dimension
        groups = defaultdict(list)
        for item in items:
            if key == "none":
                label = None
            elif key == "month":
                label = item["at"].strftime("%Y-%m-01")
            elif key == "product":
                label = item["product"]
            else:
                label = item[key]
            groups[label].append(item)
        if key == "none" and not groups:
            groups[None] = []
        rows = []
        for label, grouped in sorted(groups.items(), key=lambda pair: str(pair[0])):
            metric = query.spec.metric
            if metric in {"revenue", "aov"}:
                total = sum((Decimal(str(item["price"])) for item in grouped), Decimal(0))
                if metric == "aov":
                    orders = len({item["order_id"] for item in grouped})
                    value = float((total / orders).quantize(Decimal("0.01"))) if orders else None
                else:
                    value = float(total) if grouped else None
            elif metric == "units":
                value = len(grouped)
            elif metric == "orders":
                value = len({item["order_id"] for item in grouped})
            else:
                value = len({item["user_id"] for item in grouped})
            rows.append({"dimension": label, "value": value} if key != "none" else {"value": value})
        return QueryResult(tuple(rows))
