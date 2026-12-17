"""game.py: the rules of the game. Filters, drawing rounds, comparing a guess with the answer, scoring, the daily pick.

No Streamlit and no database writes here, only a pandas DataFrame of the pool in and plain values out.
"""

import difflib
import json
import random
import re
import unicodedata
from dataclasses import asdict, dataclass, replace
from datetime import date

import pandas as pd

MAX_GUESSES = 6  # a round is lost after the 6th wrong guess
MAX_POINTS = MAX_GUESSES  # solved on guess k = 7 - k, so 6 points for a first-guess solve
ROUND_CHOICES = (3, 5, 10)
POOL_PER_ROUND = 3  # a game needs 3 matching shows per round: spares for shows we cannot use
RECENT_ROUNDS = 20  # shows from the last 20 rounds are avoided when the pool allows it

STATUS_CHOICES = ("Any", "Running", "Ended")
RUNTIME_CHOICES = ("Any", "≤ 30 min", "> 30 min")
# Difficulty = how far down the fame ranking (pool.assign_rank) a game may reach. Easy = the 100 best-known shows.
LEVELS = {"Easy": 100, "Medium": 200, "Hard": 500}
DAILY_TOP = LEVELS["Easy"]  # the daily puzzle is always a show everybody could know

# The board shows the episode still zoomed in and zooms out with every wrong guess (index = wrong guesses so far).
# From the 3rd guess on a different still is shown. With fewer stills than indexes, the last one repeats.
ZOOM_BY_WRONG = (3.0, 2.2, 1.6, 1.25, 1.0, 1.0)
STILL_BY_WRONG = (0, 0, 1, 2, 3, 3)
# A text clue appears once this many guesses were wrong: episode title, characters, summary, lead actor.
CLUE_AFTER_WRONG = {"episode": 2, "characters": 3, "summary": 4, "actor": 5}

DAILY_START = date(2026, 12, 1)  # Daily #1


@dataclass(frozen=True)
class Filters:
    """What the player asked for. The defaults mean 'no restriction', so Filters() matches the whole pool."""

    genres: tuple = ()  # a show matches when it has any of these
    year_min: int | None = None
    year_max: int | None = None
    types: tuple = ()
    status: str = "Any"
    countries: tuple = ()  # country codes
    languages: tuple = ()
    runtime: str = "Any"
    top: int | None = None  # only the `top` best-known shows (rank <= top); None = the whole pool

    def to_json(self) -> str:
        return json.dumps(asdict(self))


# The theme buttons on the home page.
PRESETS = {
    "Classics": Filters(year_max=1999),
    "Anime": Filters(types=("Animation",), languages=("Japanese",)),
    "Crime night": Filters(genres=("Crime",)),
}

# Names shown to the player -> the Filters fields that belong to them. Used to find the most restrictive one.
FILTER_FIELDS = {
    "Genres": ("genres",),
    "Era": ("year_min", "year_max"),
    "Type": ("types",),
    "Status": ("status",),
    "Country": ("countries",),
    "Language": ("languages",),
    "Episode length": ("runtime",),
    "Difficulty": ("top",),
}


def pool_frame(conn) -> pd.DataFrame:
    """The whole `shows` table as a DataFrame, with the JSON genres turned into a real list column."""
    df = pd.read_sql("select * from shows", conn)
    df["genre_list"] = df["genres"].apply(json.loads)
    return df


def filter_pool(df: pd.DataFrame, f: Filters) -> pd.DataFrame:
    """The shows that match every active filter. Each filter narrows the result (AND between filters)."""
    mask = pd.Series(True, index=df.index)
    if f.genres:
        wanted = set(f.genres)
        mask &= df["genre_list"].apply(lambda genres: bool(wanted & set(genres)))
    if f.year_min is not None:
        mask &= df["premiered_year"] >= f.year_min
    if f.year_max is not None:
        mask &= df["premiered_year"] <= f.year_max
    if f.types:
        mask &= df["type"].isin(f.types)
    if f.status != "Any":
        mask &= df["status"] == f.status
    if f.countries:
        mask &= df["country_code"].isin(f.countries)
    if f.languages:
        mask &= df["language"].isin(f.languages)
    if f.runtime == "≤ 30 min":
        mask &= df["runtime"] <= 30  # shows without a runtime (NaN) are excluded: comparison is False
    elif f.runtime == "> 30 min":
        mask &= df["runtime"] > 30
    if f.top is not None:
        mask &= df["rank"] <= f.top
    return df[mask]


