"""Command line entry point for the retail analysis prototype."""

import argparse
import getpass
import os
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv

from .agent import Agent
from .fixture import FixtureRunner
from .planner import GeminiPlanner, MockPlanner
from .store import Store
from .telemetry import EventLogger


HELP = """Commands: /help, /reports, /exit
Examples:
  What is revenue in Q1 2026?
  Compare sales by state in Q1 2026
  Create a Q1 2026 sales report
  Who are the top customers in Q1 2026?
  Delete all reports we made in this conversation"""


def run_chat(store: Store, agent: Agent, *, input_fn=input, password_fn=getpass.getpass,
             output_fn=print, data_backend: str = "fixture") -> None:
    """Run an authenticated terminal session; injectable I/O supports offline tests."""
    output_fn("Retail Data Analysis Chat Assistant")
    if data_backend == "fixture":
        output_fn("Using synthetic fixture data. Figures are examples, not live BigQuery results.")
    try:
        name = input_fn("Username: ").strip()
        password = password_fn("Password: ")
    except (EOFError, KeyboardInterrupt):
        output_fn("Login cancelled.")
        return
    user = store.authenticate(name, password)
    if not user:
        output_fn("Invalid username or password. Run init-demo-users if accounts have not been created.")
        return
    session_id = uuid4().hex
    output_fn(f"Signed in as {user.name}. Allowed department: {', '.join(user.departments)}.")
    output_fn(HELP)

    def confirm(preview: dict) -> str:
        output_fn(preview["message"])
        for title in preview["titles"]:
            output_fn(f"  - {title}")
        output_fn(preview["instruction"])
        try:
            return input_fn("Confirmation: ").strip()
        except (EOFError, KeyboardInterrupt):
            return ""

    while True:
        try:
            question = input_fn("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            output_fn("Goodbye.")
            break
        if not question:
            continue
        command = question.casefold()
        if command in {"/exit", "/quit"}:
            output_fn("Goodbye.")
            break
        if command == "/help":
            output_fn(HELP)
            continue
        if command == "/reports":
            reports = store.find_reports(user.name)
            output_fn("Your saved reports:")
            for report in reports:
                output_fn(f"  {report.id}  {report.created_at:%Y-%m-%d %H:%M} UTC  {report.title}")
            if not reports:
                output_fn("  None yet.")
            continue
        try:
            output_fn("\nAssistant: " + agent.ask(user, session_id, question, confirm=confirm))
        except Exception as exc:
            if agent.logger:
                agent.logger.record("cli_error", user=user.name, session_id=session_id,
                                    trace_id=uuid4().hex, error_type=type(exc).__name__)
            output_fn(f"The assistant could not complete this turn ({type(exc).__name__}). Please try again.")


def _init_demo_users(store: Store) -> None:
    for name, department in (("ops_men", "Men"), ("ops_women", "Women")):
        print(f"Set a password for {name} ({department} department).")
        password = getpass.getpass("Password: ")
        repeated = getpass.getpass("Repeat password: ")
        if len(password) < 12:
            raise ValueError("Demo passwords must be at least 12 characters.")
        if password != repeated:
            raise ValueError("Passwords did not match; no account was changed for this user.")
        store.seed_demo_user(name, password, department)
        print(f"Created {name}.")


def _build_agent(store: Store) -> tuple[Agent, str]:
    llm_backend = os.getenv("LLM_BACKEND", "mock").casefold()
    data_backend = os.getenv("DATA_BACKEND", "fixture").casefold()
    if llm_backend == "mock":
        planner = MockPlanner()
    elif llm_backend == "gemini":
        planner = GeminiPlanner(os.getenv("GEMINI_API_KEY", ""),
                                os.getenv("GEMINI_MODEL", "gemini-3.8-flash"))
    else:
        raise ValueError("LLM_BACKEND must be mock or gemini.")
    if data_backend == "fixture":
        runner = FixtureRunner()
    elif data_backend == "bigquery":
        from bq_client import BigQueryRunner
        runner = BigQueryRunner(project_id=os.getenv("GOOGLE_CLOUD_PROJECT") or None,
                                max_bytes_billed=int(os.getenv("BIGQUERY_MAX_BYTES_BILLED", "100000000")))
    else:
        raise ValueError("DATA_BACKEND must be fixture or bigquery.")
    logger = EventLogger(Path(os.getenv("APP_EVENT_LOG_PATH", ".local/events.jsonl")))
    return Agent(planner, runner, store, logger=logger), data_backend


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Retail Data Analysis Chat Assistant")
    parser.add_argument("command", choices=("init-demo-users", "chat"))
    args = parser.parse_args(argv)
    store = Store(Path(os.getenv("APP_DB_PATH", ".local/retail_agent.sqlite")))
    try:
        if args.command == "init-demo-users":
            _init_demo_users(store)
        else:
            agent, data_backend = _build_agent(store)
            run_chat(store, agent, data_backend=data_backend)
    except (ValueError, KeyboardInterrupt) as exc:
        print(f"Setup error: {exc}")
        return 2
    return 0
