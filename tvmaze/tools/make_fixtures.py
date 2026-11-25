"""Write the offline test fixtures from a few real TVmaze API calls.

Run once (it is not part of the app):  python tools/make_fixtures.py
Writes:
  tests/fixtures/sample_pool.json       60 real shows, already in the `shows` table's column shape
  tests/fixtures/details_<id>.json      show + embedded cast and episodes, as the API returns it
  tests/fixtures/akas_<id>.json         alternative titles, as the API returns them

The 3 detail shows cover the edge cases the clue code must handle:
  169  Breaking Bad     classic network show (AMC), full data
  2993 Stranger Things  streaming show: network is null, webChannel (Netflix) instead
  153  Utopia           reality show without a rating

The flattening below is a simple stand-in so stream B can build before stream A exists;
pool.show_to_row() (stream A) is the real version and must produce the same columns.
Data from TVmaze.com, licensed CC BY-SA.
"""

import json
import time
from pathlib import Path

import requests

BASE = "https://api.tvmaze.com"
OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
DETAIL_IDS = [169, 2993, 153]
GAME_TYPES = {"Scripted", "Animation", "Reality", "Documentary", "Game Show", "Talk Show"}

session = requests.Session()
session.headers["User-Agent"] = "APAIF-coursework/1.0 (educational)"


def get(path: str):
    time.sleep(0.6)  # stay well under TVmaze's limit of 20 calls per 10 seconds
    response = session.get(BASE + path, timeout=10)
    response.raise_for_status()
    return response.json()


def to_row(show: dict) -> dict:
    channel = show["network"] or show["webChannel"] or {}
    country = channel.get("country") or {}
    image = show["image"] or {}
    premiered = show["premiered"]
    return {
        "id": show["id"],
        "name": show["name"],
        "type": show["type"],
        "language": show["language"],
        "genres": json.dumps(show["genres"]),
        "status": show["status"],
        "runtime": show["runtime"] or show["averageRuntime"],
        "premiered": premiered,
        "ended": show["ended"],
        "premiered_year": int(premiered[:4]) if premiered else None,
        "rating": show["rating"]["average"],
        "weight": show["weight"],
        "difficulty": None,  # set below
        "network": channel.get("name"),
        "country_code": country.get("code"),
        "country": country.get("name"),
        "image_medium": image.get("medium"),
        "image_original": image.get("original"),
        "summary": show["summary"],
        "tvmaze_url": show["url"],
        "updated_at": None,
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    details = {}
    for show_id in DETAIL_IDS:
        details[show_id] = get(f"/shows/{show_id}?embed[]=cast&embed[]=episodes")
        (OUT / f"details_{show_id}.json").write_text(json.dumps(details[show_id], indent=1), encoding="utf-8")
        akas = get(f"/shows/{show_id}/akas")
        (OUT / f"akas_{show_id}.json").write_text(json.dumps(akas, indent=1), encoding="utf-8")

    page = get("/shows?page=0")
    candidates = [
        s for s in page
        if s["weight"] >= 80 and s["image"] and s["summary"] and s["premiered"]
        and s["type"] in GAME_TYPES and s["id"] not in DETAIL_IDS
    ]
    shows = [details[i] for i in DETAIL_IDS] + candidates[: 60 - len(DETAIL_IDS)]
    rows = [to_row(s) for s in shows]

    # Placeholder tiers so filters can be tested: most popular third = easy, then medium, then hard.
    # Stream A calibrates the real rule on the full pool.
    ranked = sorted(rows, key=lambda r: (-r["weight"], -(r["rating"] or 0)))
    for i, row in enumerate(ranked):
        row["difficulty"] = ("easy", "medium", "hard")[i * 3 // len(ranked)]

    rows.sort(key=lambda r: r["id"])
    (OUT / "sample_pool.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {len(rows)} shows and details for {DETAIL_IDS} to {OUT}")


if __name__ == "__main__":
    main()
