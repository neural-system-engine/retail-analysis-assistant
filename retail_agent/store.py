"""Local demo identities and owner-scoped saved reports."""

import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .models import Report, User


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS demo_users (
                    name TEXT PRIMARY KEY, salt BLOB NOT NULL, password_hash BLOB NOT NULL,
                    department TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reports (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, session_id TEXT NOT NULL,
                    title TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS reports_owner ON reports(owner);
            """)

    def _connect(self):
        return sqlite3.connect(self.path)

    def seed_demo_user(self, name: str, password: str, department: str) -> None:
        if not name or not password or department not in {"Men", "Women"}:
            raise ValueError("A name, password, and valid department are required.")
        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 240_000)
        with self._connect() as db:
            db.execute("""INSERT INTO demo_users VALUES (?, ?, ?, ?)
                          ON CONFLICT(name) DO UPDATE SET salt=excluded.salt,
                          password_hash=excluded.password_hash, department=excluded.department""",
                       (name, salt, digest, department))

    def authenticate(self, name: str, password: str) -> User | None:
        with self._connect() as db:
            row = db.execute("SELECT salt, password_hash, department FROM demo_users WHERE name=?", (name,)).fetchone()
        if row is None:
            return None
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), row[0], 240_000)
        if not hmac.compare_digest(digest, row[1]):
            return None
        return User(name=name, departments=(row[2],))

    def save_report(self, owner: str, session_id: str, title: str, body: str) -> Report:
        report = Report(str(uuid4()), owner, session_id, title, body, datetime.now(timezone.utc))
        with self._connect() as db:
            db.execute("INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?)",
                       (report.id, report.owner, report.session_id, report.title, report.body, report.created_at.isoformat()))
        return report

    def find_reports(self, owner: str, *, session_id: str | None = None, contains: str | None = None) -> list[Report]:
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM reports WHERE owner=? ORDER BY created_at, id", (owner,)).fetchall()
        reports = [Report(row["id"], row["owner"], row["session_id"], row["title"], row["body"],
                          datetime.fromisoformat(row["created_at"])) for row in rows]
        if session_id is not None:
            reports = [report for report in reports if report.session_id == session_id]
        if contains is not None:
            needle = contains.casefold()
            reports = [report for report in reports if needle in (report.title + "\n" + report.body).casefold()]
        return reports

    def delete_reports(self, owner: str, ids: list[str] | tuple[str, ...]) -> int:
        deleted = 0
        with self._connect() as db:
            for report_id in dict.fromkeys(ids):
                deleted += db.execute("DELETE FROM reports WHERE owner=? AND id=?", (owner, report_id)).rowcount
        return deleted

    def delete_reports_if_matches(self, owner: str, ids: tuple[str, ...], *,
                                  session_id: str | None = None, contains: str | None = None) -> int | None:
        """Atomically compare the previewed owner-scoped set and delete it."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT id, session_id, title, body FROM reports WHERE owner=? "
                              "ORDER BY created_at, id", (owner,)).fetchall()
            selected = tuple(row[0] for row in rows
                             if (session_id is None or row[1] == session_id)
                             and (contains is None or contains.casefold() in (row[2] + "\n" + row[3]).casefold()))
            if selected != ids:
                return None
            count = 0
            for report_id in ids:
                count += db.execute("DELETE FROM reports WHERE owner=? AND id=?", (owner, report_id)).rowcount
            return count