def pool_count(df: pd.DataFrame, f: Filters) -> int:
    return len(filter_pool(df, f))


def min_pool(rounds: int) -> int:
    return POOL_PER_ROUND * rounds


def most_restrictive_filter(df: pd.DataFrame, f: Filters) -> str | None:
    """The active filter whose removal adds the most shows (None if no filter is active or none would help)."""
    defaults = Filters()
    current = pool_count(df, f)
    best_name, best_gain = None, 0
    for name, field_names in FILTER_FIELDS.items():
        if all(getattr(f, n) == getattr(defaults, n) for n in field_names):
            continue  # this filter is not active
        relaxed = replace(f, **{n: getattr(defaults, n) for n in field_names})
        gain = pool_count(df, relaxed) - current
        if gain > best_gain:
            best_name, best_gain = name, gain
    return best_name


def draw_rounds(df: pd.DataFrame, n: int, recent_ids, rng: random.Random) -> list[int]:
    """n different show ids, random. Shows from `recent_ids` are only used when there are not enough others."""
    ids = sorted(int(i) for i in df["id"])  # sorted first, so a fixed seed gives a fixed result
    recent = set(recent_ids)
    fresh = [i for i in ids if i not in recent]
    stale = [i for i in ids if i in recent]
    rng.shuffle(fresh)
    rng.shuffle(stale)
    return (fresh + stale)[:n]


def points(guesses_used: int, solved: bool) -> int:
    """7 - the number of the guess that was right (6 on the first, 1 on the sixth), nothing if not solved."""
    return MAX_POINTS + 1 - guesses_used if solved else 0


def daily_show_id(df: pd.DataFrame, day: date) -> int | None:
    """Today's show: one of the DAILY_TOP best known, picked by a generator seeded with the date, so everyone gets the same."""
    easy = sorted(int(i) for i in df.loc[df["rank"] <= DAILY_TOP, "id"])
    if not easy:
        return None
    return random.Random(day.isoformat()).choice(easy)


def guess_labels(df: pd.DataFrame) -> dict[int, str]:
    """id -> 'Name (year, country)' for the guess box. Names repeat (The Office US/UK), hence the extras."""
    labels = {}
    for row in df.itertuples():
        # NULL columns arrive as NaN, which is truthy, so `or` alone would not skip them.
        where = next((v for v in (row.country_code, row.network, row.language) if isinstance(v, str) and v), "?")
        labels[int(row.id)] = f"{row.name} ({row.premiered_year}, {where})"
    # Still identical (e.g. two US remakes in the same year)? Add the id so the player can tell them apart.
    counts = pd.Series(list(labels.values())).value_counts()
    return {i: (f"{label} #{i}" if counts[label] > 1 else label) for i, label in labels.items()}



# ==============================================================================================
# v2: guessing. A guess is a show from the pool; the board compares it with the hidden show.
# ==============================================================================================

def _has(value) -> bool:
    """False for None and for the NaN that pandas puts where the database has NULL."""
    return value is not None and not (isinstance(value, float) and value != value)


def _get(row, key):
    """One value of a pool row (dict or pandas Series), None when missing."""
    value = row[key] if key in row else None
    return value if _has(value) else None


def _genre_list(row) -> list:
    """The genres of a pool row: the parsed column from pool_frame, or the JSON text of a raw database row."""
    return list(row["genre_list"]) if "genre_list" in row else json.loads(row["genres"])


