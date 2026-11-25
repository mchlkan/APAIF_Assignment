"""SQLite connection for the whole project.

One local file holds the show pool, the API cache and the play history. Every connection runs
schema.sql first, so a fresh clone works without a separate setup step.
"""

import os
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA_PATH = HERE / "schema.sql"
DEFAULT_DB_PATH = HERE / "data" / "tvmaze.db"


def db_path() -> Path | str:
    """The database file: TVMAZE_DB_PATH if set (tests, the checker), else data/tvmaze.db next to this file."""
    return os.getenv("TVMAZE_DB_PATH") or DEFAULT_DB_PATH


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Open (and if needed create) the database and make sure all tables exist.

    path=":memory:" gives a throwaway database, which is what the tests use.
    """
    path = path or db_path()
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: Streamlit may reuse a cached connection from another thread.
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row  # rows behave like dicts: row["name"]
    conn.execute("pragma foreign_keys = on")  # SQLite ignores foreign keys unless asked
    init(conn)
    return conn


def init(conn: sqlite3.Connection) -> None:
    """Create any missing tables. Safe to run on every start."""
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.commit()
