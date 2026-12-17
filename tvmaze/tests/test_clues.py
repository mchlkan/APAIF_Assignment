"""clues.py: text clues on the three fixture shows, redaction, and the episode stills (no network)."""

import json
from pathlib import Path

import pytest

import clues
from clues import BLOCK, redact, text_clues

FIXTURES = Path(__file__).parent / "fixtures"
POOL = {row["id"]: row for row in json.loads((FIXTURES / "sample_pool.json").read_text(encoding="utf-8"))}


def load(show_id):
    details = json.loads((FIXTURES / f"details_{show_id}.json").read_text(encoding="utf-8"))
    akas = json.loads((FIXTURES / f"akas_{show_id}.json").read_text(encoding="utf-8"))
    return POOL[show_id], details, akas


def kinds(show_id):
    return [c.kind for c in text_clues(*load(show_id))]


# --- text_clues on the fixtures --------------------------------------------------------------

def test_breaking_bad_has_all_four_text_clues_in_order():
    assert kinds(169) == ["episode", "characters", "summary", "actor"]


def test_breaking_bad_clue_texts():
    by_kind = {c.kind: c for c in text_clues(*load(169))}
    assert by_kind["actor"].text == "Bryan Cranston"
    assert "Walter White" in by_kind["characters"].text
    assert by_kind["episode"].text.startswith("“") and "season" in by_kind["episode"].text


def test_show_without_cast_skips_characters_and_actor():
    assert kinds(153) == ["episode", "summary"]  # Utopia in the fixtures has no cast


def test_text_clues_are_deterministic():
    assert text_clues(*load(169)) == text_clues(*load(169))


def test_dataframe_row_with_nan_behaves_like_null():
    # pandas turns SQL NULL into NaN; the clue builder must treat it as "missing", not as a value.
    row = dict(POOL[153], summary=float("nan"))
    result = text_clues(row, {"_embedded": {"episodes": load(153)[1]["_embedded"]["episodes"]}}, [])
    assert [c.kind for c in result] == ["episode"]  # no summary text anywhere: no summary clue (and no "nan")


def test_show_with_almost_no_data_gives_no_text_clues():
    row = dict(POOL[169], summary=None)
    assert text_clues(row, {"_embedded": {}}, []) == []


@pytest.mark.parametrize("show_id", [169, 153, 2993])
def test_no_clue_leaks_the_show_name(show_id):
    row, details, akas = load(show_id)
    names = [row["name"]] + [a["name"] for a in akas]
    # The actor clue is a person's name, so only the text clues about the show are checked.
    for clue in text_clues(row, details, akas):
        if clue.kind in ("summary", "episode", "characters"):
            for name in names:
                assert name.lower() not in clue.text.lower(), (clue.kind, name)


def test_summary_is_redacted_and_plain_text():
    summary = next(c for c in text_clues(*load(169)) if c.kind == "summary")
    assert "<" not in summary.text and BLOCK in summary.text
    assert "Breaking Bad" not in summary.text and "Breaking" not in summary.text


def test_episode_clue_skips_generic_titles():
    details = {
        "_embedded": {"episodes": [
            {"name": "Pilot", "season": 1, "number": 1, "type": "regular"},
            {"name": "Chapter One", "season": 1, "number": 2, "type": "regular"},
            {"name": "Episode 3", "season": 1, "number": 3, "type": "regular"},
            {"name": "Ozymandias", "season": 5, "number": 14, "type": "regular"},
        ]}
    }
    clue = next(c for c in text_clues(dict(POOL[169]), details, []) if c.kind == "episode")
    assert "Ozymandias" in clue.text and "season 5, episode 14" in clue.text


def test_episode_clue_skips_titles_containing_the_show_name():
    details = {"_embedded": {"episodes": [{"name": "Breaking Bad: The Return", "season": 1, "number": 1}]}}
    assert "episode" not in [c.kind for c in text_clues(dict(POOL[169]), details, [])]


def test_characters_skip_people_playing_themselves():
    details = {"_embedded": {"cast": [
        {"person": {"name": "Host Person"}, "character": {"name": "Host Person"}, "self": True},
        {"person": {"name": "A"}, "character": {"name": "Hero"}, "self": False},
    ]}}
    result = {c.kind: c for c in text_clues(dict(POOL[169]), details, [])}
    assert result["characters"].text == "Hero"
    assert result["actor"].text == "Host Person"


def test_numpy_integer_ids_work_as_seed():
    # A pandas row hands over numpy integers; random.Random refuses those.
    import numpy

    row = dict(POOL[169], id=numpy.int64(169))
    assert text_clues(row, load(169)[1], load(169)[2]) == text_clues(*load(169))


# --- redact ----------------------------------------------------------------------------------

def test_redact_is_case_insensitive_and_whole_word():
    assert redact("the OFFICE is not an Officer", ["office"]) == f"the {BLOCK} is not an Officer"


def test_redact_longest_name_first():
    assert redact("Breaking Bad is great", ["Bad", "Breaking Bad"]) == f"{BLOCK} is great"


def test_redact_handles_possessive_and_symbols():
    assert redact("Utopia's plot", ["Utopia"]) == f"{BLOCK}'s plot"
    assert redact("Watch M*A*S*H tonight", ["M*A*S*H"]) == f"Watch {BLOCK} tonight"


def test_redaction_targets_include_article_less_name_akas_and_rare_words():
    targets = clues.redaction_targets("The Walking Dead", ["Les Morts"])
    assert {"The Walking Dead", "Walking Dead", "Les Morts", "Walking"} <= set(targets)
    assert "the" not in [t.lower() for t in targets]


def test_redaction_targets_leave_common_words_alone():
    assert "with" not in clues.redaction_targets("Dinner with Friends")  # common word
    assert "Friends" in clues.redaction_targets("Dinner with Friends")


def test_strip_html():
    assert clues.strip_html("<p>One <b>two</b><br>three &amp; four</p>") == "One two three & four"
    assert clues.strip_html(None) == ""


# --- stills ----------------------------------------------------------------------------------

def test_pick_stills_returns_distinct_original_images_with_focus_points():
    details = load(169)[1]
    stills = clues.pick_stills(details, seed=169)
    assert len(stills) == clues.STILL_COUNT and len({s.url for s in stills}) == len(stills)
    assert all("original" in s.url and 25 <= s.x <= 75 and 25 <= s.y <= 75 for s in stills)


def test_pick_stills_is_seeded():
    details = load(169)[1]
    assert clues.pick_stills(details, 169) == clues.pick_stills(details, 169)
    assert clues.pick_stills(details, 169) != clues.pick_stills(details, 170)


def test_pick_stills_skips_episodes_without_an_image_and_handles_none():
    details = {"_embedded": {"episodes": [
        {"name": "A", "image": None}, {"name": "B"},
        {"name": "C", "image": {"medium": "m", "original": "http://x/c.jpg"}},
    ]}}
    assert [s.url for s in clues.pick_stills(details, 1)] == ["http://x/c.jpg"]
    assert clues.pick_stills({"_embedded": {}}, 1) == []
