"""pool.py: pool rules, flattening, difficulty tiers, storage, snapshot and the details cache. All offline."""

import json
from pathlib import Path

import pytest

import db
import pool

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE_ROWS = json.loads((FIXTURES / "sample_pool.json").read_text(encoding="utf-8"))


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def conn():
    return db.connect(":memory:")


def good_show(**changes):
    """A minimal API show that passes every pool rule; tests break one rule at a time."""
    show = {
        "id": 1, "name": "X", "type": "Scripted", "language": "English", "genres": ["Drama"], "status": "Ended",
        "runtime": None, "averageRuntime": 45, "premiered": "2010-05-01", "ended": None, "rating": {"average": 8.0},
        "weight": 95, "network": None, "webChannel": {"name": "Netflix", "country": None},
        "image": {"medium": "m", "original": "o"}, "summary": "<p>x</p>", "url": "https://www.tvmaze.com/shows/1/x",
    }
    return {**show, **changes}


# --- show_to_row -------------------------------------------------------------
@pytest.mark.parametrize("show_id", [169, 2993, 153])
def test_show_to_row_matches_the_sample_pool_rows(show_id, monkeypatch):
    """The real flattening gives the same columns and values as the stand-in used to make the fixtures."""
    monkeypatch.setattr(pool, "MIN_WEIGHT", 80)  # the fixtures were picked with the first rule (Utopia has weight 87)
    row = pool.show_to_row(fixture(f"details_{show_id}.json"))
    expected = next(r for r in SAMPLE_ROWS if r["id"] == show_id)
    assert list(row) == pool.COLUMNS
    assert list(row) == list(expected)
    ignore = {"rank", "updated_at"}
    assert {k: v for k, v in row.items() if k not in ignore} == {k: v for k, v in expected.items() if k not in ignore}


def test_streaming_show_uses_web_channel_and_average_runtime():
    row = pool.show_to_row(good_show())
    assert row["network"] == "Netflix"
    assert row["country_code"] is None  # webChannel without country
    assert row["runtime"] == 45
    assert row["premiered_year"] == 2010
    assert row["genres"] == '["Drama"]'


@pytest.mark.parametrize(
    "change",
    [
        {"weight": pool.MIN_WEIGHT - 1}, {"weight": None}, {"image": None}, {"summary": None}, {"summary": ""},
        {"premiered": None}, {"type": "Variety"}, {"type": "News"},
    ],
)
def test_show_to_row_rejects_shows_that_break_a_rule(change):
    assert pool.show_to_row(good_show(**change)) is None


def test_show_to_row_accepts_the_boundary_weight():
    assert pool.show_to_row(good_show(weight=pool.MIN_WEIGHT)) is not None


def test_missing_rating_becomes_none():
    assert pool.show_to_row(good_show(rating={"average": None}))["rating"] is None


# --- difficulty --------------------------------------------------------------
def fake_rows(n):
    return [{"id": i, "weight": 100 - i % 20, "rating": 7.0, "language": "English", "premiered_year": 2000,
             "ended": "2005-01-01"} for i in range(n)]


def test_rank_is_1_to_n_without_gaps():
    rows = pool.assign_rank(fake_rows(20))
    assert sorted(r["rank"] for r in rows) == list(range(1, 21))


def test_higher_weight_is_never_ranked_lower():
    rows = pool.assign_rank(fake_rows(20))
    by_weight = sorted(rows, key=lambda r: -r["weight"])
    ranks = [r["rank"] for r in by_weight]
    assert ranks == sorted(ranks)


def test_tiebreaks_rating_english_and_years_on_air():
    base = {"id": 1, "weight": 90, "rating": 7.0, "language": "English", "premiered_year": 2000, "ended": "2002-05-01"}
    assert pool.difficulty_score({**base, "rating": 9.0}) > pool.difficulty_score(base)
    assert pool.difficulty_score({**base, "language": "Korean"}) < pool.difficulty_score(base)
    assert pool.difficulty_score({**base, "ended": "2009-05-01"}) > pool.difficulty_score(base)
    assert pool.difficulty_score({**base, "rating": None}) < pool.difficulty_score(base)  # no crash on null
    assert pool.difficulty_score({**base, "ended": "2040-01-01"}) == pool.difficulty_score({**base, "ended": "2020-01-01"})  # capped


def test_running_show_counts_years_up_to_today():
    row = {"premiered_year": 2000, "ended": None}
    assert pool.years_on_air(row) >= 26


def test_rank_is_deterministic():
    first = [r["rank"] for r in pool.assign_rank(fake_rows(50))]
    second = [r["rank"] for r in pool.assign_rank(list(reversed(fake_rows(50))))[::-1]]
    assert first == second


