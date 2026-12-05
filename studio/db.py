"""SQLite connection + numbered-migration runner.

Migrations are plain SQL files in migrations/ named NNN_description.sql.
Each one runs once, in order; the applied version is kept in PRAGMA user_version.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from studio.config import DB_PATH, ROOT

MIGRATIONS_DIR = ROOT / "migrations"


def connect(path: Path | str = DB_PATH) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        # WAL lets the web app read while a worker writes.
        conn.execute("PRAGMA journal_mode = WAL")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> int:
    """Apply any migrations newer than the DB's user_version. Returns the new version."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    for path in sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql")):
        version = int(path.name[:3])
        if version <= current:
            continue
        # executescript commits on its own, so the version bump goes in the same script.
        conn.executescript(f"{path.read_text()}\nPRAGMA user_version = {version};")
        current = version
    return current
