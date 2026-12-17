"""game.py: filters, counts, drawing, scoring, the daily pick and the guess labels (fixed seeds and dates)."""

import json
import random
from datetime import date
from pathlib import Path

import pytest

import db
import game
from game import Filters

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def df():
    conn = db.connect(":memory:")
    rows = json.loads((FIXTURES / "sample_pool.json").read_text(encoding="utf-8"))
    columns = rows[0].keys()
    conn.executemany(
        f"insert into shows ({', '.join(columns)}) values ({', '.join(':' + c for c in columns)})", rows
    )
    return game.pool_frame(conn)


# --- filters ---------------------------------------------------------------------------------

def test_no_filters_matches_everything(df):
    assert game.pool_count(df, Filters()) == len(df) == 60


def test_genre_filter_is_any_of(df):
    wanted = {"Comedy", "Horror"}
    result = game.filter_pool(df, Filters(genres=tuple(wanted)))
    assert 0 < len(result) < len(df)
    assert all(wanted & set(g) for g in result["genre_list"])


def test_era_filter_is_inclusive(df):
    result = game.filter_pool(df, Filters(year_min=2010, year_max=2015))
    assert len(result) > 0 and result["premiered_year"].between(2010, 2015).all()


def test_type_status_country_language_filters(df):
    assert set(game.filter_pool(df, Filters(types=("Animation",)))["type"]) == {"Animation"}
    assert set(game.filter_pool(df, Filters(status="Ended"))["status"]) == {"Ended"}
    assert set(game.filter_pool(df, Filters(countries=("CA", "JP")))["country_code"]) <= {"CA", "JP"}
    assert set(game.filter_pool(df, Filters(languages=("Japanese",)))["language"]) == {"Japanese"}


def test_runtime_filter(df):
    short = game.filter_pool(df, Filters(runtime="≤ 30 min"))
    long = game.filter_pool(df, Filters(runtime="> 30 min"))
    assert (short["runtime"] <= 30).all() and (long["runtime"] > 30).all()
    assert len(short) + len(long) <= len(df)  # shows without a runtime match neither


def test_top_filter_keeps_the_best_known_shows(df):
    top = game.filter_pool(df, Filters(top=20))
    assert len(top) == 20 and top["rank"].max() == 20
    assert len(game.filter_pool(df, Filters(top=1000))) == len(df)  # more than the pool: everything
    assert len(game.filter_pool(df, Filters())) == len(df)


def test_levels_get_bigger_from_easy_to_hard():
    assert list(game.LEVELS) == ["Easy", "Medium", "Hard"]
    assert list(game.LEVELS.values()) == sorted(game.LEVELS.values()) == [100, 200, 500]


def test_filters_combine_with_and(df):
    both = game.pool_count(df, Filters(top=20, status="Ended"))
    assert both <= game.pool_count(df, Filters(top=20))
    assert both <= game.pool_count(df, Filters(status="Ended"))


def test_filters_round_trip_to_json():
    f = Filters(genres=("Drama",), year_min=1990)
    assert json.loads(f.to_json())["genres"] == ["Drama"]


def test_most_restrictive_filter(df):
    f = Filters(top=40, status="Ended", countries=("JP",))
    # Removing the country filter adds the most shows (only 3 are Japanese).
    assert game.most_restrictive_filter(df, f) == "Country"


def test_most_restrictive_filter_none_when_nothing_active(df):
    assert game.most_restrictive_filter(df, Filters()) is None


def test_min_pool_is_three_per_round():
    assert [game.min_pool(r) for r in (3, 5, 10)] == [9, 15, 30]


# --- drawing ---------------------------------------------------------------------------------

def test_draw_is_reproducible_and_without_repeats(df):
    a = game.draw_rounds(df, 10, [], random.Random(1))
    b = game.draw_rounds(df, 10, [], random.Random(1))
    assert a == b and len(set(a)) == 10


def test_draw_avoids_recent_shows(df):
    recent = [int(i) for i in df["id"][:50]]
    drawn = game.draw_rounds(df, 10, recent, random.Random(2))
    assert not set(drawn) & set(recent)  # 10 not-recent shows exist, so none of the recent ones are used


def test_draw_falls_back_to_recent_when_pool_is_small(df):
    recent = [int(i) for i in df["id"]]  # everything counts as recent
    assert len(game.draw_rounds(df, 5, recent, random.Random(3))) == 5


def test_draw_never_returns_more_than_the_pool(df):
    assert len(game.draw_rounds(df.head(4), 10, [], random.Random(0))) == 4


# --- scoring ---------------------------------------------------------------------------------

@pytest.mark.parametrize("guesses, solved, expected", [(1, True, 6), (2, True, 5), (6, True, 1), (6, False, 0)])
def test_points(guesses, solved, expected):
    assert game.points(guesses, solved) == expected


