"""Structured, content-free local events for troubleshooting."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


class EventLogger:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, event: str, *, user: str, session_id: str, trace_id: str, **details):
        entry = {
            "at": datetime.now(timezone.utc).isoformat(),
            "event": event,
            "user_hash": hashlib.sha256(user.encode()).hexdigest()[:12],
            "session_id": session_id,
            "trace_id": trace_id,
        }
        safe_keys = {"kind", "metric", "job_id", "bytes_processed", "attempt", "error_type", "deleted_count", "duration_ms"}
        entry.update({key: value for key, value in details.items() if key in safe_keys})
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, default=str) + "\n")