# --- storage -------------------------------------------------------------------
def test_save_pool_inserts_and_then_updates(conn):
    pool.save_pool(conn, SAMPLE_ROWS)
    assert conn.execute("select count(*) from shows").fetchone()[0] == 60
    changed = dict(SAMPLE_ROWS[0], name="Renamed", weight=81)
    pool.save_pool(conn, [changed])  # same id: update, no duplicate and no error
    assert conn.execute("select count(*) from shows").fetchone()[0] == 60
    row = conn.execute("select name, weight, updated_at from shows where id = ?", (changed["id"],)).fetchone()
    assert (row["name"], row["weight"]) == ("Renamed", 81)
    assert row["updated_at"]  # stamped on save


def test_snapshot_round_trip(conn, tmp_path):
    pool.save_pool(conn, SAMPLE_ROWS)
    path = tmp_path / "snap.json"
    assert pool.write_snapshot(conn, path) == 60
    assert "updated_at" not in path.read_text(encoding="utf-8")

    other = db.connect(":memory:")
    assert pool.load_snapshot(other, path) == 60
    a = conn.execute("select * from shows where id = 169").fetchone()
    b = other.execute("select * from shows where id = 169").fetchone()
    assert {k: a[k] for k in a.keys() if k != "updated_at"} == {k: b[k] for k in b.keys() if k != "updated_at"}


def test_ensure_pool_loads_snapshot_only_when_empty(conn, tmp_path):
    pool.save_pool(conn, SAMPLE_ROWS)
    path = tmp_path / "snap.json"
    pool.write_snapshot(conn, path)

    empty = db.connect(":memory:")
    assert pool.ensure_pool(empty, path) == 60  # was empty: loaded
    empty.execute("delete from shows where id = 169")
    assert pool.ensure_pool(empty, path) == 59  # not empty: left alone


def test_ensure_pool_without_snapshot_returns_zero(conn, tmp_path):
    assert pool.ensure_pool(conn, tmp_path / "missing.json") == 0


# --- get_details -----------------------------------------------------------------
class FakeApi:
    def __init__(self):
        self.calls = []

    def get_show_details(self, show_id):
        self.calls.append(("details", show_id))
        return fixture(f"details_{show_id}.json")

    def get_akas(self, show_id):
        self.calls.append(("akas", show_id))
        return fixture(f"akas_{show_id}.json")


def test_get_details_fetches_once_then_uses_the_cache(conn):
    pool.save_pool(conn, SAMPLE_ROWS)
    api = FakeApi()
    details, akas = pool.get_details(conn, 169, api=api)
    assert details["name"] == "Breaking Bad"
    assert "cast" in details["_embedded"] and "episodes" in details["_embedded"]
    assert akas == fixture("akas_169.json")
    assert api.calls == [("details", 169), ("akas", 169)]

    again = pool.get_details(conn, 169, api=api)  # second call: no new API calls
    assert again == (details, akas)
    assert len(api.calls) == 2
    assert conn.execute("select count(*) from show_details").fetchone()[0] == 1


def test_failed_fetch_leaves_nothing_in_the_cache(conn):
    pool.save_pool(conn, SAMPLE_ROWS)

    class Broken(FakeApi):
        def get_akas(self, show_id):
            raise RuntimeError("API down")

    with pytest.raises(RuntimeError):
        pool.get_details(conn, 169, api=Broken())
    assert conn.execute("select count(*) from show_details").fetchone()[0] == 0


# --- build_pool.build --------------------------------------------------------------
class FakePagesApi:
    """Two pages of shows, then 404 (None), like the real /shows pagination."""

    def __init__(self):
        self.pages = [
            [good_show(id=1), good_show(id=2, weight=10)],  # id 2 is too unpopular
            [good_show(id=3, type="Sports")],               # wrong type
        ]

    def get_shows_page(self, page):
        return self.pages[page] if page < len(self.pages) else None


def test_build_stops_at_404_and_keeps_only_good_shows(conn):
    import build_pool

    rows = build_pool.build(conn, FakePagesApi(), log=lambda message: None)
    assert [r["id"] for r in rows] == [1]
    assert conn.execute("select id, rank from shows").fetchall()[0]["rank"] == 1
    assert "Easy" in build_pool.summary(rows)


def test_build_respects_max_pages(conn):
    import build_pool

    api = FakePagesApi()
    api.pages[1] = [good_show(id=3)]
    rows = build_pool.build(conn, api, max_pages=1, log=lambda message: None)
    assert [r["id"] for r in rows] == [1]


def test_old_database_without_rank_gets_the_column_and_ranks(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    old_schema = (Path(db.__file__).parent / "schema.sql").read_text().replace("rank integer,", "difficulty text,")
    old = sqlite3.connect(path)
    old.executescript(old_schema)  # the schema as it was before the rank column
    old.execute("insert into shows (id, name, genres, difficulty) values (169, 'Breaking Bad', '[]', 'easy')")
    old.commit()
    old.close()
    snapshot = tmp_path / "snap.json"
    snapshot.write_text(json.dumps([{**r, "rank": i} for i, r in enumerate(SAMPLE_ROWS, 1)]), encoding="utf-8")

    conn = db.connect(path)
    pool.ensure_pool(conn, snapshot)
    assert conn.execute("select count(*) from shows where rank is null").fetchone()[0] == 0