# --- daily -----------------------------------------------------------------------------------

def test_daily_show_is_stable_and_easy(df, monkeypatch):
    monkeypatch.setattr(game, "DAILY_TOP", 20)
    day = date(2026, 11, 25)
    pick = game.daily_show_id(df, day)
    assert pick == game.daily_show_id(df, day)
    assert df.loc[df["id"] == pick, "rank"].iloc[0] <= 20


def test_daily_show_changes_over_days(df):
    picks = {game.daily_show_id(df, date(2026, 11, d)) for d in range(1, 31)}
    assert len(picks) > 5


def test_daily_show_without_easy_shows_is_none(df):
    assert game.daily_show_id(df[df["rank"] > game.DAILY_TOP], date(2026, 11, 25)) is None


# --- guess labels ----------------------------------------------------------------------------

def test_guess_label_format(df):
    labels = game.guess_labels(df)
    assert labels[169] == "Breaking Bad (2008, US)"
    assert labels[2993] == "Stranger Things (2016, Netflix)"  # no country: network instead


def test_guess_labels_are_unique_even_for_duplicates(df):
    twin = df[df["id"] == 169].copy()
    twin["id"] = 99999
    labels = game.guess_labels(__import__("pandas").concat([df, twin]))
    assert len(set(labels.values())) == len(labels)
    assert labels[99999] != labels[169]


# --- v2: comparing a guess with the hidden show -----------------------------------------------

def row(df, show_id):
    return df[df["id"] == show_id].iloc[0]


def cells(df, guess_id, answer_id):
    return {c.column: c for c in game.compare(row(df, guess_id), row(df, answer_id))}


def test_compare_has_seven_columns_in_order(df):
    result = game.compare(row(df, 2993), row(df, 169))
    assert [c.column for c in result] == ["Premiered", "Genres", "Network", "Country", "Type", "Rating", "Status"]


def test_compare_a_show_with_itself_is_all_green(df):
    assert {c.state for c in game.compare(row(df, 169), row(df, 169))} == {"match"}


def test_premiered_arrow_points_towards_the_answer(df):
    later = cells(df, 169, 2993)["Premiered"]  # guess 2008, answer 2016: answer is later
    earlier = cells(df, 2993, 169)["Premiered"]
    assert (later.symbol, earlier.symbol) == ("↑↑", "↓↓")  # 8 years apart = far = double arrow
    assert later.state == earlier.state == "miss"


def test_premiered_within_three_years_is_close(df):
    answer = dict(row(df, 169), premiered_year=2010)
    guess = dict(row(df, 169), premiered_year=2008)
    cell = game.compare(guess, answer)[0]
    assert (cell.state, cell.symbol, cell.text) == ("close", "↑", "2008")
    assert game.compare(dict(guess, premiered_year=2010), answer)[0].state == "match"


def test_genres_close_shows_only_the_shared_ones(df):
    answer = dict(row(df, 169), genres='["Drama", "Crime", "Thriller"]')
    guess = dict(row(df, 169), genres='["Comedy", "Crime"]', genre_list=["Comedy", "Crime"])
    answer["genre_list"] = ["Drama", "Crime", "Thriller"]
    cell = {c.column: c for c in game.compare(guess, answer)}["Genres"]
    assert (cell.state, cell.text) == ("close", "Crime")


def test_genres_work_on_a_raw_database_row_too(df):
    raw = {k: v for k, v in row(df, 169).to_dict().items() if k != "genre_list"}
    assert game.compare(raw, raw)[1].state == "match"


def test_network_same_country_is_close(df):
    answer = dict(row(df, 169), network="AMC", country_code="US")
    guess = dict(row(df, 169), network="HBO", country_code="US")
    by = {c.column: c for c in game.compare(guess, answer)}
    assert by["Network"].state == "close" and by["Country"].state == "match"
    assert {c.column: c for c in game.compare(dict(guess, country_code="GB"), answer)}["Network"].state == "miss"


def test_rating_bands(df):
    answer = dict(row(df, 169), rating=8.0)

    def rating_cell(value):
        return {c.column: c for c in game.compare(dict(answer, rating=value), answer)}["Rating"]

    assert rating_cell(8.1).state == "match"
    assert (rating_cell(7.5).state, rating_cell(7.5).symbol) == ("close", "↑")
    assert (rating_cell(9.0).state, rating_cell(9.0).symbol) == ("miss", "↓↓")


def test_missing_values_never_crash_or_match(df):
    nan = float("nan")
    guess = dict(row(df, 169), rating=nan, network=None, country_code=nan, status=None)
    by = {c.column: c for c in game.compare(guess, row(df, 169))}
    assert by["Rating"].text == "–" and by["Rating"].state == "miss"
    assert by["Network"].text == "–" and by["Country"].text == "–" and by["Status"].state == "miss"


