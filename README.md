# Applied Programming & AI Fundamentals — Individual Assignment

Nova SBE, Applied Programming & AI Fundamentals. This repository contains three projects, one folder each:

| # | Project | What it is | Folder |
|---|---|---|---|
| 1 | Momentum Dash replica: **Verdant Tab** | Chrome new-tab extension: daily photo, clock, focus of the day, Pomodoro timer, focus streak, weather, quote, to-dos | [`momentum-dash/`](momentum-dash/) |
| 2 | Books to Scrape | Scrapes all 1,000 books from books.toscrape.com into Supabase (Postgres) and presents them in a Streamlit "bookshop" app with filters, book details and insights. [Live demo](https://ap-books-to-scrape.streamlit.app/) | [`books-to-scrape/`](books-to-scrape/) |
| 3 | TVmaze API: **Clue by Clue** | Guess-the-TV-show game on the public TVmaze API: a zoomed episode still, six guesses with feedback on every wrong guess, Easy / Medium / Hard or any "top N" shows, a daily puzzle and stats saved in SQLite, in Streamlit | [`tvmaze/`](tvmaze/) |

Each project folder has its own `README.md` (purpose, data, persistence, usage, setup, learning, limitations) and an `AUDIT.md` documenting the pre-publication audit.

## Environment
Python projects use one conda environment for the Python version only; packages are installed with pip from each project's `requirements.txt`:

```bash
conda create -n apaif python=3.12
conda activate apaif
pip install -r <project>/requirements.txt
```

Any Python 3.12 virtual environment works as well. The Momentum Dash extension itself needs no Python; only its optional developer scripts in `momentum-dash/tools/` use Python 3.9+ (standard library only).
