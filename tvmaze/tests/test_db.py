"""db.py: the schema is created on connect, repeatable, and the fixture rows fit the shows table."""

import json
import sqlite3
from pathlib import Path

import pytest

import db

FIXTURES = Path(__file__).parent / "fixtures"


def test_connect_creates_all_tables():
    conn = db.connect(":memory:")
    tables = {r["name"] for r in conn.execute("select name from sqlite_master where type = 'table'")}
    assert {"shows", "show_details", "games", "rounds"} <= tables


def test_init_is_repeatable(tmp_path):
    path = tmp_path / "t.db"
    db.connect(path).close()
    conn = db.connect(path)  # second start on the same file must not fail
    db.init(conn)
    assert conn.execute("select count(*) from shows").fetchone()[0] == 0


def test_env_var_overrides_path(tmp_path, monkeypatch):
    target = tmp_path / "sub" / "env.db"
    monkeypatch.setenv("TVMAZE_DB_PATH", str(target))
    db.connect().close()
    assert target.exists()  # parent folder created too


def test_sample_pool_fits_shows_table():
    conn = db.connect(":memory:")
    rows = json.loads((FIXTURES / "sample_pool.json").read_text(encoding="utf-8"))
    columns = rows[0].keys()
    conn.executemany(
        f"insert into shows ({', '.join(columns)}) values ({', '.join(':' + c for c in columns)})", rows
    )
    assert conn.execute("select count(*) from shows").fetchone()[0] == 60
    assert conn.execute("select name from shows where id = 169").fetchone()["name"] == "Breaking Bad"


def test_only_one_daily_game_per_day():
    conn = db.connect(":memory:")
    insert = "insert into games (mode, daily_date, rounds_planned, started_at) values (?, ?, 1, 'now')"
    conn.execute(insert, ("daily", "2026-11-25"))
    conn.execute(insert, ("custom", None))
    conn.execute(insert, ("custom", None))  # custom games have no date limit
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, ("daily", "2026-11-25"))
