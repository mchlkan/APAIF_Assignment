"""board: the game board of Clue by Clue as one Streamlit custom component (CCv2).

Plain Streamlit widgets rerun and redraw on every click, so they cannot flip a row of tiles or zoom a picture out.
This component draws the board in the browser (board.html / board.css / board.js, all in this folder) and
only talks to Python when the player does something. Python stays the source of truth:

    Python -> board:  data (see the comment at the top of board.js): the round so far, as plain dicts
    board -> Python:  one trigger "action": {"type": "guess", "id": 12} or {"type": "guess", "text": "braking bad"},
                      {"type": "skip"}, {"type": "next"}

The board never decides whether a guess is right. It sends the id (or the typed text), Python checks it and sends
the new state back, and the board animates only what is new.
"""

from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent


def _read(name: str) -> str:
    return (HERE / name).read_text(encoding="utf-8")


# Declared once, when this module is imported. (Declaring a component again on every rerun would register its name twice.)
# The files have several lines, so Streamlit treats them as inline code rather than as file paths.
_BOARD = st.components.v2.component(
    "clue_board",
    html=_read("board.html"),
    css=_read("board.css"),
    js=_read("board.js"),
)


def board(data: dict, *, key: str, on_action):
    """Mount the board. `on_action` runs (before the script reruns) when the player does something;
    read the action with st.session_state[key].action."""
    return _BOARD(key=key, data=data, on_action_change=on_action)
