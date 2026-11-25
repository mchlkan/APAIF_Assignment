# Clue by Clue: a TVmaze guess-the-show game

> Work in progress. Sections are filled in as the project is built (see [`docs/plan.md`](docs/plan.md)).

Data from [TVmaze.com](https://www.tvmaze.com), licensed [CC BY-SA](https://creativecommons.org/licenses/by-sa/4.0/).

## Purpose
_To do (task C)._

## Data collection
_To do (stream A)._

## Data persistence
_To do (stream A)._

## User interaction
The app has three pages, reached from the navigation bar at the top (`app.py`, run from the `tvmaze/` folder with `streamlit run app.py`).

**Play** is a custom game.
1. *Set up.* Filters for genre, type, era, country, language, status, episode length and difficulty, plus 3, 5 or 10 rounds.
   A live counter shows how many shows match. A game with R rounds needs at least 3 × R matching shows (spares for shows that
   turn out to have too few clues). Below that, Start is disabled and the app names the filter that costs the most shows.
2. *Each round* starts with one clue (genres). A wrong guess or **Next clue** shows one more, up to ten, from vague (genres, year)
   to obvious (lead actor). Solving with *k* clues visible earns 11 − *k* points, so 10 on the first clue and 1 on the last.
   The poster clue is blurred and gets sharper with every later clue. The guess box is a type-to-search list of the **whole**
   pool, not only the filtered shows, so the list itself gives nothing away. **Give up** ends the round with 0 points.
3. *After each round* an answer card shows the poster, year, network and a link to the show on TVmaze. After the last round a
   summary lists every round and the total.

**Daily** is one puzzle per day, the same show for everyone on the same pool: an easy show, picked by a random generator seeded
with the date. There is one attempt. Afterwards the page shows the result, the time until the next puzzle and the daily streak.

**Stats** shows games played, average clues needed, first-clue solves, best game score, the daily streaks, a bar chart of how many
rounds were solved with 1 to 10 clues (and how many were not solved) and the last 10 games. It has an empty state for a new player.

**When something goes wrong:** if the clues of a show cannot be fetched (no internet, TVmaze busy), the round shows a clear message
with *Try again* and *Try another show* instead of a traceback. If the pool is empty the app says how to fill it. Games the player
walks away from are not counted anywhere.

**Design choices worth knowing** (details and reasons are in `app.py`):
- All game state is one dictionary in `st.session_state` per mode. Buttons use callbacks, so the state is updated *before* the page redraws.
- Shows that have fewer than 6 usable clues (for example no cast and no rating) are skipped when a game is drawn.
- Every clue that could contain the show's name is redacted (title, alternative titles, rare title words): over-redacting is fine, leaking is not.
- The look comes from the theme in `.streamlit/config.toml` (no custom CSS).

## Setup
_To do (task C)._

## Learning
_To do (Michael)._

## Limitations and assistance
_To do (task C)._

## Screenshots
_To do (task C)._
