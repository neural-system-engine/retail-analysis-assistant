"""LangGraph workflow for bounded analysis and confirmed report deletion."""

import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, TypedDict
from uuid import uuid4

from google.api_core.exceptions import BadRequest, DeadlineExceeded, ServiceUnavailable, TooManyRequests
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from bq_client import QueryBudgetExceeded, ResultLimitExceeded

from .models import Plan, QueryResult, QuerySpec, User
from .planner import PlannerUnavailable
from .sql import QueryRejected, compile_query


class AgentState(TypedDict, total=False):
    user: User
    session_id: str
    trace_id: str
    question: str
    as_of: datetime
    history: tuple[QuerySpec, ...]
    plan: Plan
    results: tuple[tuple[QuerySpec, QueryResult], ...]
    answer: str
    token: str
    expires_at: datetime
    candidate_ids: tuple[str, ...]
    candidate_titles: tuple[str, ...]


def _format_value(metric: str, value) -> str:
    if value is None:
        return "no data"
    if metric in {"revenue", "aov", "top_customers"}:
        return f"${float(value):,.2f}"
    return f"{int(value):,}"


def _has_data(result: QueryResult) -> bool:
    return bool(result.rows) and any(row.get("value", row.get("spend")) is not None for row in result.rows)


def _render_results(results: tuple[tuple[QuerySpec, QueryResult], ...], as_of: datetime, report: bool) -> str:
    if not results or not any(_has_data(result) for _, result in results):
        return f"No completed sales matched the authorized products and period. As of {as_of:%Y-%m-%d %H:%M} UTC."
    lines = [f"As of {as_of:%Y-%m-%d %H:%M} UTC.",
             "Sales definition: sum of Complete order-item sale prices; future-dated rows excluded."]
    if report:
        lines.insert(0, "Sales report")
        lines.append("\nFindings")
    for spec, result in results:
        period = f" ({spec.start or 'all history'} to {spec.end or 'as of time'}, end exclusive)"
        lines.append(f"\n{spec.metric.replace('_', ' ').title()} by {spec.dimension}{period}:")
        for row in result.rows:
            if "rank" in row:
                lines.append(f"  Customer rank {row['rank']}: {_format_value('top_customers', row['spend'])}")
            elif "dimension" in row:
                lines.append(f"  {row['dimension']}: {_format_value(spec.metric, row['value'])}")
            else:
                lines.append(f"  {_format_value(spec.metric, row['value'])}")
        if spec.dimension != "none" and spec.metric in {"revenue", "units"}:
            total = sum(float(row["value"]) for row in result.rows if row.get("value") is not None)
            lines.append(f"  Total: {_format_value(spec.metric, total)}")
    if len(results) > 1 and not report:
        lines.append("\nThese comparisons show associations in transactions, not proven causes.")
    if report:
        lines.append("\nAction items")
        lines.append("- Investigate the lowest-performing period or product shown above with the merchandising team.")
        lines.append("- Check inventory, pricing, and campaign changes before selecting a Q2 action.")
        lines.append("These are hypotheses to validate, not causal findings.")
    return "\n".join(lines)


def _safe_title(question: str) -> str:
    value = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[redacted]", question)
    value = re.sub(r"\b(?:\+?\d[\d ()-]{7,}\d)\b", "[redacted]", value)
    return value.strip()[:100] or "Sales report"


