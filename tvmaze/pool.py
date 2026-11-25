"""The show pool: which TVmaze shows are good game material, how hard each one is, and where they are stored.

Flow: build_pool.py fetches every /shows page -> show_to_row() keeps and flattens the good ones
-> assign_difficulty() ranks them -> save_pool() writes the `shows` table -> write_snapshot() saves a JSON copy
that is committed, so a fresh clone can play without calling the API (ensure_pool() loads it).
get_details() is the one place the game talks to the API during play, with a database cache.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

import tvmaze_api

HERE = Path(__file__).resolve().parent
SNAPSHOT_PATH = HERE / "data" / "pool_snapshot.json"

# --- Pool rules -------------------------------------------------------------
MIN_WEIGHT = 80  # TVmaze popularity score (0-100): below this most people have never heard of the show
# Variety, News, Sports ... make bad puzzles: no plot, no cast, no real "title".
GAME_TYPES = {"Scripted", "Animation", "Reality", "Documentary", "Game Show", "Talk Show"}

# Order of the `shows` table columns = keys of every row dict = keys of the snapshot.
COLUMNS = [
    "id", "name", "type", "language", "genres", "status", "runtime", "premiered", "ended", "premiered_year",
    "rating", "weight", "difficulty", "network", "country_code", "country", "image_medium", "image_original",
    "summary", "tvmaze_url", "updated_at",
]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def show_to_row(api_show: dict) -> dict | None:
    """Turn one show from the API into a `shows` row, or None if it does not belong in the pool.

    Difficulty and updated_at are filled in later (assign_difficulty / save_pool).
    """
    image = api_show.get("image")
    weight = api_show.get("weight")
    # `or 0` / `not` checks: the API sends null for missing values, and null must not crash the filter.
    if (
        not weight or weight < MIN_WEIGHT
        or not image
        or not api_show.get("summary")
        or not api_show.get("premiered")
        or api_show.get("type") not in GAME_TYPES
    ):
        return None

    # Streaming shows have network = null and a webChannel instead; webChannel.country may also be null.
    channel = api_show.get("network") or api_show.get("webChannel") or {}
    country = channel.get("country") or {}
    premiered = api_show["premiered"]
    return {
        "id": api_show["id"],
        "name": api_show["name"],
        "type": api_show["type"],
        "language": api_show.get("language"),
        "genres": json.dumps(api_show.get("genres") or []),
        "status": api_show.get("status"),
        # `runtime` is null for many series with varying episode lengths; averageRuntime fills the gap.
        "runtime": api_show.get("runtime") or api_show.get("averageRuntime"),
        "premiered": premiered,
        "ended": api_show.get("ended"),
        "premiered_year": int(premiered[:4]),
        "rating": (api_show.get("rating") or {}).get("average"),
        "weight": weight,
        "difficulty": None,
        "network": channel.get("name"),
        "country_code": country.get("code"),
        "country": country.get("name"),
        "image_medium": image.get("medium"),
        "image_original": image.get("original"),
        "summary": api_show["summary"],
        "tvmaze_url": api_show.get("url"),
        "updated_at": None,
    }


# --- Difficulty -------------------------------------------------------------
EASY_COUNT = 300     # the most recognisable shows
MEDIUM_COUNT = 1000  # the next ones; everything else is hard


def difficulty_score(row: dict) -> float:
    """How recognisable a show is. Higher = easier to guess.

    Weight alone is too coarse (hundreds of shows share 95-100), so it gets tiebreaks that make sense:
    a good rating (people watched and talked about it), English language (the players' language) and a
    small bonus for recent shows (players remember what they watched lately).
    """
    score = row["weight"]
    score += (row["rating"] or 0) / 2  # up to +5
    if row["language"] == "English":
        score += 5
    score += max(0, row["premiered_year"] - 1990) / 10  # up to ~+3.5 for a 2025 show
    return score


def assign_difficulty(rows: list[dict]) -> list[dict]:
    """Rank the whole pool and cut it into tiers by count: top EASY_COUNT easy, next MEDIUM_COUNT medium, rest hard.

    Counts instead of score thresholds keep the tier sizes stable when the pool grows or shrinks.
    The id is the last sort key so equal scores always rank the same way.
    """
    ranked = sorted(rows, key=lambda r: (-difficulty_score(r), r["id"]))
    for position, row in enumerate(ranked):
        if position < EASY_COUNT:
            row["difficulty"] = "easy"
        elif position < EASY_COUNT + MEDIUM_COUNT:
            row["difficulty"] = "medium"
        else:
            row["difficulty"] = "hard"
    return rows


# --- Storing the pool -------------------------------------------------------
def save_pool(conn, rows: list[dict]) -> None:
    """Insert the rows, or update the ones whose id is already there (so re-running the builder is safe)."""
    stamp = now()
    values = [{**row, "updated_at": row.get("updated_at") or stamp} for row in rows]
    columns = ", ".join(COLUMNS)
    placeholders = ", ".join(":" + c for c in COLUMNS)
    updates = ", ".join(f"{c} = excluded.{c}" for c in COLUMNS if c != "id")
    conn.executemany(
        f"insert into shows ({columns}) values ({placeholders}) on conflict(id) do update set {updates}", values
    )
    conn.commit()


def write_snapshot(conn, path=SNAPSHOT_PATH) -> int:
    """Save the pool as JSON, one show per line (small, readable git diffs). Returns the number of shows.

    updated_at is left out: it changes on every run and would make the committed file differ for no reason.
    """
    columns = [c for c in COLUMNS if c != "updated_at"]
    rows = conn.execute(f"select {', '.join(columns)} from shows order by id").fetchall()
    lines = [json.dumps(dict(row), ensure_ascii=False, separators=(",", ":")) for row in rows]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[\n" + ",\n".join(lines) + "\n]\n", encoding="utf-8")
    return len(rows)


def load_snapshot(conn, path=SNAPSHOT_PATH) -> int:
    """Fill the shows table from a snapshot file. Returns the number of shows loaded."""
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    save_pool(conn, rows)
    return len(rows)


def ensure_pool(conn, snapshot_path=SNAPSHOT_PATH) -> int:
    """Make sure the game has shows to play: if the table is empty, load the committed snapshot.

    Returns the number of shows in the table afterwards (0 means there is no pool and no snapshot).
    """
    count = conn.execute("select count(*) from shows").fetchone()[0]
    if count == 0 and Path(snapshot_path).exists():
        load_snapshot(conn, snapshot_path)
        count = conn.execute("select count(*) from shows").fetchone()[0]
    return count


# --- Per-round details ------------------------------------------------------
def get_details(conn, show_id: int, api=tvmaze_api) -> tuple[dict, list]:
    """Cast, episodes and alternative titles of one show: from the cache table, else from the API (2 calls).

    `api` is any object with get_show_details(id) and get_akas(id); tests pass a fake one.
    The show must already be in the `shows` table (the cache table has a foreign key to it).
    """
    row = conn.execute("select details_json, akas_json from show_details where show_id = ?", (show_id,)).fetchone()
    if row:
        return json.loads(row["details_json"]), json.loads(row["akas_json"])

    # Fetch both before storing anything, so a failure on the second call leaves no half-filled cache row.
    details = api.get_show_details(show_id)
    akas = api.get_akas(show_id)
    conn.execute(
        "insert into show_details (show_id, details_json, akas_json, fetched_at) values (?, ?, ?, ?)",
        (show_id, json.dumps(details), json.dumps(akas), now()),
    )
    conn.commit()
    return details, akas
