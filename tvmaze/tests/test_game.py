"""game.py: filters, counts, drawing, scoring, the daily pick and the guess labels (fixed seeds and dates)."""

import json
import random
from datetime import date
from pathlib import Path

import pytest

import db
import game
from game import Filters

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def df():
    conn = db.connect(":memory:")
    rows = json.loads((FIXTURES / "sample_pool.json").read_text(encoding="utf-8"))
    columns = rows[0].keys()
    conn.executemany(
        f"insert into shows ({', '.join(columns)}) values ({', '.join(':' + c for c in columns)})", rows
    )
    return game.pool_frame(conn)


# --- filters ---------------------------------------------------------------------------------

def test_no_filters_matches_everything(df):
    assert game.pool_count(df, Filters()) == len(df) == 60


def test_genre_filter_is_any_of(df):
    wanted = {"Comedy", "Horror"}
    result = game.filter_pool(df, Filters(genres=tuple(wanted)))
    assert 0 < len(result) < len(df)
    assert all(wanted & set(g) for g in result["genre_list"])


def test_era_filter_is_inclusive(df):
    result = game.filter_pool(df, Filters(year_min=2010, year_max=2015))
    assert len(result) > 0 and result["premiered_year"].between(2010, 2015).all()


def test_type_status_country_language_filters(df):
    assert set(game.filter_pool(df, Filters(types=("Animation",)))["type"]) == {"Animation"}
    assert set(game.filter_pool(df, Filters(status="Ended"))["status"]) == {"Ended"}
    assert set(game.filter_pool(df, Filters(countries=("CA", "JP")))["country_code"]) <= {"CA", "JP"}
    assert set(game.filter_pool(df, Filters(languages=("Japanese",)))["language"]) == {"Japanese"}


def test_runtime_filter(df):
    short = game.filter_pool(df, Filters(runtime="≤ 30 min"))
    long = game.filter_pool(df, Filters(runtime="> 30 min"))
    assert (short["runtime"] <= 30).all() and (long["runtime"] > 30).all()
    assert len(short) + len(long) <= len(df)  # shows without a runtime match neither


def test_difficulty_filter_is_case_insensitive_on_the_label(df):
    assert len(game.filter_pool(df, Filters(difficulty="Easy"))) == 20
    assert len(game.filter_pool(df, Filters(difficulty="Hard"))) == 20


def test_filters_combine_with_and(df):
    both = game.pool_count(df, Filters(difficulty="Easy", status="Ended"))
    assert both <= game.pool_count(df, Filters(difficulty="Easy"))
    assert both <= game.pool_count(df, Filters(status="Ended"))


def test_filters_round_trip_to_json():
    f = Filters(genres=("Drama",), year_min=1990)
    assert json.loads(f.to_json())["genres"] == ["Drama"]


def test_most_restrictive_filter(df):
    f = Filters(difficulty="Easy", status="Ended", countries=("JP",))
    # Removing the country filter adds the most shows (only 3 are Japanese).
    assert game.most_restrictive_filter(df, f) == "Country"


def test_most_restrictive_filter_none_when_nothing_active(df):
    assert game.most_restrictive_filter(df, Filters()) is None


def test_min_pool_is_three_per_round():
    assert [game.min_pool(r) for r in (3, 5, 10)] == [9, 15, 30]


# --- drawing ---------------------------------------------------------------------------------

def test_draw_is_reproducible_and_without_repeats(df):
    a = game.draw_rounds(df, 10, [], random.Random(1))
    b = game.draw_rounds(df, 10, [], random.Random(1))
    assert a == b and len(set(a)) == 10


def test_draw_avoids_recent_shows(df):
    recent = [int(i) for i in df["id"][:50]]
    drawn = game.draw_rounds(df, 10, recent, random.Random(2))
    assert not set(drawn) & set(recent)  # 10 not-recent shows exist, so none of the recent ones are used


def test_draw_falls_back_to_recent_when_pool_is_small(df):
    recent = [int(i) for i in df["id"]]  # everything counts as recent
    assert len(game.draw_rounds(df, 5, recent, random.Random(3))) == 5


def test_draw_never_returns_more_than_the_pool(df):
    assert len(game.draw_rounds(df.head(4), 10, [], random.Random(0))) == 4


# --- scoring ---------------------------------------------------------------------------------

@pytest.mark.parametrize("clues, solved, expected", [(1, True, 10), (2, True, 9), (10, True, 1), (5, False, 0)])
def test_points(clues, solved, expected):
    assert game.points(clues, solved) == expected


# --- daily -----------------------------------------------------------------------------------

def test_daily_show_is_stable_and_easy(df):
    day = date(2026, 11, 25)
    pick = game.daily_show_id(df, day)
    assert pick == game.daily_show_id(df, day)
    assert df.loc[df["id"] == pick, "difficulty"].iloc[0] == "easy"


def test_daily_show_changes_over_days(df):
    picks = {game.daily_show_id(df, date(2026, 11, d)) for d in range(1, 31)}
    assert len(picks) > 5


def test_daily_show_without_easy_shows_is_none(df):
    assert game.daily_show_id(df[df["difficulty"] != "easy"], date(2026, 11, 25)) is None


# --- guess labels ----------------------------------------------------------------------------

def test_guess_label_format(df):
    labels = game.guess_labels(df)
    assert labels[169] == "Breaking Bad (2008, US)"
    assert labels[2993] == "Stranger Things (2016, Netflix)"  # no country: network instead


def test_guess_labels_are_unique_even_for_duplicates(df):
    twin = df[df["id"] == 169].copy()
    twin["id"] = 99999
    labels = game.guess_labels(__import__("pandas").concat([df, twin]))
    assert len(set(labels.values())) == len(labels)
    assert labels[99999] != labels[169]
