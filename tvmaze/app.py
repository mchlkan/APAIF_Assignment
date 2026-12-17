"""Clue by Clue: guess the TV show from a zoomed-in episode still. Streamlit app (pages: Play, Daily, Stats).

Run from the tvmaze folder:  streamlit run app.py

The round itself is drawn by the board component (board/). This file holds the game state, calls the rules in
game.py / clues.py, saves results with history.py and builds the pages around the board.
"""

import json
import random
import re
import threading
import uuid
from dataclasses import asdict
from datetime import date, datetime, time, timedelta

import altair as alt
import pandas as pd
import streamlit as st

import clues as clue_lib
import db
import game
import history
import pool
from board import board
from game import Filters

st.set_page_config(page_title="Clue by Clue", layout="centered")


# ==============================================================================================
# Shared, cached resources
# ==============================================================================================

@st.cache_resource
def get_conn():
    conn = db.connect()
    pool.ensure_pool(conn)  # first start: load the committed snapshot into the database
    return conn


@st.cache_resource
def get_pool(_conn):
    """The pool and everything derived from it, built once. Nothing here is ever changed afterwards, which is why
    cache_resource (no copy per rerun) is fine. The leading underscore keeps Streamlit from hashing the connection."""
    df = game.pool_frame(_conn)
    labels = game.guess_labels(df)
    return {
        "df": df,
        "labels": labels,
        "options": game.guess_options(df, labels),  # for the autocomplete in the browser
        "index": game.title_index(df),  # for typed guesses that were not picked from the list
    }


@st.cache_resource
def inflight() -> dict:
    """show id -> the thread that is fetching its details right now (see prefetch)."""
    return {}


# ==============================================================================================
# Small helpers
# ==============================================================================================

def md(text: str) -> str:
    """Escape Markdown characters in text that comes from the data (a '$' would start LaTeX, '*' would make italics)."""
    return re.sub(r"([\\`*_{}\[\]<>#$~|])", r"\\\1", text)


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def state(mode: str) -> dict | None:
    return st.session_state.get(f"game_{mode}")


def clear_game(mode: str):
    st.session_state[f"game_{mode}"] = None


def board_key(g: dict) -> str:
    # A new key per round, so every round mounts a fresh board.
    return f"board_{g['mode']}_{g['nonce']}_{g['round_no']}"


def row_of(df: pd.DataFrame, show_id: int):
    return df[df["id"] == show_id].iloc[0]


# ==============================================================================================
# Game flow. All state lives in st.session_state["game_custom"] / ["game_daily"] (one dict each).
# ==============================================================================================

def new_game(mode: str, queue: list[int], rounds: int, filters: Filters | None = None, daily_date: str | None = None):
    st.session_state[f"game_{mode}"] = {
        "mode": mode,
        "nonce": uuid.uuid4().hex[:8],
        "filters": filters,
        "daily_date": daily_date,
        "rounds": rounds,
        "queue": queue,  # show ids still to be tried; longer than `rounds` so unusable shows can be skipped
        "round_no": 1,
        "round": None,  # filled in by prepare_round()
        "problem": None,  # "api" or "empty" when a round could not be prepared
        "stage": "round",  # round -> summary
        "results": [],
        "game_id": None,
        "preload": None,  # picture urls of the next show, once its details are in the cache
    }


def start_custom(filters: Filters, rounds: int, df: pd.DataFrame):
    conn = get_conn()
    matching = game.filter_pool(df, filters)
    recent = history.recent_show_ids(conn, game.RECENT_ROUNDS)
    queue = game.draw_rounds(matching, game.min_pool(rounds), recent, random.Random())
    new_game("custom", queue, rounds, filters)
    state("custom")["game_id"] = history.start_game(conn, "custom", rounds, filters.to_json())


def start_daily(df: pd.DataFrame, today: date):
    show_id = game.daily_show_id(df, today)
    new_game("daily", [show_id], 1, daily_date=today.isoformat())


