"""Build the game pool from the TVmaze API.

    python tvmaze/build_pool.py                      # all pages (~384 calls, a few minutes) into the database
    python tvmaze/build_pool.py --max-pages 3        # short test run
    python tvmaze/build_pool.py --snapshot           # also write data/pool_snapshot.json (the committed copy)

The database is data/tvmaze.db, or the file in the environment variable TVMAZE_DB_PATH (use that for test runs).
"""

import argparse
import time
from collections import Counter

import db
import game
import pool
import tvmaze_api


def build(conn, api, max_pages=None, log=print) -> list[dict]:
    """Walk the /shows pages until the API answers 404 (or max_pages is reached) and store the kept shows."""
    rows = []
    seen = 0
    page = 0
    while max_pages is None or page < max_pages:
        shows = api.get_shows_page(page)
        if shows is None:  # 404: past the last page
            break
        seen += len(shows)
        rows += [row for row in map(pool.show_to_row, shows) if row]
        log(f"page {page}: {seen} shows seen, {len(rows)} kept")
        page += 1

    # The rank is over the whole pool, so it can only be set after the last page.
    pool.assign_rank(rows)
    pool.save_pool(conn, rows)
    log(f"done: {seen} shows seen on {page} pages, {len(rows)} kept")
    return rows


def summary(rows: list[dict]) -> str:
    """Counts per tier, type and decade, for the log and the README."""
    def count(key):
        return dict(sorted(Counter(key(r) for r in rows).items()))

    return "\n".join([
        f"per level:  {count(lambda r: next((name for name, top in game.LEVELS.items() if r['rank'] <= top), 'beyond'))}",
        f"per type:   {count(lambda r: r['type'])}",
        f"per decade: {count(lambda r: f'{r['premiered_year'] // 10 * 10}s')}",
        f"per language (top 8): {dict(Counter(r['language'] for r in rows).most_common(8))}",
    ])


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the show pool from the TVmaze API.")
    parser.add_argument("--max-pages", type=int, help="stop after this many pages (for a short test run)")
    parser.add_argument("--snapshot", action="store_true", help="also write the committed JSON snapshot")
    parser.add_argument("--snapshot-path", default=pool.SNAPSHOT_PATH, help="where to write the snapshot")
    args = parser.parse_args()

    started = time.monotonic()
    conn = db.connect()
    rows = build(conn, tvmaze_api, max_pages=args.max_pages)
    print(summary(rows))
    if args.snapshot:
        count = pool.write_snapshot(conn, args.snapshot_path)
        print(f"snapshot: {count} shows written to {args.snapshot_path}")
    print(f"took {time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    main()
