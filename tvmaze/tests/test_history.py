"""history.py: saving games and rounds, stats and daily streaks, on an in-memory database."""

from datetime import date

import pytest

import db
import history


@pytest.fixture
def conn():
    return db.connect(":memory:")


def play(conn, rounds, mode="custom", daily_date=None):
    """Save a finished game; rounds = list of (guesses_used, solved). Returns the game id."""
    game_id = history.start_game(conn, mode, len(rounds), daily_date=daily_date)
    for n, (clues, solved) in enumerate(rounds, start=1):
        history.save_round(conn, game_id, n, 100 + n, clues, solved, wrong_guesses=clues - 1, points=7 - clues if solved else 0)
    history.finish_game(conn, game_id)
    return game_id


def test_empty_history(conn):
    s = history.stats(conn)
    assert s["games_played"] == 0 and s["best_score"] == 0 and s["avg_guesses_to_solve"] == 0.0
    assert history.streaks(conn, date(2026, 11, 25)) == (0, 0)
    assert history.daily_game(conn, date(2026, 11, 25)) is None


def test_finish_game_sums_round_points(conn):
    game_id = play(conn, [(1, True), (4, True), (6, False)])
    assert conn.execute("select score from games where id = ?", (game_id,)).fetchone()[0] == 6 + 3


def test_stats(conn):
    play(conn, [(1, True), (3, True), (6, False)])  # 6 + 4 = 10
    play(conn, [(1, True), (5, True)])  # 6 + 2 = 8
    s = history.stats(conn)
    assert s["games_played"] == 2
    assert s["rounds_played"] == 5 and s["rounds_solved"] == 4
    assert s["first_guess_solves"] == 2
    assert s["avg_guesses_to_solve"] == pytest.approx((1 + 3 + 1 + 5) / 4)
    assert s["best_score"] == 10
    assert s["solved_at"][1] == 2 and s["solved_at"][3] == 1 and s["solved_at"][5] == 1 and s["solved_at"][2] == 0
    assert s["unsolved"] == 1
    assert [g["score"] for g in s["last_games"]] == [8, 10]  # newest first


def test_unfinished_games_are_ignored(conn):
    game_id = history.start_game(conn, "custom", 3)
    history.save_round(conn, game_id, 1, 169, 1, True, 0, 10)  # never finished
    assert history.stats(conn)["games_played"] == 0
    assert history.stats(conn)["rounds_played"] == 0


def test_last_games_is_capped_at_ten(conn):
    for _ in range(12):
        play(conn, [(1, True)])
    assert len(history.stats(conn)["last_games"]) == 10


def test_daily_game_lookup(conn):
    play(conn, [(2, True)], mode="daily", daily_date="2026-11-25")
    found = history.daily_game(conn, date(2026, 11, 25))
    assert found["solved"] == 1 and found["guesses_used"] == 2 and found["points"] == 5
    assert history.daily_game(conn, date(2026, 11, 24)) is None


def test_only_one_daily_game_per_day(conn):
    import sqlite3

    play(conn, [(2, True)], mode="daily", daily_date="2026-11-25")
    with pytest.raises(sqlite3.IntegrityError):  # the unique index from schema.sql
        history.start_game(conn, "daily", 1, daily_date="2026-11-25")


def test_recent_show_ids_newest_first(conn):
    play(conn, [(1, True), (1, True), (1, True)])  # shows 101, 102, 103
    assert history.recent_show_ids(conn, limit=2) == [103, 102]


def daily(conn, *days):
    for d in days:
        play(conn, [(3, True)], mode="daily", daily_date=d)


def test_streak_counts_consecutive_days_ending_today(conn):
    daily(conn, "2026-11-23", "2026-11-24", "2026-11-25")
    assert history.streaks(conn, date(2026, 11, 25)) == (3, 3)


def test_streak_survives_until_the_day_is_over(conn):
    daily(conn, "2026-11-23", "2026-11-24")  # not played today yet
    assert history.streaks(conn, date(2026, 11, 25)) == (2, 2)


def test_streak_breaks_after_a_missed_day(conn):
    daily(conn, "2026-11-20", "2026-11-21", "2026-11-22")
    assert history.streaks(conn, date(2026, 11, 25)) == (0, 3)  # best stays, current is gone


def test_best_streak_is_the_longest_run(conn):
    daily(conn, "2026-11-01", "2026-11-02", "2026-11-03", "2026-11-10", "2026-11-11")
    assert history.streaks(conn, date(2026, 11, 11)) == (2, 3)


def test_lost_daily_does_not_count_for_streak(conn):
    daily(conn, "2026-11-23")
    play(conn, [(6, False)], mode="daily", daily_date="2026-11-24")
    assert history.streaks(conn, date(2026, 11, 24)) == (0, 1)


def test_daily_game_keeps_wrong_guesses_and_skips_apart(conn):
    game_id = history.start_game(conn, "daily", 1, filters_json=history.daily_misses_json(["skip", "wrong"]),
                                 daily_date="2026-11-25")
    history.save_round(conn, game_id, 1, 169, 3, True, 2, 4)
    history.finish_game(conn, game_id)
    found = history.daily_game(conn, date(2026, 11, 25))
    assert history.daily_misses(found) == ["skip", "wrong"]


def test_daily_game_saved_without_misses_gives_none(conn):
    play(conn, [(2, True)], mode="daily", daily_date="2026-11-25")
    assert history.daily_misses(history.daily_game(conn, date(2026, 11, 25))) is None