def prefetch(show_id: int):
    """Fetch the details of the next show in the background, while the player is busy with the current round.

    The details come from the API (two calls, about a second), and the next round must not wait for that.
    The thread opens its own database connection: a sqlite connection should not be used from two threads at once.
    """
    def work():
        conn = db.connect()
        try:
            pool.get_details(conn, show_id)
        except Exception:
            pass  # not fatal: the round will try again, and show the error, when it really needs the data
        finally:
            conn.close()

    running = inflight()
    if show_id not in running:
        running[show_id] = threading.Thread(target=work, daemon=True)
        running[show_id].start()


def fetch_details(conn, show_id: int):
    """(details, akas) of one show. Waits for a prefetch of the same show instead of fetching it twice."""
    thread = inflight().pop(show_id, None)
    if thread:
        thread.join(timeout=20)
    return pool.get_details(conn, show_id)


def make_round(row, details: dict, akas: list) -> dict | None:
    """The playable round for one show, or None if the data is too thin (no pictures or hardly any text clues)."""
    stills = clue_lib.pick_stills(details, seed=int(row["id"]))
    texts = clue_lib.text_clues(row, details, akas)
    if len(stills) < clue_lib.MIN_STILLS or len(texts) < clue_lib.MIN_TEXT_CLUES:
        return None
    return {
        "show_id": int(row["id"]), "row": row.to_dict() if hasattr(row, "to_dict") else dict(row),
        "stills": stills, "texts": texts,
        "guesses": [],  # every guess in order: {id, name, skipped, correct, cells}
        "status": "playing", "points": 0, "message": None, "share": "",
    }


def prepare_round(g: dict, df: pd.DataFrame) -> bool:
    """Take shows from the queue until one has enough material. True when a round is ready to play."""
    conn = get_conn()
    g["problem"] = None
    while g["queue"]:
        show_id = g["queue"][0]
        try:
            details, akas = fetch_details(conn, show_id)
        except Exception as exc:  # any failure (no internet, timeout, 5xx) means: offer a retry or another show
            g["problem"] = "api"
            g["problem_detail"] = f"{type(exc).__name__}: {exc}"
            return False  # the id stays at the front of the queue so "Try again" retries the same show
        g["queue"].pop(0)
        made = make_round(row_of(df, show_id), details, akas)
        if made:
            g["round"], g["preload"] = made, None
            if g["queue"]:
                prefetch(g["queue"][0])
            return True
    g["problem"] = "empty"
    return False


def daily_no(g: dict) -> int | None:
    return game.daily_number(date.fromisoformat(g["daily_date"])) if g["mode"] == "daily" else None


def finish_round(g: dict, solved: bool):
    r = g["round"]
    r["status"] = "won" if solved else "lost"
    used = len(r["guesses"])
    r["points"] = game.points(used, solved)
    misses = ["skip" if x["skipped"] else "wrong" for x in r["guesses"] if not x["correct"]]
    r["share"] = game.result_line(misses, solved, daily_no(g))
    g["results"].append({"name": r["row"]["name"], "solved": solved, "guesses": used, "points": r["points"],
                         "squares": game.squares(misses, solved)})
    conn = get_conn()
    if g["mode"] == "custom":
        history.save_round(conn, g["game_id"], g["round_no"], r["show_id"], used, solved, len(misses), r["points"])
        if g["round_no"] == g["rounds"]:
            history.finish_game(conn, g["game_id"])
    else:
        # A daily game is written in one go when the round ends, so a half-played puzzle leaves no trace
        # and "one attempt per day" is enforced by the database (unique index on daily_date).
        # The misses (wrong guess or skip) go into the unused filters_json column, to rebuild the result line later.
        game_id = history.start_game(conn, "daily", 1, filters_json=history.daily_misses_json(misses),
                                     daily_date=g["daily_date"])
        history.save_round(conn, game_id, 1, r["show_id"], used, solved, len(misses), r["points"])
        history.finish_game(conn, game_id)


