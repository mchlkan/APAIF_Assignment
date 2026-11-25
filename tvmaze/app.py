"""Clue by Clue: guess the TV show from as few clues as you can. Streamlit app (pages: Play, Daily, Stats).

Run from the tvmaze folder:  streamlit run app.py
"""

import json
import random
import re
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

import clues as clue_lib
import db
import game
import history
from game import Filters

try:  # stream A's module: pool loading and the API cache. Until it is merged we fall back to the fixtures.
    import pool
except ImportError:
    pool = None

FIXTURES = Path(__file__).parent / "tests" / "fixtures"

st.set_page_config(page_title="Clue by Clue", page_icon=":material/live_tv:", layout="centered")


# ==============================================================================================
# Data access. These two functions are the only place that knows about stream A's pool module.
# ==============================================================================================

def load_pool(conn):
    """Make sure the shows table is filled."""
    if pool is not None:
        pool.ensure_pool(conn)
    elif conn.execute("select count(*) from shows").fetchone()[0] == 0:
        # Fallback until stream A is merged: the 60 real shows from the test fixtures.
        rows = json.loads((FIXTURES / "sample_pool.json").read_text(encoding="utf-8"))
        columns = rows[0].keys()
        conn.executemany(
            f"insert into shows ({', '.join(columns)}) values ({', '.join(':' + c for c in columns)})", rows
        )
        conn.commit()


def fetch_details(conn, show_id: int):
    """(details, akas) of one show: cast + episodes + alternative titles. May raise if the API is unreachable."""
    if pool is not None:
        return pool.get_details(conn, show_id)
    # Fallback: a real fixture file where we have one, otherwise a bare-bones version built from the pool row.
    details_file, akas_file = FIXTURES / f"details_{show_id}.json", FIXTURES / f"akas_{show_id}.json"
    if details_file.exists():
        return json.loads(details_file.read_text(encoding="utf-8")), json.loads(akas_file.read_text(encoding="utf-8"))
    return {"_embedded": {"cast": [], "episodes": []}}, []


@st.cache_resource
def get_conn():
    conn = db.connect()
    load_pool(conn)
    return conn


@st.cache_data
def get_pool(_conn):
    """The pool as a DataFrame plus the guess-box labels. The leading underscore keeps Streamlit from hashing the connection."""
    df = game.pool_frame(_conn)
    return df, game.guess_labels(df)


@st.cache_data
def poster_source(url: str):
    """Download each poster once; blurring it again at another level is cheap."""
    return clue_lib.download_image(url)


# ==============================================================================================
# Small helpers
# ==============================================================================================

def md(text: str) -> str:
    """Escape Markdown characters in text that comes from the data (a '$' would start LaTeX, '*' would make italics)."""
    return re.sub(r"([\\`*_{}\[\]<>#$~|])", r"\\\1", text)


def state(mode: str) -> dict | None:
    return st.session_state.get(f"game_{mode}")


def clear_game(mode: str):
    st.session_state[f"game_{mode}"] = None


def guess_key(g: dict) -> str:
    # A new key for every round, so the guess box starts empty each time.
    return f"guess_{g['mode']}_{g['nonce']}_{g['round_no']}"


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
    }


def start_custom(filters: Filters, rounds: int, df: pd.DataFrame):
    conn = get_conn()
    matching = game.filter_pool(df, filters)
    recent = history.recent_show_ids(conn, game.RECENT_ROUNDS)
    queue = game.draw_rounds(matching, game.min_pool(rounds), recent, random.Random())
    new_game("custom", queue, rounds, filters)
    g = state("custom")
    g["game_id"] = history.start_game(conn, "custom", rounds, filters.to_json())


def start_daily(df: pd.DataFrame, today):
    show_id = game.daily_show_id(df, today)
    new_game("daily", [show_id], 1, daily_date=today.isoformat())


def prepare_round(g: dict, df: pd.DataFrame) -> bool:
    """Take shows from the queue until one has enough clues. True when a round is ready to play."""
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
        row = df[df["id"] == show_id].iloc[0].to_dict()
        clue_list = clue_lib.build_clues(row, details, akas)
        if len(clue_list) >= clue_lib.MIN_CLUES:
            g["round"] = {
                "show_id": show_id, "row": row, "clues": clue_list,
                "shown": 1, "wrong": 0, "wrong_ids": [], "wrong_names": [],
                "done": False, "solved": False, "points": 0, "celebrated": False,
            }
            return True
    g["problem"] = "empty"
    return False


