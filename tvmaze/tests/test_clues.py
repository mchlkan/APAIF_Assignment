"""clues.py: clue building on the three fixture shows, redaction, and the poster blur (no network)."""

import json
from pathlib import Path

import pytest
from PIL import Image

import clues
from clues import BLOCK, Clue, build_clues, redact

FIXTURES = Path(__file__).parent / "fixtures"
POOL = {row["id"]: row for row in json.loads((FIXTURES / "sample_pool.json").read_text(encoding="utf-8"))}


def load(show_id):
    details = json.loads((FIXTURES / f"details_{show_id}.json").read_text(encoding="utf-8"))
    akas = json.loads((FIXTURES / f"akas_{show_id}.json").read_text(encoding="utf-8"))
    return POOL[show_id], details, akas


def kinds(show_id):
    return [c.kind for c in build_clues(*load(show_id))]


# --- build_clues on the fixtures -------------------------------------------------------------

def test_breaking_bad_has_all_ten_clues_in_order():
    assert kinds(169) == [
        "genres", "premiere", "network", "size", "rating", "episode", "poster", "characters", "summary", "actor",
    ]


def test_breaking_bad_clue_texts():
    by_kind = {c.kind: c for c in build_clues(*load(169))}
    assert by_kind["genres"].text == "Drama · Crime · Thriller"
    assert by_kind["premiere"].text == "Premiered in 2008 · ended in 2019"
    assert "🇺🇸 US · AMC" == by_kind["network"].text
    assert by_kind["size"].text.startswith("5 seasons · 62 episodes · about 60 min")
    assert by_kind["rating"].text == "TVmaze rating 9.2 / 10"
    assert by_kind["actor"].text == "Bryan Cranston"
    assert by_kind["poster"].image_url == POOL[169]["image_medium"]
    assert "Walter White" in by_kind["characters"].text


def test_streaming_show_without_country():
    by_kind = {c.kind: c for c in build_clues(*load(2993))}
    assert by_kind["network"].text == "Netflix (streaming)"  # no flag, no country code


def test_show_without_cast_and_rating_skips_those_clues():
    result = kinds(153)  # Utopia
    assert "rating" not in result and "characters" not in result and "actor" not in result
    assert len(result) >= clues.MIN_CLUES  # still playable


def test_build_clues_is_deterministic():
    assert build_clues(*load(169)) == build_clues(*load(169))


def test_dataframe_row_with_nan_behaves_like_null():
    # pandas turns SQL NULL into NaN; the clue builder must treat it as "missing", not as a value.
    nan = float("nan")
    row = dict(POOL[153], rating=nan, image_medium=nan, runtime=nan, country_code=nan)
    result = {c.kind: c for c in build_clues(row, load(153)[1], [])}
    assert "rating" not in result and "poster" not in result
    assert "nan" not in result["size"].text and ".0" not in result["size"].text


def test_show_with_almost_no_data_gives_few_clues():
    row = dict(POOL[169], image_medium=None, summary=None, rating=None, network=None, country_code=None, genres="[]")
    result = build_clues(row, {"_embedded": {}}, [])
    assert [c.kind for c in result] == ["genres", "premiere"]  # genres falls back to the type
    assert len(result) < clues.MIN_CLUES


@pytest.mark.parametrize("show_id", [169, 153, 2993])
def test_no_clue_leaks_the_show_name(show_id):
    row, details, akas = load(show_id)
    names = [row["name"]] + [a["name"] for a in akas]
    # The actor clue is a person's name, and the name itself is only checked for the text clues.
    for clue in build_clues(row, details, akas):
        if clue.kind in ("summary", "episode", "characters"):
            for name in names:
                assert name.lower() not in clue.text.lower(), (clue.kind, name)


def test_summary_is_redacted_and_plain_text():
    summary = next(c for c in build_clues(*load(169)) if c.kind == "summary")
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
    row = dict(POOL[169])
    clue = next(c for c in build_clues(row, details, []) if c.kind == "episode")
    assert "Ozymandias" in clue.text and "season 5, episode 14" in clue.text


def test_episode_clue_skips_titles_containing_the_show_name():
    details = {"_embedded": {"episodes": [{"name": "Breaking Bad: The Return", "season": 1, "number": 1}]}}
    assert "episode" not in [c.kind for c in build_clues(dict(POOL[169]), details, [])]


def test_characters_skip_people_playing_themselves():
    details = {"_embedded": {"cast": [
        {"person": {"name": "Host Person"}, "character": {"name": "Host Person"}, "self": True},
        {"person": {"name": "A"}, "character": {"name": "Hero"}, "self": False},
    ]}}
    clue = next(c for c in build_clues(dict(POOL[169]), details, []) if c.kind == "characters")
    assert clue.text == "Hero"
    assert next(c for c in build_clues(dict(POOL[169]), details, []) if c.kind == "actor").text == "Host Person"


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


# --- poster ----------------------------------------------------------------------------------

def test_blur_levels_get_sharper(monkeypatch):
    # A black/white striped image: blur lowers the contrast, so the pixel range shrinks.
    image = Image.new("RGB", (60, 60), "black")
    for x in range(0, 60, 6):
        image.paste("white", (x, 0, x + 3, 60))

    def spread(level):
        low, high = clues.blur_image(image, level).convert("L").getextrema()
        return high - low

    spreads = [spread(level) for level in range(4)]
    assert spreads == sorted(spreads)  # strictly not decreasing: more level, more detail
    assert spreads[0] < spreads[3] == 255
    assert clues.blur_image(image, 99).tobytes() == image.tobytes()  # clamped to sharp


def test_blurred_poster_downloads_then_blurs(monkeypatch):
    image = Image.new("RGB", (20, 20), "red")
    monkeypatch.setattr(clues, "download_image", lambda url: image)
    assert clues.blurred_poster("http://x/y.jpg", 0).size == (20, 20)


# --- v2: stills and text clues ------------------------------------------------------------------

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


def test_text_clues_come_in_the_board_order():
    assert [c.kind for c in clues.text_clues(*load(169))] == ["episode", "characters", "summary", "actor"]


def test_text_clues_skip_what_the_data_lacks():
    assert [c.kind for c in clues.text_clues(*load(153))] == ["episode", "summary"]  # no cast
