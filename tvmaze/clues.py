"""clues.py: turn one show's data into an ordered list of clues, from vague to obvious.

Everything here is a pure function (no Streamlit, no database), so it is easy to test.
The only network call is the poster download, and it is kept separate from the blur itself.
"""

import html
import io
import json
import random
import re
from dataclasses import dataclass

import requests
from PIL import Image, ImageFilter

# A show with fewer usable clues than this is skipped when rounds are drawn.
MIN_CLUES = 6
MAX_CLUES = 10

BLOCK = "█████"  # what a redacted name is replaced with

# Poster blur radius per sharpness level: level 0 right after the poster appears, level 3 = sharp.
BLUR_RADII = (18, 10, 5, 0)

# Short function words are left alone when redacting single words of the title.
# Blacking out "with" or "from" would make the summary unreadable and hides nothing.
COMMON_WORDS = {
    "about", "after", "again", "also", "before", "being", "between", "both", "could", "does", "down",
    "each", "even", "every", "from", "have", "here", "into", "just", "like", "made", "make", "more",
    "most", "much", "must", "never", "only", "other", "over", "same", "should", "some", "such", "than",
    "that", "their", "them", "then", "there", "these", "they", "this", "those", "through", "under",
    "very", "want", "were", "what", "when", "where", "which", "while", "will", "with", "would", "your",
}

# Episode titles that say nothing about the show ("Pilot", "Episode 3", "Chapter One", "Part 2" ...).
GENERIC_TITLE = re.compile(
    r"^(the\s+)?(pilot|finale|premiere|special|untitled|tba|tbd)\b.*$"
    r"|^(episode|ep\.?|chapter|part|volume|vol\.?|season|series)\s*[\w.-]*$"
    r"|^[\d\s.#:-]+$"
    r"|^(season|series)\s+\w+\s+(premiere|finale)$",
    re.IGNORECASE,
)


@dataclass
class Clue:
    kind: str  # genres, premiere, network, size, rating, episode, poster, characters, summary, actor
    label: str  # short heading shown on the clue card
    text: str
    image_url: str | None = None  # only the poster clue has one


# ----------------------------------------------------------------------------------------------
# Redaction
# ----------------------------------------------------------------------------------------------

def strip_html(raw: str | None) -> str:
    """TVmaze summaries are HTML (<p>, <b>, entities). Return plain text with single spaces."""
    text = re.sub(r"<br\s*/?>|</p>", " ", raw or "", flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _without_article(name: str) -> str:
    return re.sub(r"^(the|a|an)\s+", "", name, flags=re.IGNORECASE)


def redaction_targets(name: str, akas: list[str] | None = None) -> list[str]:
    """Everything that must not appear in a clue: the title, without article, every AKA, and rare title words."""
    phrases = [name, _without_article(name), *(akas or [])]
    words = [
        w for w in re.findall(r"\w+", name)
        if len(w) > 3 and w.lower() not in COMMON_WORDS
    ]
    # Drop tiny strings: a one-letter AKA would black out half the sentence.
    return [t for t in dict.fromkeys(phrases + words) if len(t.strip()) >= 3]


def redact(text: str, names: list[str]) -> str:
    """Replace every name (case-insensitive, whole words only) with BLOCK. Over-redacting is fine, leaking is not."""
    # Longest first, so "Breaking Bad" becomes one block instead of "█████ Bad".
    for name in sorted(set(names), key=len, reverse=True):
        if not name.strip():
            continue
        # (?<!\w) / (?!\w) behave like \b but also work when the name starts or ends with a symbol ("M*A*S*H").
        text = re.sub(rf"(?<!\w){re.escape(name.strip())}(?!\w)", BLOCK, text, flags=re.IGNORECASE)
    return text


# ----------------------------------------------------------------------------------------------
# Single clues
# ----------------------------------------------------------------------------------------------

def _flag(country_code: str | None) -> str:
    """'US' -> 🇺🇸 (two regional-indicator letters)."""
    if not country_code or len(country_code) != 2 or not country_code.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in country_code.upper())


