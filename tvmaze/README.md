# Clue by Clue: a TVmaze guess-the-show game

> Work in progress. Sections are filled in as the project is built (see [`docs/plan.md`](docs/plan.md)).

Data from [TVmaze.com](https://www.tvmaze.com), licensed [CC BY-SA](https://creativecommons.org/licenses/by-sa/4.0/).

## Purpose
_To do (task C)._

## Data collection
All data comes from the public [TVmaze API](https://www.tvmaze.com/api): free, no API key, limited to 20 calls per 10 seconds.
It is called in two places, both through [`tvmaze_api.py`](tvmaze_api.py):

1. **Building the pool (once, offline from the player's point of view).** `python build_pool.py` walks `GET /shows?page=N`
   (240 shows per page, 384 pages, 91,470 shows) until the API answers 404. [`pool.py`](pool.py) keeps a show only if it is
   good puzzle material: TVmaze popularity `weight >= 93`, with a poster, a summary and a premiere date, and a type of
   Scripted, Animation, Reality, Documentary, Game Show or Talk Show (Variety, News or Sports make bad puzzles). That leaves **2,648 shows**.
   A full run takes about 3 minutes.
2. **During a round (live).** When a round starts, the game needs the cast, the episode list and the alternative titles
   of that one show: `GET /shows/:id?embed[]=cast&embed[]=episodes` and `GET /shows/:id/akas`, 2 calls, then cached.

The client is polite and robust: one `requests.Session` with a generic User-Agent (no personal data), at most 2 calls per second,
a 10 s timeout and up to 3 tries with backoff on network errors, server errors and `429 Too Many Requests`.
Tests use a fake session, so they never touch the network.

**Why `weight >= 93`?** The first full run used `weight >= 80`: 8,619 shows and an 8.9 MB snapshot, mostly shows nobody has heard of.
Raising the bar gave a pool of well-known shows and a snapshot under 3 MB. Famous shows (Friends, Lost, Sherlock) all score 94 or more.

**Difficulty.** TVmaze's `weight` saturates (about 1,900 shows score 95 to 100), so it cannot tell *Breaking Bad* from a 2025 mini-series.
Every show gets a score = `weight` + `rating` + 4 if English + half a point per year on air (max 5); the pool is ranked by it
and cut by count: the top **300 are easy**, the next **1,000 medium**, the remaining 1,348 hard. I checked the rule against
45 hand-picked famous shows: 36 land in "easy" (a first version that favoured recent shows put only 16 there).

Data from TVmaze.com, licensed [CC BY-SA](https://creativecommons.org/licenses/by-sa/4.0/); the app credits it with a link.

## Data persistence
Everything is stored in one local **SQLite** file, `data/tvmaze.db` (Python's built-in `sqlite3`, no account or setup, and the
path can be changed with the environment variable `TVMAZE_DB_PATH`). [`db.py`](db.py) creates the tables from
[`schema.sql`](schema.sql) on every start, so a fresh clone just works.

| Table | Holds | Can be rebuilt? |
|---|---|---|
| `shows` | the pool: one row per show, including the derived `difficulty` | yes, from the API (`build_pool.py`) |
| `show_details` | cache of the per-round API calls (cast, episodes, alternative titles) | yes, fetched again when needed |
| `games`, `rounds` | the play history, read by the stats page and the daily streak | no, it is the only data that belongs to the player |

**Snapshot.** [`data/pool_snapshot.json`](data/pool_snapshot.json) (2,648 shows, 2.7 MB, one show per line) is committed to Git.
If the `shows` table is empty, `pool.ensure_pool()` loads it, so a grader or the live demo can play immediately without calling the API.
`python build_pool.py --snapshot` refreshes both the table and the snapshot from the API. The database file itself is not
committed (it is in `.gitignore`).

**Why SQLite and not a hosted database?** The pool and cache can always be rebuilt, and the history belongs to one player on one machine,
so a local file is enough. In my other project (Books) I used Supabase; here I wanted the opposite trade-off to compare.

**Limitation.** On Streamlit Community Cloud the file system is temporary and shared by all visitors: the history is lost when
the app restarts and is shared by everyone using the same instance. A shared database such as Supabase would fix that, but it
needs logins or nicknames and write protection, which is more than this project needs.

## User interaction
_To do (stream B)._

## Setup
_To do (task C)._

## Learning
_To do (Michael)._

## Limitations and assistance
_To do (task C)._

## Screenshots
_To do (task C)._
