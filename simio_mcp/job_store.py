from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class JobStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """
                create table if not exists jobs (
                    job_id text primary key,
                    updated_at text not null,
                    payload text not null
                )
                """
            )

    def save(self, payload: dict[str, Any]) -> None:
        job_id = str(payload["job_id"])
        updated_at = datetime.now(timezone.utc).isoformat()
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                "insert or replace into jobs (job_id, updated_at, payload) values (?, ?, ?)",
                (job_id, updated_at, body),
            )

    def load(self) -> list[dict[str, Any]]:
        with sqlite3.connect(self.path) as conn:
            rows = conn.execute("select payload from jobs order by updated_at, job_id").fetchall()
        payloads = []
        for (body,) in rows:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                payloads.append(payload)
        return payloads