def finish_round(g: dict, solved: bool):
    r = g["round"]
    r["done"], r["solved"] = True, solved
    r["points"] = game.points(r["shown"], solved)
    g["results"].append({"name": r["row"]["name"], "solved": solved, "clues": r["shown"], "points": r["points"]})
    conn = get_conn()
    if g["mode"] == "custom":
        history.save_round(conn, g["game_id"], g["round_no"], r["show_id"], r["shown"], solved, r["wrong"], r["points"])
        if g["round_no"] == g["rounds"]:
            history.finish_game(conn, g["game_id"])
    else:
        # A daily game is written in one go when the round ends, so a half-played puzzle leaves no trace
        # and "one attempt per day" is enforced by the database (unique index on daily_date).
        game_id = history.start_game(conn, "daily", 1, daily_date=g["daily_date"])
        history.save_round(conn, game_id, 1, r["show_id"], r["shown"], solved, r["wrong"], r["points"])
        history.finish_game(conn, game_id)


def on_guess(mode: str, labels: dict):
    g = state(mode)
    r = g["round"]
    key = guess_key(g)
    guess = st.session_state.get(key)
    if guess is None or guess in r["wrong_ids"]:
        return
    if guess == r["show_id"]:
        finish_round(g, True)
        return
    r["wrong"] += 1
    r["wrong_ids"].append(guess)
    r["wrong_names"].append(labels[guess])
    if r["shown"] < len(r["clues"]):
        r["shown"] += 1  # a wrong guess costs a point: it reveals the next clue
        st.toast("Not that one. Here is another clue.", icon=":material/lightbulb:")
    else:
        finish_round(g, False)  # wrong on the last clue ends the round
    st.session_state[key] = None  # empty the guess box again


def on_next_clue(mode: str):
    r = state(mode)["round"]
    if r["shown"] < len(r["clues"]):
        r["shown"] += 1


def on_give_up(mode: str):
    finish_round(state(mode), False)


def on_next_round(mode: str):
    g = state(mode)
    if mode == "daily":
        clear_game("daily")  # the Daily page now shows the saved result
    elif g["round_no"] < g["rounds"]:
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
# Rendering the game (shared by the Play and Daily pages)
# ==============================================================================================

def render_clue(i: int, clue: clue_lib.Clue, r: dict, newest: bool):
    with st.container(border=True):
        badge = " :orange-badge[NEW]" if newest else ""
        st.caption(f"CLUE {i + 1} · {clue.label.upper()}{badge}")
        if clue.image_url:
            # Sharper with every clue shown after the poster: level 0 right away, up to 3.
            level = min(r["shown"] - 1 - i, len(clue_lib.BLUR_RADII) - 1)
            try:
                st.image(clue_lib.blur_image(poster_source(clue.image_url), level), width=200,
                         alt="Blurred poster of the hidden show")
            except Exception:
                st.caption("The poster could not be loaded.")
            st.caption(clue.text)
        elif clue.kind in ("summary", "episode"):
            st.markdown(md(clue.text))
        else:
            st.markdown(f"#### {md(clue.text)}")


def render_answer(r: dict):
    row = r["row"]
    year = row["premiered_year"]
    details = " · ".join(str(x) for x in (year, row["network"], row["country"]) if isinstance(x, (str, int)) and x)
    with st.container(border=True):
        cols = st.columns([1, 2], vertical_alignment="center")
        if row["image_medium"]:
            cols[0].image(row["image_medium"], alt=f"Poster of {row['name']}", width="stretch")
        with cols[1]:
            st.caption("THE ANSWER")
            st.header(row["name"], divider="orange")
            st.write(details)
            st.link_button("View on TVmaze", row["tvmaze_url"], icon=":material/open_in_new:")


def render_problem(g: dict):
    mode = g["mode"]
    if g["problem"] == "api":
        st.error("The clues for this show could not be loaded. Check your internet connection, "
                 "or TVmaze may be busy right now.", title="Can't reach TVmaze", icon=":material/cloud_off:")
        st.caption(g.get("problem_detail", ""))
        cols = st.columns(2)
        cols[0].button("Try again", key="retry", on_click=on_retry, args=(mode,), icon=":material/refresh:", width="stretch")
        if len(g["queue"]) > 1:
            cols[1].button("Try another show", key="skip_show", on_click=on_skip_show, args=(mode,),
                           icon=":material/shuffle:", width="stretch")
    else:
        st.error("None of the drawn shows had enough clues. Try different filters.", title="No playable show")
        st.button("Back to the filters", on_click=clear_game, args=(mode,))


