"""app.py through Streamlit's AppTest: the home page and the start of a round. No network, a throwaway database.

AppTest cannot click the board (a custom component has no widget that AppTest can drive), so what the board does is
tested through game.py (the rules) and checked by hand in the browser. What is tested here is the part around it.
"""

import json
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import pool

APP = str(Path(__file__).resolve().parent.parent / "app.py")
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def app(tmp_path, monkeypatch):
    """The app with an empty temporary database, which it fills from the committed snapshot (2,648 shows)."""
    monkeypatch.setenv("TVMAZE_DB_PATH", str(tmp_path / "test.db"))
    # The app caches its connection and pool for the whole process; without this the second test would reuse
    # the database of the first one.
    st.cache_resource.clear()
    return AppTest.from_file(APP, default_timeout=30)


def fake_details(conn, show_id, api=None):
    """Stands in for pool.get_details: the real Breaking Bad data of the fixtures for every show."""
    details = json.loads((FIXTURES / "details_169.json").read_text(encoding="utf-8"))
    akas = json.loads((FIXTURES / "akas_169.json").read_text(encoding="utf-8"))
    return details, akas


def labels(buttons):
    return [b.label for b in buttons]


def test_home_page_has_one_primary_button_a_level_picker_and_three_presets(app):
    app.run()
    assert not app.exception
    assert app.title[0].value == "Clue by Clue"
    primary = [b.label for b in app.button if b.proto.type == "primary"]
    assert primary == ["Play"]
    assert {"Classics", "Anime", "Crime night"} <= set(labels(app.button))
    assert app.button_group(key="home_level").value == "Medium"


def test_play_uses_the_level_chosen_on_home(app, monkeypatch):
    monkeypatch.setattr(pool, "get_details", fake_details)
    app.run()
    app.button_group(key="home_level").set_value("Easy").run()
    app.button(key="play").click().run()
    assert not app.exception
    assert app.session_state["game_custom"]["filters"].top == 100


def test_custom_game_takes_any_top_number(app):
    app.run()
    app.button[[b.label for b in app.button].index("Custom game")].click().run()
    app.button_group(key="f_level").set_value("Pick a number").run()
    app.number_input(key="f_top").set_value(40).run()
    assert not app.exception
    assert any("40 best-known" in c.value for c in app.caption)


def test_play_starts_a_round_with_five_shows_queued(app, monkeypatch):
    monkeypatch.setattr(pool, "get_details", fake_details)
    app.run()
    app.button(key="play").click().run()
    assert not app.exception
    game = app.session_state["game_custom"]
    assert game["round_no"] == 1 and game["rounds"] == 5
    assert game["round"]["status"] == "playing" and game["round"]["guesses"] == []
    assert len(game["round"]["stills"]) >= 1


def test_a_preset_starts_a_game_with_its_filters(app, monkeypatch):
    monkeypatch.setattr(pool, "get_details", fake_details)
    app.run()
    app.button(key="preset_Crime night").click().run()
    assert not app.exception
    assert app.session_state["game_custom"]["filters"].genres == ("Crime",)


def test_unreachable_api_shows_a_message_and_a_retry(app, monkeypatch):
    def down(conn, show_id, api=None):
        raise ConnectionError("no internet")

    monkeypatch.setattr(pool, "get_details", down)
    app.run()
    app.button(key="play").click().run()
    assert not app.exception
    assert app.error[0].proto.title == "Can't reach TVmaze"
    assert "retry" in [b.key for b in app.button]


def test_custom_game_page_shows_filters_and_a_live_count(app):
    app.run()
    next(b for b in app.button if b.label == "Custom game").click().run()
    assert not app.exception
    assert app.title[0].value == "Custom game"
    assert any("shows match" in m.value for m in app.markdown)


def test_empty_pool_shows_an_explanation_instead_of_crashing(app, monkeypatch):
    monkeypatch.setattr(pool, "ensure_pool", lambda conn, *a, **k: 0)  # no snapshot, no shows
    app.run()
    assert not app.exception
    assert app.error[0].proto.title == "No shows loaded"