def add_guess(g: dict, show_id: int):
    """A guess that is a real show: compare it with the hidden one, or finish the round if it is the one."""
    r, pool_data = g["round"], get_pool(get_conn())
    df = pool_data["df"]
    guess_row = row_of(df, show_id)
    if show_id == r["show_id"]:
        r["guesses"].append({"id": show_id, "name": guess_row["name"], "skipped": False, "correct": True,
                             "cells": [asdict(c) for c in game.compare(guess_row, r["row"])]})
        finish_round(g, True)
        return
    cells = game.compare(guess_row, r["row"])
    r["guesses"].append({"id": show_id, "name": guess_row["name"], "skipped": False, "correct": False,
                         "cells": [asdict(c) for c in cells]})


def on_board_action(mode: str):
    """The player did something on the board. Runs before the script reruns; the board then gets the new state."""
    g = state(mode)
    r = g["round"]
    action = st.session_state[board_key(g)].action
    if not action or r is None:
        return
    r["message"] = None

    if action["type"] == "next":
        if r["status"] != "playing":
            on_next_round(mode)
        return
    if r["status"] != "playing":
        return

    if action["type"] == "skip":
        r["guesses"].append({"id": None, "name": "", "skipped": True, "correct": False, "cells": []})
    else:
        pool_data = get_pool(get_conn())
        show_id = action.get("id")
        if show_id is None:  # typed text that was not picked from the list: be forgiving about the spelling
            show_id = game.resolve_guess(action.get("text", ""), pool_data["index"])
            if show_id is None:
                r["message"] = f"No show called “{action.get('text', '')}”. Check the spelling."
                r["bump"] = r.get("bump", 0) + 1
                return
        if any(x["id"] == show_id for x in r["guesses"]):
            r["message"] = f"You already guessed {pool_data['labels'][show_id]}."
            r["bump"] = r.get("bump", 0) + 1
            return
        add_guess(g, show_id)
        if r["status"] != "playing":
            return
    if len(r["guesses"]) >= game.MAX_GUESSES:
        finish_round(g, False)


def on_next_round(mode: str):
    g = state(mode)
    if mode == "daily":
        return  # the daily board stays on screen with the answer
    if g["round_no"] < g["rounds"]:
        g["round_no"] += 1
        g["round"] = None
    else:
        g["stage"] = "summary"


def on_retry(mode: str):
    state(mode)["problem"] = None


def on_skip_show(mode: str):
    g = state(mode)
    g["queue"].pop(0)
    g["problem"] = None


# ==============================================================================================
# Rendering the board
# ==============================================================================================

def answer_facts(row: dict) -> str:
    parts = [str(row["premiered_year"])] + [row[k] for k in ("network", "country") if isinstance(row[k], str) and row[k]]
    return ", ".join(parts)


def answer_block(g: dict, r: dict, played: dict | None = None) -> dict:
    """What the board shows after the round: the answer, the points and the line to copy."""
    row = r["row"]
    used = played["guesses_used"] if played else len(r["guesses"])
    if r["status"] == "won":
        points = f"Solved on guess {used}, {plural(r['points'], 'point')}"
    else:
        points = "No points this time"
    last_round = g["mode"] == "custom" and g["round_no"] == g["rounds"]
    next_label = "" if g["mode"] == "daily" else ("See results" if last_round else "Next round")
    return {
        "name": row["name"], "facts": answer_facts(row), "points": points, "url": row["tvmaze_url"],
        "poster": row["image_medium"] if isinstance(row["image_medium"], str) else "", "share": r["share"],
        "next_label": next_label,
    }


def peek_next_stills(g: dict) -> list[str]:
    """Picture urls of the next show, if its details are already cached (the prefetch is done). Else nothing yet."""
    if g["preload"] is None and g["queue"]:
        conn = get_conn()
        found = conn.execute("select details_json from show_details where show_id = ?", (g["queue"][0],)).fetchone()
        if found:
            g["preload"] = [s.url for s in clue_lib.pick_stills(json.loads(found["details_json"]), g["queue"][0])]
    return g["preload"] or []