def render_round(g: dict, df: pd.DataFrame, labels: dict):
    mode, r = g["mode"], g["round"]
    n_clues = len(r["clues"])

    head = st.columns([2, 1, 1], vertical_alignment="center")
    head[0].subheader(f"Round {g['round_no']} of {g['rounds']}" if g["rounds"] > 1 else "Today's puzzle")
    head[1].metric("Points now", game.points(r["shown"], True) if not r["done"] else r["points"], border=True)
    head[2].metric("Clues", f"{r['shown']} / {n_clues}", border=True)

    for i, clue in enumerate(r["clues"][: r["shown"]]):
        render_clue(i, clue, r, newest=(i == r["shown"] - 1 and not r["done"]))

    if r["done"]:
        if r["solved"]:
            st.success(f"{r['points']} points, solved with {r['shown']} clue{'s' if r['shown'] != 1 else ''}.",
                       title="Correct!", icon=":material/check_circle:")
            if r["shown"] == 1 and not r["celebrated"]:
                r["celebrated"] = True
                st.balloons()  # a first-clue solve deserves it
        else:
            st.error("No points this time.", title="It was this show", icon=":material/cancel:")
        render_answer(r)
        last = mode == "daily" or g["round_no"] == g["rounds"]
        label = "Done" if mode == "daily" else ("See results" if last else "Next round")
        st.button(label, type="primary", key="next_round", on_click=on_next_round, args=(mode,), icon=":material/arrow_forward:")
        return

    # Guess box over the WHOLE pool, not only the filtered shows, so the list itself gives nothing away.
    ids = sorted(labels, key=lambda i: labels[i].casefold())
    st.selectbox("Your guess", ids, index=None, format_func=labels.get, key=guess_key(g),
                 placeholder="Type a show name…", label_visibility="collapsed")
    if r["wrong_names"]:
        st.caption("Not these: " + ", ".join(r["wrong_names"]))
    if r["shown"] == n_clues:
        st.caption("That was the last clue. The next wrong guess ends the round.")

    buttons = st.columns(3)
    buttons[0].button("Guess", type="primary", key="guess", on_click=on_guess, args=(mode, labels), icon=":material/check:",
                      disabled=st.session_state.get(guess_key(g)) is None, width="stretch")
    buttons[1].button("Next clue", key="next_clue", on_click=on_next_clue, args=(mode,), icon=":material/lightbulb:",
                      disabled=r["shown"] == n_clues, width="stretch")
    buttons[2].button("Give up", key="give_up", on_click=on_give_up, args=(mode,), icon=":material/flag:", width="stretch")


def render_summary(g: dict, df: pd.DataFrame):
    total = sum(x["points"] for x in g["results"])
    st.subheader("Game over")
    cols = st.columns(3)
    cols[0].metric("Total score", f"{total} / {game.MAX_POINTS * g['rounds']}", border=True)
    solved = [x for x in g["results"] if x["solved"]]
    cols[1].metric("Solved", f"{len(solved)} of {g['rounds']}", border=True)
    cols[2].metric("Avg clues when solved", f"{sum(x['clues'] for x in solved) / len(solved):.1f}" if solved else "–", border=True)

    table = pd.DataFrame(g["results"])
    table.insert(0, "Round", range(1, len(table) + 1))
    table["solved"] = table["solved"].map({True: "✅", False: "❌"})
    st.dataframe(table.rename(columns={"name": "Show", "solved": "Solved", "clues": "Clues", "points": "Points"}),
                 hide_index=True, width="stretch", alt="Results of every round of this game")

    again, change = st.columns(2)
    again.button("Play again with these filters", type="primary", icon=":material/replay:", width="stretch",
                 on_click=start_custom, args=(g["filters"], g["rounds"], df))
    change.button("Change filters", icon=":material/tune:", width="stretch", on_click=clear_game, args=("custom",))


def render_game(mode: str, df: pd.DataFrame, labels: dict):
    """Draw whatever stage the game of this mode is in."""
    g = state(mode)
    if g["stage"] == "summary":
        render_summary(g, df)
        return
    if g["round"] is None:
        with st.spinner("Fetching the clues…"):
            ready = prepare_round(g, df)
        if not ready:
            render_problem(g)
            return
    render_round(g, df, labels)
    if mode == "custom":
        st.button("Quit game", type="tertiary", icon=":material/close:", on_click=clear_game, args=("custom",))