def _year(iso_date: str | None) -> str | None:
    return iso_date[:4] if iso_date else None


def _genres_clue(row: dict) -> Clue | None:
    genres = json.loads(row["genres"]) if isinstance(row["genres"], str) else list(row["genres"] or [])
    text = " · ".join(genres) or row.get("type")
    return Clue("genres", "Genres", text) if text else None


def _premiere_clue(row: dict) -> Clue | None:
    start = _year(row.get("premiered"))
    if not start:
        return None
    end = _year(row.get("ended"))
    if row.get("status") == "Running":
        tail = "still running"
    elif row.get("status") == "Ended":
        tail = f"ended in {end}" if end else "ended"
    else:
        tail = ""
    return Clue("premiere", "Premiere", f"Premiered in {start}" + (f" · {tail}" if tail else ""))


def _network_clue(row: dict, details: dict) -> Clue | None:
    network = row.get("network")
    code = row.get("country_code")
    if not network and not code:
        return None
    parts = []
    if code:
        parts.append(f"{_flag(code)} {code}".strip())
    if network:
        # Streaming shows have no network in the API, only a webChannel; say so, it is a real hint.
        streaming = not details.get("network") and details.get("webChannel")
        parts.append(f"{network} (streaming)" if streaming else network)
    return Clue("network", "Where it aired", " · ".join(parts))


def _regular_episodes(details: dict) -> list[dict]:
    episodes = (details.get("_embedded") or {}).get("episodes") or []
    regular = [e for e in episodes if e.get("type", "regular") == "regular"]
    return regular or episodes  # a show of only specials still has episodes


def _size_clue(row: dict, details: dict) -> Clue | None:
    episodes = _regular_episodes(details)
    if not episodes:
        return None
    seasons = len({e.get("season") for e in episodes})
    text = f"{seasons} season{'s' if seasons != 1 else ''} · {len(episodes)} episode{'s' if len(episodes) != 1 else ''}"
    minutes = row.get("runtime") or details.get("averageRuntime") or details.get("runtime")
    if minutes:
        text += f" · about {int(minutes)} min each"
    return Clue("size", "Size", text)


def _rating_clue(row: dict) -> Clue | None:
    rating = row.get("rating")
    return Clue("rating", "Rating", f"TVmaze rating {rating:.1f} / 10") if rating else None


def _episode_clue(row: dict, details: dict, targets: list[str]) -> Clue | None:
    candidates = []
    for ep in _regular_episodes(details):
        title = (ep.get("name") or "").strip()
        # Skip generic titles and any title the redaction would change (= it contains a name).
        if len(title) < 3 or GENERIC_TITLE.match(title) or redact(title, targets) != title:
            continue
        candidates.append(ep)
    if not candidates:
        return None
    # Seeded by the show id: the same show always shows the same episode.
    ep = random.Random(int(row["id"])).choice(candidates)  # int(): pandas gives numpy ints, which random rejects
    where = f"season {ep['season']}, episode {ep['number']}" if ep.get("season") and ep.get("number") else ""
    return Clue("episode", "An episode title", f"“{ep['name'].strip()}”" + (f" ({where})" if where else ""))


def _poster_clue(row: dict) -> Clue | None:
    url = row.get("image_medium")
    return Clue("poster", "Poster", "The poster, blurred. It gets sharper with every new clue.", url) if url else None


def _cast(details: dict) -> list[dict]:
    return (details.get("_embedded") or {}).get("cast") or []


def _characters_clue(details: dict, targets: list[str]) -> Clue | None:
    names = []
    for member in _cast(details):
        # self=True means the person plays themself (talk shows): that would leak the actor clue early.
        if member.get("self"):
            continue
        name = ((member.get("character") or {}).get("name") or "").strip()
        if name and name not in names:
            names.append(redact(name, targets))
        if len(names) == 2:
            break
    if not names:
        return None
    return Clue("characters", "Characters", " and ".join(names))