def test_every_cell_has_a_symbol_so_colour_is_never_the_only_signal(df):
    for cell in game.compare(row(df, 2993), row(df, 169)):
        assert cell.symbol and cell.note


# --- v2: guess matching (Postel) ---------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("The Walking Dead", "walking dead"),
    ("  the   OFFICE ", "office"),
    ("A Discovery of Witches", "discovery of witches"),
    ("Pokémon", "pokemon"),
    ("Law & Order: SVU", "law and order svu"),
    ("M*A*S*H", "m a s h"),
    ("The", "the"),  # nothing left after the article: keep the word
])
def test_normalize_title(text, expected):
    assert game.normalize_title(text) == expected


def test_resolve_guess_ignores_case_accents_and_article(df):
    index = game.title_index(df)
    assert game.resolve_guess("the breaking bad", index) == 169
    assert game.resolve_guess("BREAKING   BAD!", index) == 169


def test_resolve_guess_tolerates_a_small_typo(df):
    index = game.title_index(df)
    assert game.resolve_guess("braking bad", index) == 169
    assert game.resolve_guess("stranger thngs", index) == 2993


def test_resolve_guess_rejects_nonsense_and_empty_text(df):
    index = game.title_index(df)
    assert game.resolve_guess("zzzzzzzz", index) is None
    assert game.resolve_guess("   ", index) is None
    assert game.resolve_guess("the", index) is None


def test_resolve_guess_prefers_the_better_known_show_on_a_tie():
    index = [(1, "office"), (2, "office")]  # same title, the first one is more popular
    assert game.resolve_guess("The Office", index) == 1


def test_guess_options_are_id_name_label_most_popular_first(df):
    options = game.guess_options(df, game.guess_labels(df))
    assert len(options) == len(df) and options[0][0] in set(df["id"])
    assert [169, "Breaking Bad", "Breaking Bad (2008, US)"] in options
    weights = [row(df, i).weight for i, _, _ in options]
    assert weights == sorted(weights, reverse=True)


# --- v2: result line, daily number, presets ------------------------------------------------------

def test_result_line_shows_skips_wrong_guesses_and_the_solved_guess():
    assert game.result_line(["skip", "wrong", "skip"], True, daily_no=12) == "Clue by Clue #12  ⬜🟥⬜🟩  4/6"


def test_result_line_for_a_lost_round_and_a_custom_game():
    assert game.result_line(["wrong"] * 6, False) == "Clue by Clue  🟥🟥🟥🟥🟥🟥  X/6"
    assert game.result_line([], True) == "Clue by Clue  🟩  1/6"


def test_unused_guesses_show_nothing():
    assert game.result_line(["wrong", "wrong"], True) == "Clue by Clue  🟥🟥🟩  3/6"  # solved on 3: no squares for 4-6


def test_a_skip_is_not_a_wrong_guess_in_the_squares():
    assert game.squares(["skip", "wrong"], False) == "⬜🟥"


def test_saved_guesses_become_bars_in_order_with_the_solved_one_last():
    saved = game.saved_guesses(["skip", "wrong"], True)
    assert [(g["skipped"], g["correct"]) for g in saved] == [(True, False), (False, False), (False, True)]
    assert all(g["cells"] == [] for g in saved)  # no tiles were saved
    assert len(game.saved_guesses(["wrong"] * 6, False)) == 6


def test_daily_number_counts_from_the_first_of_december():
    assert game.daily_number(date(2026, 12, 1)) == 1
    assert game.daily_number(date(2026, 12, 12)) == 12
    assert game.daily_number(date(2026, 11, 25)) == 1  # before the launch: never zero or negative


def test_each_preset_is_a_valid_filter_for_the_real_pool_columns(df):
    assert set(game.PRESETS) == {"Classics", "Anime", "Crime night"}
    for name, filters in game.PRESETS.items():
        game.filter_pool(df, filters)  # must not raise


def test_zoom_gets_wider_and_stills_never_go_backwards():
    assert list(game.ZOOM_BY_WRONG) == sorted(game.ZOOM_BY_WRONG, reverse=True)
    assert game.ZOOM_BY_WRONG[0] == 3.0 and game.ZOOM_BY_WRONG[-1] == 1.0
    assert list(game.STILL_BY_WRONG) == sorted(game.STILL_BY_WRONG)
    assert len(game.ZOOM_BY_WRONG) == len(game.STILL_BY_WRONG) == game.MAX_GUESSES


def test_plain_result_line_and_game_text():
    assert game.plain_result_line(4, True, 12) == "Clue by Clue #12  4/6"
    assert game.plain_result_line(6, False) == "Clue by Clue  X/6"
    assert game.game_result_text(["🟥🟩", "🟩"], 9, 12) == "Clue by Clue  9/12\n🟥🟩\n🟩"