# ==============================================================================================
# Pages
# ==============================================================================================

def filter_panel(df: pd.DataFrame) -> tuple[Filters, int]:
    """The filter widgets. Returns the chosen filters and the number of rounds."""
    years = (int(df["premiered_year"].min()), int(df["premiered_year"].max()))
    genres = sorted({genre for genre_list in df["genre_list"] for genre in genre_list})
    country_names = df.dropna(subset=["country_code"]).drop_duplicates("country_code").set_index("country_code")["country"]
    by_frequency = df["country_code"].value_counts().index  # most common first, so US is on top

    st.caption("FILTERS")
    chosen_genres = st.multiselect("Genres", genres, key="f_genres", persist_state="session", placeholder="Any genre")
    chosen_types = st.multiselect("Type", sorted(df["type"].dropna().unique()), key="f_types",
                                  persist_state="session", placeholder="Any type")
    year_min, year_max = years
    if years[0] < years[1]:  # a slider needs a range
        year_min, year_max = st.slider("Era (premiere year)", years[0], years[1], years, key="f_years",
                                       persist_state="session")
    left, right = st.columns(2)
    countries = left.multiselect("Country", list(by_frequency), format_func=lambda c: f"{c} · {country_names[c]}",
                                 key="f_countries", persist_state="session", placeholder="Any country")
    languages = right.multiselect("Language", sorted(df["language"].dropna().unique()), key="f_languages",
                                  persist_state="session", placeholder="Any language")
    status = st.segmented_control("Status", game.STATUS_CHOICES, default="Any", key="f_status", persist_state="session")
    runtime = st.segmented_control("Episode length", game.RUNTIME_CHOICES, default="Any", key="f_runtime",
                                   persist_state="session")
    difficulty = st.segmented_control("Difficulty", game.DIFFICULTY_CHOICES, default="Any", key="f_difficulty",
                                      persist_state="session")
    rounds = st.segmented_control("Rounds", game.ROUND_CHOICES, default=5, key="f_rounds", persist_state="session")

    # A deselected segmented control returns None: treat it as the default.
    filters = Filters(
        genres=tuple(chosen_genres), types=tuple(chosen_types), countries=tuple(countries), languages=tuple(languages),
        # Leave the era open at the edges, so it still means "any" if the pool grows.
        year_min=year_min if year_min > years[0] else None, year_max=year_max if year_max < years[1] else None,
        status=status or "Any", runtime=runtime or "Any", difficulty=difficulty or "Any",
    )
    return filters, rounds or 5


def play_page():
    df, labels = get_pool(get_conn())
    st.title("Clue by Clue")
    st.caption("Guess the TV show from as few clues as you can. 10 points for the first clue, 1 for the last.")

    if state("custom") is not None:
        render_game("custom", df, labels)
        return

    with st.container(border=True):
        filters, rounds = filter_panel(df)
        count = game.pool_count(df, filters)
        needed = game.min_pool(rounds)
        st.metric("Shows match", count, border=True)
        if count >= needed:
            st.button(f"Start {rounds} rounds", type="primary", icon=":material/play_arrow:", width="stretch", key="start",
                      on_click=start_custom, args=(filters, rounds, df))
        else:
            culprit = game.most_restrictive_filter(df, filters)
            hint = f" The filter costing you the most shows: **{culprit}**." if culprit else ""
            st.warning(f"{rounds} rounds need at least {needed} matching shows, but only {count} match.{hint}",
                       icon=":material/filter_alt_off:")
            st.button(f"Start {rounds} rounds", type="primary", icon=":material/play_arrow:", width="stretch",
                      key="start", disabled=True)