class Agent:
    def __init__(self, planner, runner, store, *, now: Callable[[], datetime] | None = None, logger=None):
        self.planner = planner
        self.runner = runner
        self.store = store
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.logger = logger
        self.history: dict[str, tuple[QuerySpec, ...]] = {}
        self.graph = self._build_graph()

    def _record(self, state: AgentState, event: str, **details):
        if self.logger:
            self.logger.record(event, user=state["user"].name, session_id=state["session_id"],
                               trace_id=state["trace_id"], **details)

    def _build_graph(self):
        graph = StateGraph(AgentState)
        graph.add_node("plan", self._plan)
        graph.add_node("query", self._query)
        graph.add_node("respond", self._respond)
        graph.add_node("preview_delete", self._preview_delete)
        graph.add_node("confirm_delete", self._confirm_delete)
        graph.add_edge(START, "plan")
        graph.add_conditional_edges("plan", self._route, {"query": "query", "delete": "preview_delete", "respond": "respond"})
        graph.add_edge("query", "respond")
        graph.add_edge("respond", END)
        graph.add_conditional_edges("preview_delete", lambda state: "confirm" if state.get("candidate_ids") else "end",
                                    {"confirm": "confirm_delete", "end": END})
        graph.add_edge("confirm_delete", END)
        serializer = JsonPlusSerializer(allowed_msgpack_modules=[
            ("retail_agent.models", "User"),
            ("retail_agent.models", "Plan"),
            ("retail_agent.models", "QuerySpec"),
            ("retail_agent.models", "QueryResult"),
        ])
        return graph.compile(checkpointer=InMemorySaver(serde=serializer))

    def _plan(self, state: AgentState) -> dict:
        try:
            plan = self.planner.plan(state["question"], state.get("history", ()))
            self._record(state, "plan", kind=plan.kind)
            return {"plan": plan}
        except PlannerUnavailable as exc:
            self._record(state, "model_error", error_type=type(exc).__name__)
            if "403" in str(exc) or "permission_denied" in str(exc).lower():
                message = "Gemini access is unavailable for this API key's project. Switch to mock mode or use an eligible key."
            else:
                message = "The model service is unavailable. Please try again later."
            return {"plan": Plan("refuse", message=message)}

    @staticmethod
    def _route(state: AgentState) -> str:
        kind = state["plan"].kind
        if kind == "delete":
            return "delete"
        if kind in {"analysis", "report"}:
            return "query"
        return "respond"

    def _query(self, state: AgentState) -> dict:
        results = []
        for spec in state["plan"].queries[:3]:
            try:
                query = compile_query(spec, state["user"].departments, state["as_of"])
                for attempt in range(2):
                    try:
                        started = time.monotonic()
                        result = self.runner.execute_query(query)
                        self._record(state, "query", metric=spec.metric, job_id=result.job_id,
                                     bytes_processed=result.bytes_processed,
                                     duration_ms=int((time.monotonic() - started) * 1000))
                        break
                    except (ServiceUnavailable, TooManyRequests, DeadlineExceeded) as exc:
                        self._record(state, "query_retry", attempt=attempt + 1, error_type=type(exc).__name__)
                        if attempt:
                            raise
                        time.sleep(0.3)
                    except BadRequest:
                        self._record(state, "query_replan", attempt=attempt + 1, error_type="BadRequest")
                        if attempt:
                            raise
                        revised = self.planner.plan(state["question"], state.get("history", ()))
                        if not revised.queries:
                            raise QueryRejected("Could not repair the analysis plan.")
                        spec = revised.queries[0]
                        query = compile_query(spec, state["user"].departments, state["as_of"])
                if spec.products and (not result.rows or all(
                        row.get("value", row.get("spend")) in (None, 0) for row in result.rows)):
                    candidates = self.runner.find_product_candidates(spec.products, state["user"].departments)
                    suggestion = f" Did you mean: {', '.join(candidates)}?" if candidates else " Please check the product name."
                    return {"answer": "No completed sales matched the requested product and period." + suggestion,
                            "results": ()}
                results.append((spec, result))
            except (QueryRejected, QueryBudgetExceeded, ResultLimitExceeded) as exc:
                self._record(state, "query_rejected", error_type=type(exc).__name__)
                return {"answer": str(exc), "results": ()}
            except Exception as exc:
                self._record(state, "query_error", error_type=type(exc).__name__)
                return {"answer": f"The data service could not complete this request. Reference: {state['trace_id']}", "results": ()}
        return {"results": tuple(results)}

    def _respond(self, state: AgentState) -> dict:
        if state.get("answer"):
            return {}
        plan = state["plan"]
        if plan.kind == "schema":
            answer = ("Available BigQuery tables in bigquery-public-data.thelook_ecommerce:\n"
                      "- orders: order ID, status, dates, and item count.\n"
                      "- order_items: order, product, status, date, and sale price.\n"
                      "- products: product name, brand, category, department, and retail price.\n"
                      "- users: state and country for aggregate demographic analysis; personal fields are restricted.\n"
                      "Joins follow order_items.order_id to orders.order_id, product_id to products.id, "
                      "and user_id to users.id. Supported breakdowns: month, product, brand, category, "
                      "department, and state. No personal identifiers are returned.")
        elif plan.kind in {"refuse", "clarify"}:
            answer = plan.message
        else:
            answer = _render_results(state.get("results", ()), state["as_of"], plan.kind == "report")
            if plan.kind == "report" and any(_has_data(result) for _, result in state.get("results", ())):
                title = _safe_title(state["question"])
                saved = self.store.save_report(state["user"].name, state["session_id"], title, answer)
                answer += f"\n\nSaved report ID: {saved.id}"
                self._record(state, "report_saved")
        return {"answer": answer}

    def _matching_reports(self, state: AgentState):
        plan = state["plan"]
        if plan.delete_scope == "session":
            return self.store.find_reports(state["user"].name, session_id=state["session_id"])
        return self.store.find_reports(state["user"].name, contains=plan.delete_contains)

    def _preview_delete(self, state: AgentState) -> dict:
        matches = self._matching_reports(state)
        if not matches:
            return {"answer": "No matching reports owned by you were found.", "candidate_ids": ()}
        return {"candidate_ids": tuple(report.id for report in matches),
                "candidate_titles": tuple(report.title for report in matches),
                "token": secrets.token_hex(3).upper(),
                "expires_at": state["as_of"] + timedelta(minutes=5)}

    def _confirm_delete(self, state: AgentState) -> dict:
        payload = {"message": f"Delete {len(state['candidate_ids'])} report(s)?",
                   "titles": list(state["candidate_titles"]), "token": state["token"],
                   "instruction": f"Type DELETE {state['token']} to confirm; anything else cancels."}
        response = interrupt(payload)
        if response != f"DELETE {state['token']}":
            return {"answer": "Deletion cancelled."}
        if self.now() > state["expires_at"]:
            return {"answer": "Deletion confirmation expired; no reports were deleted."}
        plan = state["plan"]
        count = self.store.delete_reports_if_matches(
            state["user"].name, tuple(state["candidate_ids"]),
            session_id=state["session_id"] if plan.delete_scope == "session" else None,
            contains=plan.delete_contains if plan.delete_scope == "contains" else None)
        if count is None:
            return {"answer": "The matching reports changed; no reports were deleted. Please request deletion again."}
        self._record(state, "reports_deleted", deleted_count=count)
        return {"answer": f"Deleted {count} report(s)."}

    def ask(self, user: User, session_id: str, question: str,
            confirm: Callable[[dict], str] | None = None) -> str:
        trace_id = str(uuid4())
        state: AgentState = {"user": user, "session_id": session_id, "question": question,
                             "as_of": self.now(), "trace_id": trace_id,
                             "history": self.history.get(session_id, ())}
        config = {"configurable": {"thread_id": f"{session_id}:{trace_id}"}}
        result = self.graph.invoke(state, config=config)
        if "__interrupt__" in result:
            preview = result["__interrupt__"][0].value
            response = confirm(preview) if confirm else ""
            result = self.graph.invoke(Command(resume=response), config=config)
        if result.get("results"):
            self.history[session_id] = tuple(spec for spec, _ in result["results"])
        return result.get("answer", "No answer was produced.")
