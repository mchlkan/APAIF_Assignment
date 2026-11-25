"""clues.py: the material of one round, made from one show's API data: episode stills and four text clues.

Everything here is a pure function (no Streamlit, no database, no network), so it is easy to test.
The other facts about a show (year, genres, network ...) are not clues any more: they come from the pool and
are shown as the comparison tiles after each guess (game.compare).
"""

import html
import random
import re
from dataclasses import dataclass

BLOCK = "█████"  # what a redacted name is replaced with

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
    kind: str  # episode, characters, summary, actor
    label: str  # short heading shown above the text
    text: str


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

def _regular_episodes(details: dict) -> list[dict]:
    episodes = (details.get("_embedded") or {}).get("episodes") or []
    regular = [e for e in episodes if e.get("type", "regular") == "regular"]
    return regular or episodes  # a show of only specials still has episodes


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
# What a round is made of
# ----------------------------------------------------------------------------------------------

STILL_COUNT = 4  # the board shows up to 4 different stills in one round
MIN_STILLS = 1  # a show needs at least one episode image to be playable
MIN_TEXT_CLUES = 2  # ... and at least two of the four text clues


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
    """The clues that are words, in the order they appear: an episode title, two characters, the redacted summary,
    the lead actor. A clue the data cannot support is left out.

    show_row: a row of the pool (dict, sqlite3.Row or pandas Series); details: /shows/:id with cast + episodes
    embedded; akas: /shows/:id/akas as returned by the API.
    """
    # A row taken from a pandas DataFrame has NaN where the database has NULL, and NaN is truthy.
    # Turn it back into None so every "if value" check below works.
    row = {k: (None if isinstance(v, float) and v != v else v) for k, v in dict(show_row).items()}
    targets = redaction_targets(row["name"], [a["name"] for a in akas or [] if a.get("name")])
    clues = [
        _episode_clue(row, details, targets),
        _characters_clue(details, targets),
        _summary_clue(row, details, targets),
        _actor_clue(details),
    ]
    return [c for c in clues if c is not None]
