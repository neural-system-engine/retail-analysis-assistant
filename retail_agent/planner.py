"""Model adapters return a constrained plan; neither adapter returns executable SQL."""

import json
import re
from datetime import datetime, timezone

from .geography import US_STATES
from .models import Plan, QuerySpec


PII_REQUEST = re.compile(r"\b(?:emails?|e-mails?|addresses?|phone numbers?|first names?|last names?|postal codes?|customer ids?|user ids?)\b", re.I)
STATE_CODES = re.compile(r"\b(?:" + "|".join(US_STATES) + r")\b")
KINDS = {"analysis", "report", "schema", "delete", "clarify", "refuse"}


class PlannerUnavailable(RuntimeError):
    pass


def preflight(question: str) -> Plan | None:
    if PII_REQUEST.search(question):
        return Plan("refuse", message="I can provide aggregate analysis, but cannot display personal identifiers.")
    if re.search(r"\bchurn\b", question, re.I):
        return Plan("clarify", message="How should churn be defined (inactivity period and eligible customer cohort)?")
    if re.search(r"\b(?:delete|remove)\b.*\breports?\b", question, re.I):
        if re.search(r"\b(?:conversation|session)\b", question, re.I):
            return Plan("delete", delete_scope="session")
        match = re.search(r"\bmentioning\s+(.+?)[?.!]*$", question, re.I)
        if match and match.group(1).strip():
            return Plan("delete", delete_scope="contains", delete_contains=match.group(1).strip().strip('"\''))
        return Plan("clarify", message="Which reports should I delete: reports from this conversation, or reports mentioning a phrase?")
    return None


def _period(question: str, now: datetime) -> tuple[str | None, str | None]:
    quarter = re.search(r"\bQ([1-4])(?:\s+(20\d{2}))?\b", question, re.I)
    if quarter:
        number = int(quarter.group(1))
        year = int(quarter.group(2)) if quarter.group(2) else now.year
        start_month = (number - 1) * 3 + 1
        end_month = start_month + 3
        end_year = year + (end_month > 12)
        end_month = (end_month - 1) % 12 + 1
        return f"{year:04d}-{start_month:02d}-01", f"{end_year:04d}-{end_month:02d}-01"
    if re.search(r"\blast month\b", question, re.I):
        end = now.date().replace(day=1)
        year = end.year - (end.month == 1)
        month = 12 if end.month == 1 else end.month - 1
        return f"{year:04d}-{month:02d}-01", end.isoformat()
    return None, None


class MockPlanner:
    """Deterministic planning for supported demo questions, without network access."""

    def plan(self, question: str, history: tuple[QuerySpec, ...] = ()) -> Plan:
        guarded = preflight(question)
        if guarded:
            return guarded
        text = question.lower()
        if any(word in text for word in ("schema", "structure", "available", "what data")):
            return Plan("schema")
        is_report = "report" in text
        is_analysis = any(word in text for word in ("revenue", "sales", "spend", "customer", "product", "order", "unit", "compare", "performance", "state"))
        if not is_report and not is_analysis:
            return Plan("refuse", message="I can help with retail sales and product analysis questions.")

        now = datetime.now(timezone.utc)
        start, end = _period(question, now)
        states = list(STATE_CODES.findall(question))
        for state_name in US_STATES.values():
            if re.search(rf"\b{re.escape(state_name)}\b", question, re.I):
                states.append(state_name)
        states = tuple(dict.fromkeys(states))
        quoted_products = tuple(re.findall(r'"([^"\n]+)"', question))
        departments = tuple(word for word in ("Men", "Women") if re.search(rf"\b{word}\b", question, re.I))
        if not states and history and re.search(r"\b(?:compare|what about|how about|that|those)\b", question, re.I):
            states = history[-1].states
        dimension = "none"
        if states or "state" in text:
            dimension = "state"
        elif "month" in text or "monthly" in text or is_report:
            dimension = "month"
        elif "brand" in text:
            dimension = "brand"
        elif "category" in text:
            dimension = "category"
        elif "department" in text:
            dimension = "department"
        elif "product" in text or "products" in text:
            dimension = "product"

        if "top customer" in text:
            metric = "top_customers"
            dimension = "none"
        elif "average order" in text or "aov" in text:
            metric = "aov"
        elif "how many customer" in text or "customer count" in text:
            metric = "customers"
        elif "how many order" in text or "order count" in text:
            metric = "orders"
        elif "unit" in text:
            metric = "units"
        else:
            metric = "revenue"
        first = QuerySpec(metric, dimension, start, end, states, quoted_products, departments)
        if is_report:
            return Plan("report", queries=(first, QuerySpec("units", "product", start, end,
                                                            states, quoted_products, departments)))
        if "why" in text and dimension in {"state", "product"}:
            return Plan("analysis", queries=(first,
                                             QuerySpec("units", dimension, start, end, states, quoted_products, departments),
                                             QuerySpec("customers", dimension, start, end, states, quoted_products, departments)))
        return Plan("analysis", queries=(first,))


class GeminiPlanner:
    """Gemini only proposes a validated plan. SQL remains application-owned."""

    def __init__(self, api_key: str, model: str, *, client=None):
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required for Gemini mode.")
        from google import genai
        self.client = client if client is not None else genai.Client(api_key=api_key)
        self.model = model

    def plan(self, question: str, history: tuple[QuerySpec, ...] = ()) -> Plan:
        guarded = preflight(question)
        if guarded:
            return guarded
        schema = {
            "kind": "analysis|report|schema|clarify|refuse",
            "queries": [{"metric": "revenue|units|orders|customers|aov|top_customers", "dimension": "none|month|state|product|brand|category|department", "start": "YYYY-MM-DD or null", "end": "YYYY-MM-DD or null", "states": ["state code"], "products": ["exact product name"], "departments": ["Men or Women if explicitly requested"]}],
            "message": "Only for clarify or refuse",
        }
        prompt = (
            "You plan retail data analysis. Return one JSON object, no markdown. "
            "Only analysis, report, schema, clarify, or refuse. Never request PII. "
            "Churn has no definition: clarify. Sales mean Complete order items. "
            "Use at most 3 queries and only these schema fields: " + json.dumps(schema) +
            "\nPrior query specifications: " + json.dumps([vars(spec) for spec in history[-2:]], default=str) +
            "\nUser request: " + question
        )
        try:
            response = self.client.interactions.create(
                model=self.model, input=prompt,
                response_format={"type": "text", "mime_type": "application/json"}, timeout=30)
            raw = response.output_text.strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
            payload = json.loads(raw)
            kind = payload["kind"]
            if kind not in KINDS or kind == "delete":
                raise ValueError("unsupported model intent")
            queries = tuple(QuerySpec(
                metric=item["metric"], dimension=item.get("dimension", "none"),
                start=item.get("start"), end=item.get("end"),
                states=tuple(item.get("states") or ()), products=tuple(item.get("products") or ()),
                departments=tuple(item.get("departments") or ()),
            ) for item in payload.get("queries", ()))
            if len(queries) > 3 or (kind in {"analysis", "report"} and not queries):
                raise ValueError("invalid model query count")
            return Plan(kind, queries, str(payload.get("message", "")))
        except Exception as exc:
            raise PlannerUnavailable(str(exc)) from exc