def board_data(g: dict, pool_data: dict, played: dict | None = None) -> dict:
    r = g["round"]
    wrong = sum(not x["correct"] for x in r["guesses"])
    playing = r["status"] == "playing"
    # A clue shows up after its number of wrong guesses. A round reopened from the database has no guesses to count,
    # so it shows every clue.
    visible = [c for c in r["texts"] if played is not None or wrong >= game.CLUE_AFTER_WRONG[c.kind]]
    title = f"Round {g['round_no']} of {g['rounds']}" if g["mode"] == "custom" else f"Daily #{daily_no(g)}"
    used = played["guesses_used"] if played else len(r["guesses"])
    return {
        "options": pool_data["options"],
        "preload": peek_next_stills(g),
        "round": {
            "token": board_key(g),
            "title": title, "status": r["status"], "used": used, "max_guesses": game.MAX_GUESSES,
            # `bump` changes whenever Python handled an action without a new guess (an unknown title, a repeat),
            # so the board always receives different data and redraws its message.
            "message": r["message"], "bump": r.get("bump", 0),
            "stills": [asdict(s) for s in r["stills"]],
            "still_by_wrong": list(game.STILL_BY_WRONG), "zoom_by_wrong": list(game.ZOOM_BY_WRONG),
            "guesses": r["guesses"],
            "clues": [{"label": c.label, "text": c.text} for c in visible],
            "answer": None if playing else answer_block(g, r, played),
        },
    }


def render_problem(g: dict):
    mode = g["mode"]
    if g["problem"] == "api":
        st.error("The pictures and clues for this show could not be loaded. Check your internet connection, "
                 "or TVmaze may be busy right now.", title="Can't reach TVmaze")
        st.caption(g.get("problem_detail", ""))
        left, right = st.columns(2)
        left.button("Try again", key="retry", on_click=on_retry, args=(mode,), width="stretch")
        if len(g["queue"]) > 1:
            right.button("Try another show", key="skip_show", on_click=on_skip_show, args=(mode,), width="stretch")
    else:
        st.error("None of the drawn shows had enough pictures and clues. Try different filters.", title="No playable show")
        st.button("Back", on_click=clear_game, args=(mode,))


def render_summary(g: dict, df: pd.DataFrame):
    total = sum(x["points"] for x in g["results"])
    maximum = game.MAX_POINTS * g["rounds"]
    st.title(f"{total} of {maximum} points")
    solved = sum(x["solved"] for x in g["results"])
    st.write(f"You solved {solved} of {g['rounds']} rounds.")
    for i, x in enumerate(g["results"], start=1):
        st.markdown(f"{i}. **{md(x['name'])}** {x['squares']}  {plural(x['points'], 'point')}")

    st.write("Copy this to share your game. It has no show names in it.")
    st.code(game.game_result_text([x["squares"] for x in g["results"]], total, maximum), language=None)

    st.button("Play again", type="primary", width="stretch", on_click=start_custom, args=(g["filters"], g["rounds"], df))
    st.button("Home", width="stretch", on_click=clear_game, args=("custom",))


def render_game(mode: str, pool_data: dict):
    """Draw whatever stage the game of this mode is in."""
    g = state(mode)
    if g["stage"] == "summary":
        render_summary(g, pool_data["df"])
        return
    if g["round"] is None:
        with st.spinner("Getting the pictures…"):
            ready = prepare_round(g, pool_data["df"])
        if not ready:
            render_problem(g)
            return
    board(board_data(g, pool_data), key=board_key(g), on_action=lambda: on_board_action(mode))
    if mode == "custom":
        st.button("Quit game", type="tertiary", on_click=clear_game, args=("custom",))


# ==============================================================================================
# Pages
# ==============================================================================================

CHOOSE_NUMBER, ALL_SHOWS = "Pick a number", "All"


