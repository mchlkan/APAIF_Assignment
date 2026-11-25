"""game.py: the rules of the game. Filters, drawing rounds, scoring, the daily pick.

No Streamlit and no database writes here, only a pandas DataFrame of the pool in and plain values out.
"""

import json
import random
from dataclasses import asdict, dataclass, replace
from datetime import date

import pandas as pd

MAX_POINTS = 10  # solved on the first clue; solved with k clues visible = 11 - k
ROUND_CHOICES = (3, 5, 10)
POOL_PER_ROUND = 3  # a game needs 3 matching shows per round: spares for shows we cannot use
RECENT_ROUNDS = 20  # shows from the last 20 rounds are avoided when the pool allows it

STATUS_CHOICES = ("Any", "Running", "Ended")
RUNTIME_CHOICES = ("Any", "≤ 30 min", "> 30 min")
DIFFICULTY_CHOICES = ("Any", "Easy", "Medium", "Hard")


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
    difficulty: str = "Any"

    def to_json(self) -> str:
        return json.dumps(asdict(self))


# Names shown to the player -> the Filters fields that belong to them. Used to find the most restrictive one.
FILTER_FIELDS = {
    "Genres": ("genres",),
    "Era": ("year_min", "year_max"),
    "Type": ("types",),
    "Status": ("status",),
    "Country": ("countries",),
    "Language": ("languages",),
    "Episode length": ("runtime",),
    "Difficulty": ("difficulty",),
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
    if f.difficulty != "Any":
        mask &= df["difficulty"] == f.difficulty.lower()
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


def points(clues_used: int, solved: bool) -> int:
    """11 - clues visible when solved (10 on the first clue, 1 on the tenth), nothing if not solved."""
    return MAX_POINTS + 1 - clues_used if solved else 0


def daily_show_id(df: pd.DataFrame, day: date) -> int | None:
    """Today's show: an easy one, picked by a generator seeded with the date, so everyone gets the same."""
    easy = sorted(int(i) for i in df.loc[df["difficulty"] == "easy", "id"])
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

