"""SQLite-история проверок.

Файл базы создаётся при старте. Очистка удаляет только строки этой таблицы.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS diagnostic_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    disk_name TEXT NOT NULL,
    mountpoint TEXT NOT NULL DEFAULT '',
    total_bytes INTEGER NOT NULL,
    free_bytes INTEGER NOT NULL,
    percent REAL NOT NULL,
    status TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'real'
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def init_db(db_path: str) -> None:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open_db(db_path) as conn:
        conn.executescript(SCHEMA)


@contextmanager
def open_db(db_path: str) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def save_disk_history(db_path: str, report: dict, source: str = "real") -> int:
    """Сохраняет по строке на каждый успешно прочитанный раздел."""
    if source not in {"real", "demo"}:
        raise ValueError("Недопустимый источник истории")

    created = utc_now()
    rows: list[tuple] = []
    for part in report.get("partitions", []):
        if part.get("error") or part.get("total_bytes") is None or part.get("free_bytes") is None:
            continue
        percent = round(float(part["percent"]), 1)
        rows.append(
            (
                created,
                str(part.get("device") or part.get("mountpoint") or "раздел"),
                str(part.get("mountpoint") or ""),
                int(part["total_bytes"]),
                int(part["free_bytes"]),
                percent,
                str(part.get("status") or "normal"),
                source,
            )
        )
    if not rows:
        return 0

    with open_db(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO diagnostic_history (
                created_at, disk_name, mountpoint, total_bytes,
                free_bytes, percent, status, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
    return len(rows)


def list_history(db_path: str, limit: int = 500) -> list[dict]:
    capped = max(1, min(int(limit), 500))
    with open_db(db_path) as conn:
        cursor = conn.execute(
            """
            SELECT id, created_at, disk_name, mountpoint, total_bytes,
                   free_bytes, percent, status, source
            FROM diagnostic_history
            ORDER BY id DESC
            LIMIT ?
            """,
            (capped,),
        )
        fetched = cursor.fetchall()

    items: list[dict] = []
    for row in fetched:
        items.append(
            {
                "id": row["id"],
                "created_at": row["created_at"],
                "disk_name": row["disk_name"],
                "mountpoint": row["mountpoint"],
                "total_bytes": row["total_bytes"],
                "free_bytes": row["free_bytes"],
                "percent": round(float(row["percent"]), 1),
                "status": row["status"],
                "source": row["source"],
            }
        )
    return items


def clear_history(db_path: str) -> int:
    """Удаляет только строки diagnostic_history."""
    with open_db(db_path) as conn:
        cursor = conn.execute("DELETE FROM diagnostic_history")
        return int(cursor.rowcount)