def difficulty_picker(df: pd.DataFrame) -> int | None:
    """Easy / Medium / Hard (the top 100 / 200 / 500 best-known shows), a top N the player types in, or all shows."""
    level = st.segmented_control("Difficulty", (*game.LEVELS, CHOOSE_NUMBER, ALL_SHOWS), default="Medium",
                                 key="f_level", persist_state="session") or "Medium"
    if level in game.LEVELS:
        top = game.LEVELS[level]
    elif level == CHOOSE_NUMBER:
        top = st.number_input("Play with the top how many shows?", min_value=10, max_value=len(df), value=300, step=50,
                              key="f_top", persist_state="session")
    else:
        top = None
    st.caption(f"From the {top:,} best-known shows." if top else f"From all {len(df):,} shows.")
    return int(top) if top else None


def filter_panel(df: pd.DataFrame) -> tuple[Filters, int]:
    """The custom-game widgets. Returns the chosen filters and the number of rounds."""
    years = (int(df["premiered_year"].min()), int(df["premiered_year"].max()))
    genres = sorted({genre for genre_list in df["genre_list"] for genre in genre_list})
    country_names = df.dropna(subset=["country_code"]).drop_duplicates("country_code").set_index("country_code")["country"]
    by_frequency = df["country_code"].value_counts().index  # most common first, so US is on top

    top = difficulty_picker(df)
    chosen_genres = st.multiselect("Genres", genres, key="f_genres", persist_state="session", placeholder="Any genre")
    chosen_types = st.multiselect("Type", sorted(df["type"].dropna().unique()), key="f_types",
                                  persist_state="session", placeholder="Any type")
    year_min, year_max = years
    if years[0] < years[1]:  # a slider needs a range
        year_min, year_max = st.slider("Premiere year", years[0], years[1], years, key="f_years", persist_state="session")
    countries = st.multiselect("Country", list(by_frequency), format_func=lambda c: f"{c} {country_names[c]}",
                               key="f_countries", persist_state="session", placeholder="Any country")
    languages = st.multiselect("Language", sorted(df["language"].dropna().unique()), key="f_languages",
                               persist_state="session", placeholder="Any language")
    status = st.segmented_control("Status", game.STATUS_CHOICES, default="Any", key="f_status", persist_state="session")
    runtime = st.segmented_control("Episode length", game.RUNTIME_CHOICES, default="Any", key="f_runtime",
                                   persist_state="session")
    rounds = st.segmented_control("Rounds", game.ROUND_CHOICES, default=5, key="f_rounds", persist_state="session")

    # A deselected segmented control returns None: treat it as the default.
    filters = Filters(
        genres=tuple(chosen_genres), types=tuple(chosen_types), countries=tuple(countries), languages=tuple(languages),
        # Leave the era open at the edges, so it still means "any" if the pool grows.
        year_min=year_min if year_min > years[0] else None, year_max=year_max if year_max < years[1] else None,
        status=status or "Any", runtime=runtime or "Any", top=top,
    )
    return filters, rounds or 5


def custom_game_view(df: pd.DataFrame):
    st.title("Custom game")
    filters, rounds = filter_panel(df)
    count = game.pool_count(df, filters)
    needed = game.min_pool(rounds)
    st.write(f"**{count}** shows match.")
    if count >= needed:
        st.button(f"Start {rounds} rounds", type="primary", width="stretch", key="start",
                  on_click=start_custom, args=(filters, rounds, df))
    else:
        culprit = game.most_restrictive_filter(df, filters)
        hint = f" The filter costing you the most shows: **{culprit}**." if culprit else ""
        st.warning(f"{rounds} rounds need at least {needed} matching shows, but only {count} match.{hint}")
        st.button(f"Start {rounds} rounds", type="primary", width="stretch", key="start", disabled=True)
    st.button("Back", on_click=lambda: st.session_state.update(home_view="home"))