def daily_page():
    conn = get_conn()
    df, labels = get_pool(conn)
    today = date.today()
    st.title("Daily puzzle")
    st.caption("One show a day, the same for everyone. One attempt, so choose your clues wisely.")

    current, best = history.streaks(conn, today)
    cols = st.columns(2)
    cols[0].metric("Current streak", f"{current} day{'s' if current != 1 else ''}", border=True)
    cols[1].metric("Best streak", f"{best} day{'s' if best != 1 else ''}", border=True)

    played = history.daily_game(conn, today)
    g = state("daily")
    if played is not None and g is None:
        # Already done today: show the saved result. The show's row comes from the pool.
        row = df[df["id"] == played["show_id"]].iloc[0].to_dict()
        result = {"row": row}
        if played["solved"]:
            st.success(f"{played['points']} points, solved with {played['clues_used']} "
                       f"clue{'s' if played['clues_used'] != 1 else ''}.", title="You solved today's puzzle",
                       icon=":material/check_circle:")
        else:
            st.error("No points today. Come back tomorrow.", title="Not this time", icon=":material/cancel:")
        render_answer(result)
        tomorrow = datetime.combine(today + timedelta(days=1), time.min)
        minutes = int((tomorrow - datetime.now()).total_seconds() // 60)
        st.info(f"Next puzzle in {minutes // 60:02d}:{minutes % 60:02d}", icon=":material/schedule:")
    elif g is not None:
        render_game("daily", df, labels)
    elif game.daily_show_id(df, today) is None:
        st.info("The pool has no easy shows yet, so there is no daily puzzle.")
    else:
        st.button("Play today's puzzle", type="primary", key="start_daily", icon=":material/play_arrow:", width="stretch",
                  on_click=start_daily, args=(df, today))


def stats_page():
    conn = get_conn()
    s = history.stats(conn)
    current, best = history.streaks(conn, date.today())
    st.title("Your stats")
    if s["games_played"] == 0:
        st.info("Nothing here yet. Play a game and your numbers show up on this page.", icon=":material/insights:")
        return

    row1 = st.columns(4)
    row1[0].metric("Games played", s["games_played"], border=True)
    row1[1].metric("Avg clues to solve", f"{s['avg_clues_to_solve']:.1f}" if s["rounds_solved"] else "–", border=True)
    row1[2].metric("Solved on clue 1", s["first_clue_solves"], border=True)
    row1[3].metric("Best game score", s["best_score"], border=True)
    row2 = st.columns(2)
    row2[0].metric("Daily streak", f"{current} day{'s' if current != 1 else ''}", border=True)
    row2[1].metric("Best daily streak", f"{best} day{'s' if best != 1 else ''}", border=True)

    st.subheader("When do you solve it?")
    order = [str(k) for k in range(1, clue_lib.MAX_CLUES + 1)] + ["Unsolved"]
    chart = pd.DataFrame({
        "Clues needed": order,
        "Rounds": [s["solved_at"][k] for k in range(1, clue_lib.MAX_CLUES + 1)] + [s["unsolved"]],
    })
    # Altair rather than st.bar_chart: it keeps "10" after "9" and "Unsolved" last (text would sort alphabetically).
    st.altair_chart(
        alt.Chart(chart).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
            x=alt.X("Clues needed:N", sort=order, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("Rounds:Q", axis=alt.Axis(tickMinStep=1)),
            tooltip=["Clues needed", "Rounds"],
        ),
        alt="Bar chart: how many rounds were solved with 1 to 10 clues, and how many were not solved",
    )

    st.subheader("Last games")
    recent = pd.DataFrame(s["last_games"])
    recent["finished_at"] = pd.to_datetime(recent["finished_at"]).dt.strftime("%d %b %Y, %H:%M")
    recent["mode"] = recent["mode"].map({"custom": "Custom", "daily": "Daily"})
    recent["score"] = recent["score"].astype(str) + " / " + (recent["rounds_planned"] * game.MAX_POINTS).astype(str)
    st.dataframe(
        recent[["finished_at", "mode", "rounds_planned", "score"]].rename(
            columns={"finished_at": "Finished", "mode": "Mode", "rounds_planned": "Rounds", "score": "Score"}),
        hide_index=True, width="stretch", alt="The last 10 finished games",
    )


if get_pool(get_conn())[0].empty:
    st.title("Clue by Clue")
    st.error("The show pool is empty, so there is nothing to play yet. Fill it once from the TVmaze API with "
             "`python build_pool.py --snapshot`, then reload this page.", title="No shows loaded",
             icon=":material/database_off:")
    st.stop()

pages = [
    st.Page(play_page, title="Play", icon=":material/play_arrow:", url_path="play", default=True),
    st.Page(daily_page, title="Daily", icon=":material/today:", url_path="daily"),
    st.Page(stats_page, title="Stats", icon=":material/insights:", url_path="stats"),
]
navigation = st.navigation(pages, position="top")
navigation.run()

st.divider()
st.caption("Data from [TVmaze.com](https://www.tvmaze.com), licensed [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).")
