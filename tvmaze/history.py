"""history.py: save finished games and rounds, and read them back for the stats page and the daily streak.

Only games with a finished_at timestamp count anywhere: a game the player walked away from is ignored.

v2 note: the column `rounds.clues_used` now stores the number of guesses used (1..6). The schema is unchanged,
only the meaning moved from "clues visible" to "guesses made".
"""

import json
from datetime import date, datetime, timedelta

from game import MAX_GUESSES


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def start_game(conn, mode: str, rounds_planned: int, filters_json: str | None = None, daily_date: str | None = None) -> int:
    """Create the games row and return its id."""
    cursor = conn.execute(
        "insert into games (mode, daily_date, filters_json, rounds_planned, started_at) values (?, ?, ?, ?, ?)",
        (mode, daily_date, filters_json, rounds_planned, _now()),
    )
    conn.commit()
    return cursor.lastrowid


def save_round(conn, game_id: int, round_no: int, show_id: int, guesses_used: int, solved: bool,
               wrong_guesses: int, points: int) -> None:
    conn.execute(
        "insert into rounds (game_id, round_no, show_id, clues_used, solved, wrong_guesses, points) "
        "values (?, ?, ?, ?, ?, ?, ?)",
        (game_id, round_no, show_id, guesses_used, int(solved), wrong_guesses, points),
    )
    conn.commit()


def finish_game(conn, game_id: int) -> int:
    """Close the game: its score is the sum of its rounds. Returns the score."""
    score = conn.execute("select coalesce(sum(points), 0) from rounds where game_id = ?", (game_id,)).fetchone()[0]
    conn.execute("update games set score = ?, finished_at = ? where id = ?", (score, _now(), game_id))
    conn.commit()
    return score


def daily_game(conn, day: date):
    """The finished daily game of that day with its round (one row), or None if it was not played yet."""
    return conn.execute(
        "select g.id, g.score, r.show_id, r.clues_used as guesses_used, r.solved, r.wrong_guesses, r.points, g.filters_json "
        "from games g join rounds r on r.game_id = g.id "
        "where g.mode = 'daily' and g.daily_date = ? and g.finished_at is not null",
        (day.isoformat(),),
    ).fetchone()


def daily_misses_json(misses: list[str]) -> str:
    """What a daily game stores in games.filters_json (unused for daily games, which have no filters): which of the
    missed guesses were wrong and which were skips, so the result line can be rebuilt after a reload."""
    return json.dumps({"misses": misses})


def daily_misses(row) -> list[str] | None:
    """The misses saved with a daily game, or None for a game saved without them."""
    try:
        return json.loads(row["filters_json"])["misses"]
    except (TypeError, KeyError, ValueError):
        return None


def recent_show_ids(conn, limit: int = 20) -> list[int]:
    """Shows of the last `limit` rounds, so new games can avoid them."""
    rows = conn.execute("select show_id from rounds order by id desc limit ?", (limit,)).fetchall()
    return [r["show_id"] for r in rows]


def stats(conn) -> dict:
    """Everything the stats page shows. Empty history gives games_played == 0 and zeros elsewhere."""
    games_played = conn.execute("select count(*) from games where finished_at is not null").fetchone()[0]
    rounds = conn.execute(
        "select r.clues_used, r.solved from rounds r join games g on g.id = r.game_id where g.finished_at is not null"
    ).fetchall()
    solved_guesses = [r["clues_used"] for r in rounds if r["solved"]]

    # How many rounds were solved on exactly guess k (k = 1..6), plus the rounds nobody solved.
    solved_at = {k: solved_guesses.count(k) for k in range(1, MAX_GUESSES + 1)}
    best = conn.execute("select max(score) from games where finished_at is not null").fetchone()[0]
    last_games = conn.execute(
        "select finished_at, mode, rounds_planned, score from games where finished_at is not null "
        "order by finished_at desc, id desc limit 10"
    ).fetchall()

    return {
        "games_played": games_played,
        "rounds_played": len(rounds),
        "rounds_solved": len(solved_guesses),
        "avg_guesses_to_solve": sum(solved_guesses) / len(solved_guesses) if solved_guesses else 0.0,
        "first_guess_solves": solved_guesses.count(1),
        "best_score": best or 0,
        "solved_at": solved_at,
        "unsolved": len(rounds) - len(solved_guesses),
        "last_games": [dict(g) for g in last_games],
    }


def daily_played(conn, day: date) -> bool:
    return daily_game(conn, day) is not None


def streaks(conn, today: date) -> tuple[int, int]:
    """(current streak, best streak) of consecutive days with a solved daily puzzle.

    The current streak may end today or yesterday: someone who has not played yet today still has their streak.
    """
    rows = conn.execute(
        "select distinct g.daily_date from games g join rounds r on r.game_id = g.id "
        "where g.mode = 'daily' and g.finished_at is not null and r.solved = 1"
    ).fetchall()
    days = {date.fromisoformat(r["daily_date"]) for r in rows}
    played_today = daily_played(conn, today)

    best = run = 0
    for day in sorted(days):
        run = run + 1 if day - timedelta(days=1) in days else 1
        best = max(best, run)

    current = 0
    if played_today and today not in days:
        return 0, best  # today's puzzle was played and lost: the streak is over
    day = today if today in days else today - timedelta(days=1)
    while day in days:
        current += 1
        day -= timedelta(days=1)
    return current, best