@dataclass(frozen=True)
class Cell:
    """One tile of a comparison row. state is match / close / miss; symbol makes it readable without colour."""

    column: str
    text: str  # what the guessed show has
    state: str
    symbol: str  # ✓ match, ≈ close, ✗ miss; for numbers an arrow towards the answer (double arrow = far off)
    note: str  # the same thing in words, for screen readers


def _number_cell(column: str, guess, answer, text: str, near: float, close: float) -> Cell:
    """Premiered and Rating: compare numbers. The arrow points the way to the answer, like higher/lower."""
    if guess is None or answer is None:
        return Cell(column, "–", "miss", "✗", "no data")
    diff = answer - guess
    if abs(diff) <= near:
        return Cell(column, text, "match", "✓", "same" if diff == 0 else "same, within rounding")
    way = "higher" if diff > 0 else "lower"
    if abs(diff) <= close:
        return Cell(column, text, "close", "↑" if diff > 0 else "↓", f"close, the answer is {way}")
    return Cell(column, text, "miss", "↑↑" if diff > 0 else "↓↓", f"far off, the answer is {way}")


def _flag(code: str | None) -> str:
    """'US' -> 🇺🇸 (two regional-indicator letters); nothing for a missing or odd code."""
    if not code or len(code) != 2 or not code.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in code.upper())


def compare(guess, answer) -> list[Cell]:
    """The 7 tiles that tell the player how the guessed show differs from the hidden one.

    guess / answer: rows of the pool (dict or pandas Series). Everything comes from the pool, no API call.
    """
    year_g, year_a = _get(guess, "premiered_year"), _get(answer, "premiered_year")
    rating_g, rating_a = _get(guess, "rating"), _get(answer, "rating")
    cells = [
        _number_cell("Premiered", year_g, year_a, str(year_g), near=0, close=3),
    ]

    genres_g, genres_a = _genre_list(guess), _genre_list(answer)
    shared = [g for g in genres_g if g in genres_a]
    if set(genres_g) == set(genres_a):
        cells.append(Cell("Genres", ", ".join(genres_g) or "–", "match", "✓", "same genres"))
    elif shared:
        # Only the shared genres: that is what the player learns from this tile.
        cells.append(Cell("Genres", ", ".join(shared), "close", "≈", "some genres in common"))
    else:
        cells.append(Cell("Genres", ", ".join(genres_g) or "–", "miss", "✗", "no genre in common"))

    net_g, net_a = _get(guess, "network"), _get(answer, "network")
    code_g, code_a = _get(guess, "country_code"), _get(answer, "country_code")
    if net_g and net_a and net_g.casefold() == net_a.casefold():
        cells.append(Cell("Network", net_g, "match", "✓", "same network"))
    elif code_g and code_g == code_a:
        cells.append(Cell("Network", net_g or "–", "close", "≈", "different network, same country"))
    else:
        cells.append(Cell("Network", net_g or "–", "miss", "✗", "different network"))

    if code_g and code_g == code_a:
        cells.append(Cell("Country", f"{_flag(code_g)} {code_g}", "match", "✓", "same country"))
    else:
        cells.append(Cell("Country", f"{_flag(code_g)} {code_g}".strip() if code_g else "–", "miss", "✗", "different country"))

    type_g, type_a = _get(guess, "type"), _get(answer, "type")
    cells.append(Cell("Type", type_g or "–", "match" if type_g and type_g == type_a else "miss",
                      "✓" if type_g and type_g == type_a else "✗", "same type" if type_g == type_a else "different type"))

    cells.append(_number_cell("Rating", rating_g, rating_a, f"{rating_g:.1f}" if rating_g is not None else "–",
                              near=0.2, close=0.7))

    status_g, status_a = _get(guess, "status"), _get(answer, "status")
    same = bool(status_g) and status_g == status_a
    shown = {"To Be Determined": "TBD", "In Development": "In development"}.get(status_g, status_g or "–")
    cells.append(Cell("Status", shown, "match" if same else "miss", "✓" if same else "✗",
                      "same status" if same else "different status"))
    return cells