def _summary_clue(row: dict, details: dict, targets: list[str]) -> Clue | None:
    text = strip_html(row.get("summary") or details.get("summary"))
    if not text:
        return None
    if len(text) > 500:  # keep the card readable; cut at the end of a sentence if possible
        cut = text[:500]
        text = cut[: cut.rfind(". ") + 1] if ". " in cut else cut.rstrip() + "…"
    return Clue("summary", "Summary", redact(text, targets))


def _actor_clue(details: dict) -> Clue | None:
    for member in _cast(details):
        name = ((member.get("person") or {}).get("name") or "").strip()
        if name:
            return Clue("actor", "Lead actor", name)
    return None


# ----------------------------------------------------------------------------------------------
# The whole list
# ----------------------------------------------------------------------------------------------

def build_clues(show_row, details: dict, akas: list[dict]) -> list[Clue]:
    """All usable clues for one show, vague to obvious. A clue the data cannot support is simply left out.

    show_row: a row of the `shows` table (dict or sqlite3.Row); details: /shows/:id with cast + episodes
    embedded; akas: /shows/:id/akas as returned by the API.
    """
    # A row taken from a pandas DataFrame has NaN where the database has NULL, and NaN is truthy.
    # Turn it back into None so every "if value" check below works.
    row = {k: (None if isinstance(v, float) and v != v else v) for k, v in dict(show_row).items()}
    targets = redaction_targets(row["name"], [a["name"] for a in akas or [] if a.get("name")])
    clues = [
        _genres_clue(row),
        _premiere_clue(row),
        _network_clue(row, details),
        _size_clue(row, details),
        _rating_clue(row),
        _episode_clue(row, details, targets),
        _poster_clue(row),
        _characters_clue(details, targets),
        _summary_clue(row, details, targets),
        _actor_clue(details),
    ]
    return [c for c in clues if c is not None]


# ----------------------------------------------------------------------------------------------
# v2: episode stills and the four text clues of the board
# ----------------------------------------------------------------------------------------------

STILL_COUNT = 4  # the board shows up to 4 different stills in one round
MIN_STILLS = 1  # a show needs at least one episode image to be playable
MIN_TEXT_CLUES = 2  # ... and at least two of the four text clues
TEXT_CLUE_KINDS = ("episode", "characters", "summary", "actor")  # the order they appear in


@dataclass(frozen=True)
class Still:
    """An episode image and the point it is zoomed in on (percent from the left / top)."""

    url: str
    x: int
    y: int


def pick_stills(details: dict, seed: int, count: int = STILL_COUNT) -> list[Still]:
    """Up to `count` different episode stills, with a random focus point each. Same seed, same result.

    Every TVmaze episode has its own image (1920x1080 in `original`), embedded in the details we fetch anyway.
    """
    episodes = [e for e in _regular_episodes(details) if ((e.get("image") or {}).get("original"))]
    rng = random.Random(seed)
    picked = rng.sample(episodes, min(count, len(episodes)))
    # The focus stays away from the edges (25..75 %), so a 3x zoom always shows part of the picture's middle.
    return [Still(e["image"]["original"], rng.randint(25, 75), rng.randint(25, 75)) for e in picked]


def text_clues(show_row, details: dict, akas: list[dict]) -> list[Clue]:
    """The clues that are words: an episode title, two characters, the redacted summary, the lead actor (in that order)."""
    by_kind = {c.kind: c for c in build_clues(show_row, details, akas)}
    return [by_kind[kind] for kind in TEXT_CLUE_KINDS if kind in by_kind]


# ----------------------------------------------------------------------------------------------
# Poster
# ----------------------------------------------------------------------------------------------

def download_image(url: str) -> Image.Image:
    """Fetch a poster. The app caches this with st.cache_data so each poster is downloaded once."""
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    return Image.open(io.BytesIO(response.content)).convert("RGB")


def blur_image(image: Image.Image, level: int) -> Image.Image:
    """Level 0 = very blurry ... level 3 = sharp. Levels outside the range are clamped."""
    radius = BLUR_RADII[max(0, min(level, len(BLUR_RADII) - 1))]
    return image.filter(ImageFilter.GaussianBlur(radius)) if radius else image


def blurred_poster(url: str, level: int) -> Image.Image:
    return blur_image(download_image(url), level)
