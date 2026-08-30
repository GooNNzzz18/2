from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any


class HistoryStore:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    input_file TEXT NOT NULL,
                    output_file TEXT NOT NULL,
                    profile TEXT NOT NULL,
                    parameters TEXT NOT NULL,
                    status TEXT NOT NULL,
                    duration_seconds REAL,
                    error TEXT,
                    log TEXT NOT NULL DEFAULT ''
                )
            """)

    def start(self, input_file: str, output_file: str, profile: str,
              parameters: dict[str, Any]) -> int:
        with self._lock, closing(self._connect()) as db, db:
            cursor = db.execute(
                "INSERT INTO runs(started_at,input_file,output_file,profile,parameters,status) "
                "VALUES(?,?,?,?,?,?)",
                (datetime.now().isoformat(timespec="seconds"), input_file, output_file,
                 profile, json.dumps(parameters, ensure_ascii=False), "Выполняется"),
            )
            return int(cursor.lastrowid)

    def finish(self, run_id: int, status: str, duration: float,
               error: str = "", log: str = "") -> None:
        with self._lock, closing(self._connect()) as db, db:
            db.execute(
                "UPDATE runs SET finished_at=?,status=?,duration_seconds=?,error=?,log=? WHERE id=?",
                (datetime.now().isoformat(timespec="seconds"), status, duration, error, log, run_id),
            )

    def list(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as db, db:
            rows = db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def get(self, run_id: int) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as db, db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