def normalize_title(text: str) -> str:
    """Make two spellings of a title comparable: no case, no accents, no punctuation, no leading The/A/An.

    (Postel's law: be liberal in what you accept.) board/board.js has the same function for the
    autocomplete; keep the two in step.
    """
    text = unicodedata.normalize("NFKD", text.replace("&", " and "))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = re.sub(r"[\W_]+", " ", text).strip()
    without_article = re.sub(r"^(the|a|an)\s+", "", text)
    return without_article or text  # a show that is called just "The" keeps its name


def title_index(df: pd.DataFrame) -> list[tuple[int, str]]:
    """(id, normalised name) of every show, most popular first, so a tie goes to the better known show."""
    ranked = df.sort_values(["weight", "id"], ascending=[False, True])
    return [(int(row.id), normalize_title(row.name)) for row in ranked.itertuples()]


def resolve_guess(text: str, index: list[tuple[int, str]]) -> int | None:
    """The show id a typed guess means, or None. Exact after normalising, else the closest spelling (small typos)."""
    wanted = normalize_title(text)
    if not wanted:
        return None
    for show_id, name in index:
        if name == wanted:
            return show_id
    names = [name for _, name in index]
    close = difflib.get_close_matches(wanted, names, n=1, cutoff=0.85)
    return index[names.index(close[0])][0] if close else None


def guess_options(df: pd.DataFrame, labels: dict[int, str]) -> list[list]:
    """[[id, name, label], ...] for the autocomplete, most popular first (the first match in the list wins ties)."""
    ranked = df.sort_values(["weight", "id"], ascending=[False, True])
    return [[int(row.id), row.name, labels[int(row.id)]] for row in ranked.itertuples()]


def daily_number(day: date) -> int:
    """Daily #1 is 2026-12-01. Days before that count as #1, so the number is never zero or negative."""
    return max(1, (day - DAILY_START).days + 1)


SQUARE = {"wrong": "🟥", "skip": "⬛"}


def squares(misses: list[str], solved: bool) -> str:
    """One emoji per guess made: 🟥 a wrong guess, ⬛ a skip, 🟩 the solved guess. Unused guesses show nothing.

    misses: "wrong" or "skip" for every guess that was not the answer, in order.
    """
    return "".join(SQUARE[m] for m in misses) + ("🟩" if solved else "")


def _title(daily_no: int | None) -> str:
    return "Clue by Clue" + (f" #{daily_no}" if daily_no else "")


def result_line(misses: list[str], solved: bool, daily_no: int | None = None) -> str:
    """The shareable line, e.g. 'Clue by Clue #12  ⬛🟥⬛🟩  4/6'."""
    used = len(misses) + (1 if solved else 0)
    return f"{_title(daily_no)}  {squares(misses, solved)}  {used if solved else 'X'}/{MAX_GUESSES}"


def saved_guesses(misses: list[str], solved: bool) -> list[dict]:
    """The guesses of a finished round reopened from the database, for the board: no names or comparison tiles
    (only the kind of miss was saved), so every slot becomes a thin bar."""
    guesses = [{"id": None, "name": "", "skipped": m == "skip", "correct": False, "cells": []} for m in misses]
    if solved:
        guesses.append({"id": None, "name": "", "skipped": False, "correct": True, "cells": []})
    return guesses


def plain_result_line(guesses_used: int, solved: bool, daily_no: int | None = None) -> str:
    """The line without squares, for a daily game saved before the squares were stored (only the count is known)."""
    return f"{_title(daily_no)}  {guesses_used if solved else 'X'}/{MAX_GUESSES}"


def game_result_text(rounds: list[str], total: int, maximum: int) -> str:
    """Share text for a whole custom game: the score, then the squares of every round (no show names, no spoilers)."""
    return "\n".join([f"Clue by Clue  {total}/{maximum}", *rounds])