def home_view(df: pd.DataFrame, today: date):
    conn = get_conn()
    st.title("Clue by Clue")
    st.write("Guess the TV show from one zoomed-in picture. Each wrong guess shows how close you were "
             "and zooms the picture out. You have six guesses.")

    level = st.segmented_control("Difficulty", tuple(game.LEVELS), default="Medium", key="home_level",
                                 persist_state="session", label_visibility="collapsed") or "Medium"
    st.button("Play", type="primary", width="stretch", key="play",
              on_click=start_custom, args=(Filters(top=game.LEVELS[level]), 5, df))
    st.caption(f"Five rounds from the {game.LEVELS[level]} best-known shows. "
               "Pick any number of shows in a custom game.")

    if st.button("Daily puzzle", width="stretch"):
        st.switch_page(DAILY_PAGE)
    played = history.daily_game(conn, today)
    if played:
        st.caption(f"Today's puzzle: {'solved on guess ' + str(played['guesses_used']) if played['solved'] else 'not solved'}.")
    else:
        st.caption("One show a day, the same for everybody.")

    st.write("Or start with a theme:")
    with st.container(horizontal=True):
        for name, filters in game.PRESETS.items():
            enough = game.pool_count(df, filters) >= game.min_pool(5)
            st.button(name, key=f"preset_{name}", disabled=not enough, on_click=start_custom, args=(filters, 5, df))

    left, right = st.columns(2)
    left.button("Custom game", type="tertiary", on_click=lambda: st.session_state.update(home_view="custom"))
    if right.button("Your stats", type="tertiary"):
        st.switch_page(STATS_PAGE)


def play_page():
    pool_data = get_pool(get_conn())
    if state("custom") is not None:
        render_game("custom", pool_data)
    elif st.session_state.get("home_view") == "custom":
        custom_game_view(pool_data["df"])
    else:
        home_view(pool_data["df"], date.today())


def finished_daily_round(played, df: pd.DataFrame) -> tuple[dict, dict]:
    """The daily round the player finished in an earlier session, rebuilt from the database for the board.

    The comparison rows were not saved. What was saved is how many guesses it took and which misses were skips, so the
    board shows the answer, thin bars in the slots and the right squares in the result line.
    """
    row = row_of(df, int(played["show_id"]))
    solved = bool(played["solved"])
    try:
        details, akas = fetch_details(get_conn(), int(row["id"]))
        stills = clue_lib.pick_stills(details, seed=int(row["id"]))
        texts = clue_lib.text_clues(row, details, akas)
    except Exception:
        stills, texts = [], []  # the answer card still works without the pictures
    misses = history.daily_misses(played)
    number = game.daily_number(date.today())
    if misses is None:  # saved without them: only the count is known
        guesses, share = [], game.plain_result_line(int(played["guesses_used"]), solved, number)
    else:
        guesses = [{"id": None, "name": "", "skipped": m == "skip", "correct": False, "cells": []} for m in misses]
        if solved:
            guesses.append({"id": None, "name": "", "skipped": False, "correct": True, "cells": []})
        share = game.result_line(misses, solved, number)
    g = {"mode": "daily", "nonce": "saved", "round_no": 1, "rounds": 1, "daily_date": date.today().isoformat(),
         "queue": [], "preload": []}
    r = {"show_id": int(row["id"]), "row": row.to_dict(), "stills": stills, "texts": texts, "guesses": guesses,
         "status": "won" if solved else "lost", "points": int(played["points"]), "message": None, "share": share}
    g["round"] = r
    return g, {"guesses_used": int(played["guesses_used"])}


