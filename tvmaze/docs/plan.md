# TVmaze: build plan

This plan is also the briefing for the coding agents, so each task is written to stand on its own.
It lives in the repo on purpose: it records the decisions made before the build.

## Goal
A **"guess the TV show" game** built on the public [TVmaze API](https://www.tvmaze.com/api).
Each round hides one show. Clues appear one at a time, from vague (genres, year) to obvious (lead actor),
and the fewer clues you need, the more points you get.
Working title: **Clue by Clue**. It is our own design, not a copy of an existing game.

Aim: a small, polished MVP. Three cherries on top, all agreed with Michael:
1. **Filters** that set up the kind of game you want: genre, era, type, status, country/language, episode length, difficulty.
   A live counter shows how many shows match, and a game only starts when the pool is big enough.
2. **Daily puzzle**: one show per day, the same for everyone, picked from the date (filters don't apply).
3. **Stats page**: games played, average clues needed, first-clue solves, best score, daily streak.

## Stack and why
| Part | Choice | Why |
|---|---|---|
| API calls | `requests` (one `Session`, timeout, retries, rate limiting) | Simple and synchronous, same as Books |
| Storage | **SQLite** (Python's built-in `sqlite3`) | No account or setup, so a grader just clones and runs it. It also shows a second persistence approach next to Books' Supabase |
| Interface | `streamlit` + `pandas` (+ `altair`, which comes with Streamlit, for the stats charts) | Same as Books, so we already know the traps |
| Poster blur | `pillow` (`ImageFilter.GaussianBlur`) | Streamlit installs it anyway; pinned explicitly because we import it |
| Tests | `pytest`, offline (saved JSON fixtures, an in-memory SQLite database) | Tests never call the API |

No keys and no `.env`: the TVmaze API is public and needs no authentication.
Run everything with `conda run -n apaif ...`. Install with `conda run -n apaif pip install -r tvmaze/requirements.txt`.

## API facts (checked by hand on 2026-11-25, verify in A1)
- Base URL `https://api.tvmaze.com`. No key. Rate limit: **20 calls per 10 seconds per IP**. A `429` means slow down: wait and retry.
- `GET /shows?page=N`: every show in the database, 240 per page, ordered by id. Pages 0 to 350+ exist (~85k shows).
  A page past the end returns **404**, which is how the pool builder knows it is done.
  Responses are cached by TVmaze for a day (`cache-control: max-age=86400`).
- Fields we use from each show: `id, name, type, language, genres, status, runtime, averageRuntime, premiered, ended,
  rating.average, weight, network{name, country{code,name}}, webChannel{name, country}, image{medium, original}, summary, url`.
  `network` is null for streaming shows, which use `webChannel` instead. `webChannel.country` may be null.
- `weight` is TVmaze's popularity score (0–100). Across 1,414 sampled shows: 232 have weight ≥ 90 and 37 have 100.
  The early pages (old, well-known shows) are much more popular than later ones. **Weight alone is too coarse for
  difficulty** (Helix and Breaking Bad both score 98–100), so difficulty tiers are calibrated on the real pool in A2.
- `GET /shows/:id?embed[]=cast&embed[]=episodes`: show + cast (`person.name`, `character.name`) + all episodes
  (`season, number, name, runtime, rating.average`) in **one call**.
- `GET /shows/:id/akas`: alternative titles (other countries). Used for redacting the summary.
- `summary` is HTML and usually contains the show's own name in `<b>…</b>`.
- License: TVmaze data is **CC BY-SA**. The app shows "Data from TVmaze.com" with a link, and each revealed show links to its TVmaze page.

## How the data flows
1. **Pool** (built once): `build_pool.py` walks every `/shows` page (~360 calls, ~3–4 minutes at 2 calls/s), keeps the
   game-friendly shows (rules below) and writes them to the `shows` table. It also writes a **snapshot**
   `data/pool_snapshot.json` (committed, lean fields only). On first start, if the `shows` table is empty, the app loads the snapshot,
   so a grader or the live demo can play immediately. `build_pool.py` refreshes it from the API.
2. **Round details** (on demand): when a round starts, the app needs cast, episodes and AKAs for that one show.
   `get_details(show_id)` returns them from the `show_details` cache table or fetches them (2 calls) and caches them.
   This is the live API use during play.
3. **Clues** are built from the details with pure functions (no network), so they are easy to test.
4. **History**: every finished round and game is saved, and the stats page and daily streak read from it.

Pool rules (A2 may adjust with data, and must report why):
- `weight >= 80`, `image` not null, `summary` not null, `premiered` not null
- `type` in Scripted, Animation, Reality, Documentary, Game Show, Talk Show (Variety, News, Sports etc. make bad puzzles)
- Expected result: a few thousand shows. A2 reports the exact count and the split per type/language/decade.

## Database (`schema.sql`, SQLite, created by `db.init()` on first connect)
The file lives at `tvmaze/data/tvmaze.db` (gitignored), path overridable with the env var `TVMAZE_DB_PATH`.
```sql
shows(                       -- the game pool
  id integer primary key,      -- TVmaze show id
  name text not null,
  type text, language text,
  genres text not null,        -- JSON list, e.g. '["Drama","Crime"]'
  status text,                 -- Running / Ended / To Be Determined / In Development
  runtime integer,             -- runtime, or averageRuntime if runtime is null
  premiered text, ended text,  -- ISO dates
  premiered_year integer,      -- derived, for the era filter
  rating real,
  weight integer,
  difficulty text,             -- easy / medium / hard, derived (A2)
  network text,                -- network name, or webChannel name for streaming shows
  country_code text, country text,
  image_medium text, image_original text,
  summary text,                -- raw HTML from the API
  tvmaze_url text,
  updated_at text
)
show_details(                -- cache of the per-round API calls
  show_id integer primary key references shows(id),
  details_json text not null,  -- /shows/:id?embed[]=cast&embed[]=episodes, as returned
  akas_json text not null,     -- /shows/:id/akas, as returned
  fetched_at text not null
)
games(
  id integer primary key autoincrement,
  mode text not null check (mode in ('custom','daily')),
  daily_date text,             -- YYYY-MM-DD for daily games, else null; unique per day for daily
  filters_json text,           -- the filters used (custom games)
  rounds_planned integer not null,
  score integer not null default 0,
  started_at text not null, finished_at text
)
rounds(
  id integer primary key autoincrement,
  game_id integer not null references games(id),
  round_no integer not null,
  show_id integer not null,
  clues_used integer not null, -- how many clues were visible at the end
  solved integer not null,     -- 0/1
  wrong_guesses integer not null,
  points integer not null
)
```
Why SQLite (also for the README): the pool and cache can always be rebuilt from the API, and the history only belongs to
one player on one machine, so a local file is enough and needs no setup. **Limitation, documented in the README:** on Streamlit
Community Cloud the file system is temporary and shared by all visitors, so history resets on restart and is shared there.
A shared database (Supabase) would fix that but needs logins or nicknames and write protection. We decided against it.

## The game
### Clues (in this order, each one only if the data has it; skip it otherwise)
| # | Clue | Source |
|---|---|---|
| 1 | Genres | `genres` (if empty: the `type`) |
| 2 | Premiered in YEAR · still running / ended in YEAR | `premiered`, `status`, `ended` |
| 3 | Country and network, e.g. "🇺🇸 US · HBO" | `network` / `webChannel` |
| 4 | N seasons, M episodes, ~X min each | episodes embed, `runtime` |
| 5 | TVmaze rating X / 10 | `rating.average` |
| 6 | Title of a random episode | episodes embed; skip generic titles ("Pilot", "Episode 3", "Chapter One") and titles containing the show name |
| 7 | Poster, heavily blurred, getting sharper with every later clue | `image.medium`, blurred with Pillow |
| 8 | Two main character names (not the actors) | cast embed `character.name` |
| 9 | Summary with the name blacked out | `summary`, HTML stripped, redacted |
| 10 | Lead actor's name | cast embed `person.name` (first cast member) |

A show with fewer than 6 usable clues is skipped when picking rounds (another show is drawn).
**Redaction:** replace (case-insensitive, whole words) the show name, the name without a leading "The/A/An", every AKA, and each
word of the title longer than 3 letters that is not a common English word, with `█████`. Over-redacting is fine, leaking is not.
Seeded by the show id, so the same show always gives the same clues (random episode title included).

### Rounds and scoring
- A custom game has 3, 5 or 10 rounds (default 5). A daily game is 1 round.
- Clue 1 is shown at the start. A wrong guess or "Next clue" reveals one more clue. After the last clue the next wrong guess
  (or "Give up") ends the round.
- Points: solved with k clues visible → `11 - k` (10 points on the first clue, 1 on the last). Unsolved → 0.
- **Guessing:** a `st.selectbox` with type-to-search over **the whole pool** (not only the filtered shows, so the list doesn't
  give the answer away). Labels are "Name (year, country)" because names repeat (The Office US/UK). Correct = same show id.
- After each round: the answer card (poster, name, year, network, TVmaze link) and the points.
  After the last round: a summary of all rounds and the total.

### Filters (custom games only)
| Filter | Field | Widget |
|---|---|---|
| Genres | `genres` (any of the chosen) | multiselect |
| Era | `premiered_year` | range slider |
| Type | `type` | multiselect |
| Status | `status` | Any / Ended / Running |
| Country / language | `country_code`, `language` | multiselect each |
| Episode length | `runtime` | Any / ≤ 30 min / > 30 min |
| Difficulty | `difficulty` | Easy / Medium / Hard / Any |

- A live counter: "**142 shows match**".
- **Minimum pool size:** a game with R rounds needs at least `3 × R` matching shows. Below that, Start is disabled and the
  app says so, naming the most restrictive filter (the one whose removal adds the most shows).
- Shows are drawn without repeats inside a game, and shows played in the last 20 rounds are avoided when the pool allows it.

### Daily puzzle
- The show is picked from the **easy** tier with a seed made from the date (`random.Random("2026-11-25").choice(...)` over the
  easy show ids sorted by id), so it is the same for everyone who has the same pool snapshot.
- One attempt per day (the `games` row with `mode='daily'` and that `daily_date`). After playing, the page shows the result and
  "next puzzle in HH:MM".
- Streak = consecutive days with a solved daily puzzle, ending today or yesterday.

### Stats page
KPI tiles (games played, average clues to solve, first-clue solves, best game score), current and best daily streak,
a bar chart of "solved at clue k" for k = 1…10 plus unsolved, and the last 10 games. Empty state when nothing has been played.

## v2: game redesign after the first playtest (2026-11-25)
**This section replaces "The game" above where they differ.** The data side (stream A, pool, cache, schema) stays as it is.

### Why
Michael played the first build: the idea works, but it was not fun and the UI "looks like AI".
- **Not fun:** eight filters before the first clue; clues are passive reading ("Next clue"); a wrong guess teaches you nothing; ten clues have no tension; nothing to share.
- **Looks like AI:** it hits 7 of the "20 AI design slop indicators" (Instagram reel, charles.unemployed): small-caps eyebrow labels, interpuncts between words,
  everything in a card, a serif display headline, dark background + orange accent, an icon on every button, a row of stat cards.
- **Research** (similar games; we borrow genre mechanics, never a specific game's name or look):
  image-first clues with a new image per wrong guess and 6 tries (Framed, Episodle); per-attribute feedback on every guess with
  match / close / miss and ↑↓ arrows (Poeltl, Loldle, Spotle); a daily puzzle with a shareable result (Wordle-likes).
  Second reel (ayoships): don't invent screens, copy proven layouts. The proven layout here is the flat, big-tile daily-puzzle style.
- **Data check:** every TVmaze episode has its own still image (`image.medium/original`, all 62 Breaking Bad episodes), and it is already
  in the one details call we make per show → image clues cost no extra API calls.

### The new loop
1. **Home:** title, one primary button **Play** (5 rounds, easy + medium), the **Daily** puzzle, and 4 preset chips
   (Classics = premiered before 2000, Anime = Animation + Japanese, Crime night = genre Crime, Hard mode = hard tier).
   All filters from v1 move behind a "Custom game" link (same filters, same live counter, same minimum pool rule).
2. **Round:** the main element is an **episode still, zoomed in** (CSS scale ~3×, a random point of focus). Each wrong guess zooms out one step
   (3 → 2.2 → 1.6 → 1.25 → 1) and from guess 3 on shows a different still. **6 guesses.** "Skip" counts as a guess.
3. **Every wrong guess adds a comparison row** (guessed show vs. the hidden show), 7 columns, all from the pool (no extra API calls):
   | Column | Match (green) | Close (yellow) | Miss |
   |---|---|---|---|
   | Premiered | same year | within 3 years | ↑ / ↓ arrow towards the answer |
   | Genres | identical set | at least one in common (show the shared ones) | none |
   | Network | same network | same country, different network | – |
   | Country | same | – | – |
   | Type | same (Scripted/Animation/Reality …) | – | – |
   | Rating | within 0.2 | within 0.7 | ↑ / ↓ |
   | Status | both running / both ended | – | – |
   Colour is never the only signal: arrows and ✓ also show it (colour-blind safe).
4. **Text clues** appear with later wrong guesses, under the image: after guess 2 a random episode title, after 3 two character names,
   after 4 the redacted summary, after 5 the lead actor. (`clues.py` already builds these.)
5. **End of round:** the answer (poster, name, year, network, TVmaze link), points, and a **copyable result line**,
   e.g. `Clue by Clue · Daily #12  🟥🟥🟨🟩  4/6` (🟩 solved, 🟨 a wrong guess with ≥ 4 green/yellow columns, 🟥 other wrong guesses).
   Points: solved on guess k → `7 − k` (6 … 1), not solved → 0. In `rounds`, `clues_used` now stores guesses used (documented, no schema change).
6. **Daily:** same rules, 1 round, number = days since 2026-12-01 + 1. **Stats:** guess distribution 1–6 + X instead of clue 1–10.

### Design rules
Keep the colours (`#14121F` background, `#F4EFE6` text, `#FF8A3D` accent), but use them more sparingly: accent only for the one primary action and the correct state.
Avoid all 20 slop indicators, in particular: no eyebrow labels, no interpuncts, no cards around everything, no serif/italic display font,
no icons on every button, no stat-card rows, no pills above headings, no gradients/glows, no fade-in on scroll, no invented numbers.
One plain font (system UI stack). Flat, high contrast, big tiles. Works at 375 px wide (phone) and centred at ~560 px on desktop.

UX laws (Michael's list): **Hick** one primary action per screen; **Jakob** the guess box behaves like a normal search with autocomplete
(arrows + Enter); **Miller** 7 comparison columns, no more; **Fitts** guess box and buttons ≥ 48 px high, full width on phone;
**Postel** guess matching ignores case, accents, a leading "The/A/An", punctuation, and tolerates small typos;
**Doherty** respond in < 400 ms: prefetch the next round's details while the current round is played, preload images.

Motion (Disney's principles in UI terms): **staging** one thing moves at a time (the new row, or the image); **snappy** ≤ 300 ms per animation;
**slow in / slow out** easing, never linear; **exaggerated feedback** on a wrong guess the input shakes (≈ 200 ms), the new row's tiles
flip in one after another (≈ 60 ms stagger, follow-through overshoot); on a correct guess the image zooms out fully and the answer pops
(squash & stretch, slight overshoot); **frequency of use** typing, focus and hover do not animate; respect `prefers-reduced-motion`.

### Build
- The board (image, guess box with autocomplete, comparison rows, text clues, animations) is **one custom Streamlit component** (CCv2,
  `st.components.v2`; see the `developing-with-streamlit` skill) with its HTML/CSS/JS in `tvmaze/board/`. Plain Streamlit widgets re-render on every
  click and cannot animate like this. Python stays the source of truth: the component sends the chosen show id, Python checks it,
  computes the comparison and passes the rows back; the component animates only what is new.
- Pure logic stays in Python and is tested: `compare(guess_row, answer_row) -> list[Cell]`, `normalize_title()` / fuzzy matching,
  `result_line()`, points, still selection (`pick_stills(details, seed)`).
- Remove the fixture fallback in `app.py` (stream A's `pool.py` is now merged into the branch).

---

## Folder layout and file ownership
```
tvmaze/
  README.md               all required sections (skeleton, task 0)
  AUDIT.md                after the audit loop
  requirements.txt        (task 0)
  schema.sql              (task 0, shared contract: do not change without asking)
  db.py                   connect() + init() (task 0)
  tvmaze_api.py           HTTP client: session, rate limit, retries, fetch functions (stream A)
  pool.py                 pool rules, difficulty tiers, load/refresh pool, snapshot, get_details() with cache (stream A)
  build_pool.py           CLI: python build_pool.py [--max-pages N] [--snapshot] (stream A)
  clues.py                details -> list of clues, redaction, poster blur (stream B)
  game.py                 filters, pool counts, drawing rounds, scoring, daily pick, guess labels (stream B)
  history.py              save/read games and rounds, stats, streaks (stream B)
  app.py                  Streamlit app: Play / Daily / Stats (stream B)
  board/                  v2: HTML/CSS/JS of the game-board component (stream B)
  .streamlit/config.toml  theme (stream B)
  pytest.ini              pythonpath = .
  data/pool_snapshot.json committed pool snapshot (stream A)
  data/tvmaze.db          gitignored
  tests/fixtures/         sample_pool.json (60 real shows) + details_<id>.json for 3 shows (task 0)
  tests/                  test_api.py, test_pool.py (A); test_clues.py, test_game.py, test_history.py (B)
  docs/                   plan.md, screenshots
```

## Tasks

### Task 0: foundation (Opus, main session, on `main`)
Folder skeleton, `requirements.txt` (pinned: requests 2.34.2, streamlit 1.67.0, pandas 3.1.1, pillow 13.0.0, pytest 9.2.0),
`schema.sql`, `db.py` (`connect(path=None)` → sqlite3 connection with `row_factory=sqlite3.Row`, foreign keys on, runs
`init()` which executes `schema.sql` with `create table if not exists`), `pytest.ini`, `.gitignore` entry for `tvmaze/data/tvmaze.db`,
test fixtures (60 real shows in the `shows` column shape + details/akas JSON for 3 shows: one normal, one streaming show with
`webChannel`, one with few episodes/no rating), a `tests/test_db.py`, README skeleton with all required headings, this plan,
a `tvmaze-app` entry in `.claude/launch.json`.
**No setup needed from Michael** (no keys). After this, the two streams branch off `main` and run in parallel.

### Stream A: API client + pool (Sonnet session, own worktree/branch)
Owns: `tvmaze_api.py`, `pool.py`, `build_pool.py`, `data/pool_snapshot.json`, `tests/test_api.py`, `tests/test_pool.py`,
and the README sections **Data collection** and **Data persistence**.
- **A1** `tvmaze_api.py`: one `requests.Session`, User-Agent `APAIF-coursework/1.0 (educational)` (no personal data),
  10 s timeout, a simple rate limiter (at most 2 calls per second, well under 20 per 10 s), retry with backoff on network errors,
  5xx and 429 (max 3 tries). Functions: `get_shows_page(n) -> list | None` (None on 404), `get_show_details(id) -> dict`
  (with cast + episodes embedded), `get_akas(id) -> list`. Tests with a fake session (no network).
- **A2** `pool.py`: `show_to_row(api_show) -> dict | None` (applies the pool rules, flattens network/webChannel, derives
  `premiered_year` and `runtime`), `assign_difficulty(rows)`, `save_pool(conn, rows)` (upsert), `load_snapshot(conn, path)`,
  `write_snapshot(conn, path)`, `ensure_pool(conn)` (loads the snapshot if `shows` is empty),
  `get_details(conn, show_id, api=...) -> (details, akas)` (cache first, fetch and store otherwise).
  **Difficulty:** profile the real pool, then pick a rule that gives roughly the top 300 shows as easy, the next ~1,000 as
  medium and the rest as hard. Use weight plus a tiebreak that makes sense (e.g. rating, English language, recency) and
  report the rule with 10 example shows per tier. Michael checks that "easy" really feels easy.
- **A3** `build_pool.py`: walks pages until 404, prints progress (page x, kept y), `--max-pages` for a short test run,
  `--snapshot` writes the snapshot. First run `--max-pages 3`, then the full run. Report: total shows seen, kept, per tier,
  runtime, snapshot file size (must stay under ~3 MB; drop fields if not).
- **A4** README sections Data collection + Data persistence (what, where, why; the Streamlit Cloud limitation).

### Stream B: game + app (Sonnet session, own worktree/branch)
Owns: `clues.py`, `game.py`, `history.py`, `app.py`, `.streamlit/config.toml`, `tests/test_clues.py`, `tests/test_game.py`,
`tests/test_history.py`, and the README section **User interaction**. Builds against `tests/fixtures/` (sample pool loaded into
a temporary database, details from the fixture files) until stream A is merged. Must not edit stream A's files, `db.py` or `schema.sql`.
Use the project-local skill `developing-with-streamlit` for all Streamlit work.
- **B1** `clues.py`: `build_clues(show_row, details, akas) -> list[Clue]` (`Clue` = dataclass with `kind`, `label`, `text`,
  optional `image_url`), `redact(text, names) -> str`, `blurred_poster(url, level) -> PIL image` (download once, cache with
  `st.cache_data` in the app, not here). Tests on all 3 fixture shows, including "the summary never contains the name".
- **B2** `game.py`: `Filters` dataclass, `filter_pool(df, filters)`, `pool_count`, `most_restrictive_filter`,
  `draw_rounds(df, n, recent_ids, rng)`, `points(clues_used, solved)`, `daily_show_id(df, date)`, `guess_labels(df)`.
  `history.py`: `start_game`, `save_round`, `finish_game`, `daily_game(date)`, `stats()`, `streaks(today)`.
  Tests for each, with fixed seeds and dates.
- **B3** `app.py` Play: filter panel with live counter and min-pool rule → round screen (clue cards, guess box, buttons) →
  answer card → summary. Game state in `st.session_state`. `get_details` from stream A is called through one small function
  so the fixture version can be swapped for the real one after the merge.
- **B4** Daily page and Stats page. Theme. Footer with "Data from TVmaze.com" (CC BY-SA) link.
- **B5** States: API unreachable during a round (clear message, "try another show"), empty pool, empty history. README section.

### Checkpoint 2: merge + try (Michael)
Opus merges A then B into `main` with `--no-ff` and wires the real `get_details`. Checker agent (Haiku): pytest,
`build_pool.py --max-pages 2` into a temporary database (`TVMAZE_DB_PATH`), app starts and AppTest finds no exceptions on all
three pages. Michael plays and gives feedback (feedback rounds resume the same Sonnet subagent with SendMessage).

### Task C: docs + deploy (Sonnet, Michael deploys)
README Setup (fresh clone, install, run; optional pool rebuild), Purpose, Limitations and assistance (honest AI statement incl.
the agent setup), Learning raw notes for Michael to write himself, screenshots, root README link.
Michael deploys on Streamlit Community Cloud (main file `tvmaze/app.py`, no secrets needed).

### Audit loop (checkpoints 3–4)
`/code-review` on the project first (Claude Code experiment not yet tried). Then a fresh read-only auditor agent runs the course
audit prompt verbatim from `tvmaze/` → findings in `_work/audit-log.md` → fixes → `AUDIT.md` written before run 2 → run 2 → final.

---

## Rules for every coding agent
- Work only on your own task and your own files. If you need a change elsewhere (schema, another stream's file),
  **stop and report it** instead of making it.
- Python: `conda run -n apaif python ...`. New package → add it to `requirements.txt` by hand, then `pip install -r`.
  Never `conda install` packages.
- Be polite to the API: never more than 2 calls per second, and tests never touch the network.
- Commit after **each** task (small commits are graded), message `TVmaze: <what changed>` with a short body
  saying why, plus the Co-Authored-By trailer. Never push.
- Before each commit: tests pass (`conda run -n apaif python -m pytest tvmaze/tests -q`).
- Comments explain *why*, not *what*. Keep code simple enough for a student to explain line by line.
- Report at the end of each task in 10 lines or fewer: commit hash, files changed, commands run + result,
  one "learning" sentence (a trap or decision worth logging), open questions.
