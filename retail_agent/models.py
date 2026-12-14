from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping


@dataclass(frozen=True)
class QuerySpec:
    metric: str
    dimension: str = "none"
    start: str | None = None
    end: str | None = None
    states: tuple[str, ...] = ()
    products: tuple[str, ...] = ()
    departments: tuple[str, ...] = ()


@dataclass(frozen=True)
class Plan:
    kind: str
    queries: tuple[QuerySpec, ...] = ()
    message: str = ""
    delete_scope: str = ""
    delete_contains: str = ""


@dataclass(frozen=True)
class CompiledQuery:
    sql: str
    parameters: Mapping[str, Any]
    output_columns: tuple[str, ...]
    spec: QuerySpec


@dataclass(frozen=True)
class QueryResult:
    rows: tuple[Mapping[str, Any], ...]
    job_id: str = "fixture"
    bytes_processed: int = 0


@dataclass(frozen=True)
class User:
    name: str
    departments: tuple[str, ...]


@dataclass(frozen=True)
class Report:
    id: str
    owner: str
    session_id: str
    title: str
    body: str
    created_at: datetime