def daily_page():
    conn = get_conn()
    pool_data = get_pool(conn)
    df = pool_data["df"]
    today = date.today()
    st.title("Daily puzzle")

    current, best = history.streaks(conn, today)
    st.write(f"Streak: {plural(current, 'day')}. Best streak: {plural(best, 'day')}.")

    g = state("daily")
    if g is not None and g["daily_date"] != today.isoformat():
        clear_game("daily")  # a game left over from yesterday
        g = None
    played = history.daily_game(conn, today)

    if g is not None:
        render_game("daily", pool_data)
    elif played is not None:
        saved_game, extra = finished_daily_round(played, df)
        st.write("You have played today's puzzle.")
        board(board_data(saved_game, pool_data, extra), key="board_daily_saved", on_action=lambda: None)
    elif game.daily_show_id(df, today) is None:
        st.info("The pool has no ranked shows yet, so there is no daily puzzle.")
        return
    else:
        st.write(f"Daily #{game.daily_number(today)}. One show a day, the same for everybody, and one attempt.")
        st.button("Play today's puzzle", type="primary", width="stretch", key="start_daily",
                  on_click=start_daily, args=(df, today))
        return

    if g is not None and g["round"] is not None and g["round"]["status"] == "playing":
        return
    tomorrow = datetime.combine(today + timedelta(days=1), time.min)
    minutes = int((tomorrow - datetime.now()).total_seconds() // 60)
    st.write(f"Next puzzle in {minutes // 60:02d}:{minutes % 60:02d}.")


def stats_page():
    conn = get_conn()
    s = history.stats(conn)
    current, best = history.streaks(conn, date.today())
    st.title("Your stats")
    if s["games_played"] == 0:
        st.write("Nothing here yet. Play a game and your numbers show up on this page.")
        return

    average = f", on average on guess {s['avg_guesses_to_solve']:.1f}" if s["rounds_solved"] else ""
    st.write(f"You have played {plural(s['games_played'], 'game')} with {plural(s['rounds_played'], 'round')} "
             f"and solved {s['rounds_solved']}{average}.")
    st.write(f"Solved on the first guess: {s['first_guess_solves']}. Best game: {plural(s['best_score'], 'point')}.")
    st.write(f"Daily streak: {plural(current, 'day')}. Best daily streak: {plural(best, 'day')}.")

    st.subheader("On which guess do you solve it?")
    order = [str(k) for k in range(1, game.MAX_GUESSES + 1)] + ["Not solved"]
    chart = pd.DataFrame({
        "Guess": order,
        "Rounds": [s["solved_at"][k] for k in range(1, game.MAX_GUESSES + 1)] + [s["unsolved"]],
    })
    # Altair rather than st.bar_chart: it keeps the order 1..6 and puts "Not solved" last.
    st.altair_chart(
        alt.Chart(chart).mark_bar(color="#C9C3D6", cornerRadiusEnd=3).encode(
            y=alt.Y("Guess:N", sort=order, title=None),
            x=alt.X("Rounds:Q", axis=alt.Axis(tickMinStep=1)),
            tooltip=["Guess", "Rounds"],
        ),
        alt="Bar chart: how many rounds were solved on guess 1 to 6, and how many were not solved",
    )

    st.subheader("Last games")
    recent = pd.DataFrame(s["last_games"])
    recent["finished_at"] = pd.to_datetime(recent["finished_at"]).dt.strftime("%d %b %Y, %H:%M")
    recent["mode"] = recent["mode"].map({"custom": "Custom", "daily": "Daily"})
    recent["score"] = recent["score"].astype(str) + " of " + (recent["rounds_planned"] * game.MAX_POINTS).astype(str)
    st.dataframe(
        recent[["finished_at", "mode", "rounds_planned", "score"]].rename(
            columns={"finished_at": "Finished", "mode": "Mode", "rounds_planned": "Rounds", "score": "Score"}),
        hide_index=True, width="stretch", alt="The last 10 finished games",
    )


# ==============================================================================================
# Page frame
# ==============================================================================================

# One narrow column in the middle on desktop (the phone layout, centred), selected by the key of the container.
st.html("<style>.st-key-page { max-width: 560px; margin: 0 auto; }</style>")

if get_pool(get_conn())["df"].empty:
    st.title("Clue by Clue")
    st.error("The show pool is empty, so there is nothing to play yet. Fill it once from the TVmaze API with "
             "`python build_pool.py --snapshot`, then reload this page.", title="No shows loaded")
    st.stop()

PLAY_PAGE = st.Page(play_page, title="Play", default=True)
DAILY_PAGE = st.Page(daily_page, title="Daily", url_path="daily")
STATS_PAGE = st.Page(stats_page, title="Stats", url_path="stats")
navigation = st.navigation([PLAY_PAGE, DAILY_PAGE, STATS_PAGE], position="top")

with st.container(key="page"):
    navigation.run()
    st.divider()
    st.caption("Data from [TVmaze.com](https://www.tvmaze.com), licensed [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).")
