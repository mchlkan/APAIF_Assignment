# Clue by Clue: a TVmaze guess-the-show game

Data from [TVmaze.com](https://www.tvmaze.com), licensed [CC BY-SA](https://creativecommons.org/licenses/by-sa/4.0/).

## Purpose
A small daily-guessing game built on the [TVmaze API](https://www.tvmaze.com/api): you see one zoomed-in still from a TV
episode and have six guesses to name the show. Every wrong guess zooms the picture out, may switch to another still, unlocks a
text clue, and shows how close you were (premiere year, genres, network, country, type, rating, status). You can play five
rounds at a chosen difficulty, a themed game, a fully filtered custom game, or the daily puzzle that is the same for everybody,
and the Stats page keeps your history in a local SQLite database.

The assignment asked for "a solution that connects to and uses the API". I chose a game over a dashboard because it uses the
API's data in two ways: the show index for the pool and the filters, and the per-show details (episodes with their stills,
cast, alternative titles) for the clues.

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
Every show gets a score = `weight` + `rating` + 4 if English + half a point per year on air (max 5), and the pool is ranked by
it (`rank` 1 = best known). I checked the rule against 45 hand-picked famous shows: 36 rank in the top 300 (a first version that
favoured recent shows put only 16 there). The game turns the rank into levels: **Easy = top 100, Medium = top 200, Hard = top
500**, or any "top N" the player types in. The first version cut fixed tiers (300 easy / 1,000 medium / rest hard); in the playtest
even "easy and medium" felt too hard, so the levels now stay near the top and the player can choose the size. The rule is not
perfect: non-English hits rank far down (*Squid Game* is number 1,464).

Data from TVmaze.com, licensed [CC BY-SA](https://creativecommons.org/licenses/by-sa/4.0/); the app credits it with a link.

## Data persistence
Everything is stored in one local **SQLite** file, `data/tvmaze.db` (Python's built-in `sqlite3`, no account or setup, and the
path can be changed with the environment variable `TVMAZE_DB_PATH`). [`db.py`](db.py) creates the tables from
[`schema.sql`](schema.sql) on every start, so a fresh clone just works.

| Table | Holds | Can be rebuilt? |
|---|---|---|
| `shows` | the pool: one row per show, including the derived `rank` | yes, from the API (`build_pool.py`) |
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
The app (`app.py`, run from the `tvmaze/` folder with `streamlit run app.py`) has three pages in a navigation bar at the top.
This is the second version of the game. The first version (ten text clues, a "Next clue" button, eight filters before the first
round) was playtested and judged not fun and generic-looking, so the game loop and the look were rebuilt; the reasons and the research
are in [`docs/plan.md`](docs/plan.md), section "v2".

**Play (home).** A level switch (Easy / Medium / Hard, default Medium) and one big button, **Play**: five rounds from the top 100 /
200 / 500 shows. Under it the **Daily puzzle** and three theme buttons (Classics = before 2000, Anime = Animation in Japanese,
Crime night). Everything the first version offered as filters (genre, type, era, country, language, status, episode length,
difficulty as Easy / Medium / Hard, "Pick a number" for any top N, or All, 3/5/10 rounds) sits behind
**Custom game**, with a live count of matching shows. A game with R rounds needs at least 3 x R matching shows (spares for shows
with too little material). Below that, Start is disabled and the app names the filter that costs the most shows.

**A round** is built around one picture: an episode still, zoomed in three times on a random spot. You have **six guesses**.
- The guess box works like a search box: type, pick with the mouse or the arrow keys and Enter. It searches the **whole** pool, so
  the list itself gives nothing away. Typing is forgiving (case, accents, a leading "The", punctuation, small typos like
  "braking bad"). **Skip** counts as a guess and fills its slot with a thin grey bar.
- The six guesses are **six fixed slots**, shown from the start (like Wordle) and filled top to bottom. A wrong guess fills its
  slot with a row of seven tiles comparing the guessed show with the hidden one: premiere year, genres, network,
  country, type, rating and status. Green is the same, yellow is close, grey is different. Colour is never the only signal: each
  tile also has a symbol (checkmark, tilde, cross, or arrows that point towards the answer, doubled when far off).
- Every wrong guess also zooms the picture out one step, and from the third guess a different episode still appears. Text clues
  arrive with later wrong guesses: an episode title (after 2), two character names (3), the plot summary with the show's name
  blacked out (4) and the lead actor (5).
- Solving on guess *k* earns 7 - *k* points (6 down to 1). **The end of a round is shown at the top**: the picture zooms out
  fully with a green (solved) or red (lost) border, and directly under it come "It was **Show**" (poster, year, network, country),
  the points, the **result line** and the Next round / Copy result buttons, all visible without scrolling. The guess box
  disappears; the slots and clues stay below. The result line has one square per guess made: 🟩 the solved guess, 🟥 a wrong
  guess, ⬜ a skip, nothing for unused guesses, for example `Clue by Clue #12  ⬜🟥⬜🟩  4/6` (the `#12` only appears for the daily puzzle). After the last round of a custom game
  a summary shows every round and a share text without show names.

**Daily** is one puzzle per day, the same show for everyone with the same pool: a top-100 show picked by a random generator seeded
with the date. One attempt; afterwards the page shows the answer and the time until the next puzzle. The page also shows the streak
(consecutive days with a solved puzzle). Daily #1 is 2026-12-01; earlier days count as #1.

**Stats** shows games, rounds and average guess in a few sentences, a bar chart of the guess on which rounds were solved (1 to 6, and
not solved), the daily streaks and the last 10 games. It has an empty state for a new player.

**When something goes wrong:** if the pictures of a show cannot be fetched (no internet, TVmaze busy), the round shows a message
with *Try again* and *Try another show* instead of a traceback. If the pool is empty the app says how to fill it. Games the
player walks away from are not counted anywhere.

**How it is built** (reasons are in the code comments):
- The round is **one custom Streamlit component** (`st.components.v2`, files in `board/`). Plain Streamlit widgets redraw on every
  click and cannot flip tiles or zoom a picture. Python stays the source of truth: the component sends the picked show (or the typed
  text), Python checks it, compares the two shows and sends the new state back; the component animates only what is new. The rules
  (comparison, fuzzy matching, points, result line) are plain functions in `game.py` with tests.
- **Speed.** While a round is played, the next show's details are fetched in a background thread, and the browser preloads its
  pictures. A guess shows its row in about 90 ms and the next round opens in about 150 ms (measured in the browser).
- **Motion** follows a few rules: one thing moves at a time (input shake, then the new row, then the picture, then the clue), every
  animation is at most 300 ms with slow-in/slow-out easing, typing and hovering do not animate, and nothing animates when the
  system asks for reduced motion.
- **Layout:** one narrow column that is the phone layout, centred on desktop (works from 375 px wide, no horizontal scrolling).
  The board reacts to its own width (container query): seven tiles per row when there is room, four plus three on a phone.
- All game state is one dictionary in `st.session_state` per mode. A daily game is written to the database only when the round ends,
  and the table keeps only the number of guesses (the column `clues_used` now holds the guesses used). Which misses were skips
  and which were wrong guesses is stored as a small JSON list in `games.filters_json`, a column daily games do not use, so a daily
  puzzle reopened later shows the answer, its result line with the right squares and a thin bar per slot, but not the comparison rows.
- The look is the theme in `.streamlit/config.toml` plus the board's own stylesheet. Same colours as before, but used sparingly: the
  orange accent is only for the primary button, and the font is the system font.

## Setup
Needs Python 3.12. No accounts and no API key: the TVmaze API is public.

**1. Get the code and install the packages**

```bash
git clone https://github.com/mchlkan/APAIF_Assignment.git
cd APAIF_Assignment/tvmaze
conda create -n apaif python=3.12   # or any Python 3.12 virtual environment
conda activate apaif
pip install -r requirements.txt
```

**2. Play**

```bash
streamlit run app.py   # opens http://localhost:8501
```

Start it from inside `tvmaze/` so Streamlit finds the theme in `.streamlit/config.toml`. On the first start the app creates
`data/tvmaze.db` (gitignored) and fills it from the committed pool snapshot [`data/pool_snapshot.json`](data/pool_snapshot.json),
so you can play right away. Each round then fetches one show's details from the API (two calls, cached in the database).
Set `TVMAZE_DB_PATH` to keep the database somewhere else.

**3. Optional: rebuild the pool from the API** (384 pages, a few minutes because of the rate limit)

```bash
python build_pool.py --max-pages 3   # quick test run
python build_pool.py --snapshot      # full run, also rewrites data/pool_snapshot.json
```

**Tests** (offline: saved API responses in `tests/fixtures/`, an in-memory database and Streamlit's `AppTest`; no network):

```bash
python -m pytest -q
```

**Deploying** (optional): Streamlit Community Cloud → Create app → this repository, branch `main`, main file `tvmaze/app.py`,
Python 3.12. No secrets are needed. The SQLite file there is temporary and shared by all visitors, so stats reset when the app
restarts (see Limitations).

## Learning
- **Check the API by hand first.** Before planning anything I called the TVmaze API myself. `/shows` comes in
  pages of 240, one details call with `embed` gives cast and episodes together, and the limit is 20 calls per
  10 seconds. Every episode also has its own still image, and it is already in that one details call, so the
  image clues in v2 cost no extra API calls.
- **A playtest changes everything.** The first version worked and the tests passed, but when I played it, it
  was not fun and it looked like AI. You only find that out by playing it yourself.
- **AI slop is recognizable.** I used a list of 20 signs of AI-made design from a reel. Version 1 had 7 of them:
  small labels above headings, dots between words, a card around everything, a serif headline, dark background
  with an orange accent, an icon on every button and a row of stat cards. Version 2 has design rules against all
  of them.
- **Copy what works instead of inventing.** I looked at why similar guessing games are fun and borrowed the
  mechanics, not a specific game: an image first, feedback on every guess (green/yellow plus arrows up or down),
  6 tries, and a daily puzzle with a result you can share. A second reel said the same about screens: copy proven
  layouts instead of designing from scratch.
- **Design with clear principles.** I gave the agents my list of UX laws and animation rules. For example: one
  main button per screen (Hick), big buttons (Fitts), guess matching that forgives typos and a missing "The"
  (Postel), answers in under 400 ms by loading the next round early (Doherty), and animations of 300 ms or less
  where only one thing moves at a time.
- **Coordinating agents, one step further.** Like in Books, two coding agents built the data side and the game in
  parallel worktrees. For the redesign I sent plan v2 to the same game agent instead of starting a new one, so it
  kept its knowledge of the code, and I talked to it while the other work went on.
- **Challenge: it worked, but it wasn't fun and looked like AI.** After the first build the concept was okay, but
  the game had eight filters before the first clue, you only clicked "Next clue", a wrong guess told you nothing,
  and the screens hit the slop list.
- **How I approached it:** I did research (similar games, the two reels, my UX and animation principles) and turned
  it into a written plan v2 in `docs/plan.md` before anything was rebuilt: one Play button on the home screen, a
  zoomed episode still that zooms out with each wrong guess, 6 guesses, a comparison row after every wrong guess,
  and a result line you can copy.

## Limitations and assistance
**Limitations**
- **"Well known" is an estimate.** The ranking uses TVmaze's popularity `weight`, the rating, an English bonus and years on air.
  It works for most famous shows, but non-English hits rank low (*Squid Game* is number 1,464), so Easy / Medium / Hard are
  English-leaning.
- **The pool is a snapshot.** It holds the 2,648 shows with weight 93 or more from the day it was built; new shows only appear
  after `python build_pool.py --snapshot`.
- **Stills can be weak clues.** Some episode images are dark, show only a logo or are missing; rounds without enough stills
  are skipped automatically, but an occasional unhelpful picture remains.
- **Local, single-player history.** Stats and the daily "one attempt" live in the local SQLite file. On Streamlit Cloud that
  file is shared and reset on restart, and clearing the database allows another daily attempt.
- **A daily game reopened later** shows the answer and the result squares but not the comparison rows (only the kind of each
  miss is stored).
- **Not checked by hand:** the phone layout of the newest board version and copying the result on every browser (there is a
  text-selection fallback when the clipboard is blocked).

**Assistance**
- **AI tools:** built with Claude Code (Anthropic), with the same multi-agent setup as Books to Scrape:
  - **Planning:** I brainstormed the idea and chose the game, the filters, the daily puzzle and SQLite with Claude (model
    Claude Opus 5.5). The plan, including the later v2 redesign, is in [`docs/plan.md`](docs/plan.md).
  - **Foundation:** schema, database connection, test fixtures from real API calls and this README's skeleton were written
    in the planning session.
  - **Parallel build:** two coding agents (Claude Sonnet) in their own Git worktrees: one built the API client and the show
    pool, the other the game logic and the Streamlit app.
  - **Redesign:** after my playtest ("not fun, looks like AI") I collected research (similar games, two design reels, my list
    of UX laws and animation principles); the game agent rebuilt the game from plan v2. Two more rounds followed my
    playtests: difficulty levels as top 100 / 200 / 500 or any number, and a clearer end of each round.
  - **Checks:** a small read-only "checker" agent ran the tests and the app after merges, and an independent read-only
    "auditor" agent ran the course audit (see [`AUDIT.md`](AUDIT.md)).
  - Agents committed their own work in small steps (marked `Co-Authored-By: Claude`); I chose the direction, playtested each
    version, approved the merges and pushed.
- **Libraries:** requests, pandas, Streamlit (custom board component with `st.components.v2`), pytest. No code was copied
  from tutorials.
- **Data and images:** show data and images come from [TVmaze](https://www.tvmaze.com), licensed CC BY-SA 4.0; images are
  loaded from TVmaze, not stored here. The committed pool snapshot (`data/pool_snapshot.json`) and the test fixtures are TVmaze
  data and stay under CC BY-SA 4.0; the repository's MIT license covers only the code. Game mechanics (image first, per-guess feedback, six tries, a shareable daily result)
  are inspired by guessing games such as Framed and Wordle; no code, art or names were taken from them.

## Screenshots
Home with the difficulty switch:

![Home page: Easy / Medium / Hard switch, Play button, daily puzzle and theme buttons](docs/screenshot-home.jpg)

A round in progress: zoomed still, a text clue, two skips and one comparison row:

![A round in progress with skips as thin bars and a comparison row for a wrong guess](docs/screenshot-round.jpg)

The end of a round: answer, points and the result line at the top:

![A solved round: green border, the answer, points and the shareable result line](docs/screenshot-solved.jpg)
