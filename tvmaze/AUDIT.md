# Audit: Clue by Clue (TVmaze)

This is the pre-publication audit of this folder, which the assignment requires. The file is sanitized. It records what
was checked and what was done, but contains no secret values or personal details.

## How the audit was run

| | |
|---|---|
| **Tool** | Claude Code (Anthropic). The auditor is a separate, read-only agent (Claude Sonnet). |
| **Setup** | A fresh agent with **no context** from building the project, started in `tvmaze/` and **read-only**: no file changes, no code execution, no commits. |
| **Prompt** | The course audit prompt, word for word. |
| **Scope** | All tracked files in `tvmaze/`, the root `.gitignore`, the requirements, the theme config, the README, the plan and the committed data, searched for secrets and personal paths. |

**What the prompt checks:**
- Secrets, credentials and personal data
- Files that should be excluded (local config, caches, dependency folders, generated files)
- `.gitignore` rules
- Dependencies, setup instructions and config examples
- README coverage (purpose, data collection, persistence, user interaction, setup, learning, limitations)

I kept the raw report of each run outside the repository. Below is the sanitized summary, with my decision on each
finding.

## Run 1: 17 Dec 2026 (commit `b19898e`)

**Result:** no secrets, keys or `.env` files. The TVmaze API is public and needs no key, so this project has no config
example to provide. The local database `data/tvmaze.db` is ignored and was never tracked. Caches, `.DS_Store` and
Streamlit's `secrets.toml` are ignored. `.streamlit/config.toml` contains only the theme. The code contains no personal
absolute paths. The README covers every required topic, and the screenshots it links exist.

### Findings and decisions

| # | Finding | Type | Decision | What I did |
|---|---|---|---|---|
| 1.1 | Two stray lines in the README above "Learning": an internal note left from pasting in my Learning text, which showed up as visible text | Confirmed | **Fixed** | Deleted them |
| 1.2 | The README links `AUDIT.md`, which didn't exist yet | Confirmed | **Fixed** | Wrote this file before run 2, so that run 2 audits it too |
| 1.3 | The README says "I … pushed", which must be true when the repository is published | Confirmed (minor) | **Keep** | I push the final state myself before submitting |
| 1.4 | `data/pool_snapshot.json` (2.6 MB of TVmaze data) is committed; is its licence clear next to the repository's MIT licence? | Possible | **Fixed** | The README now says that the snapshot and the test fixtures are TVmaze data under CC BY-SA 4.0, and that the MIT licence covers only the code |
| 1.5 | The test fixtures contain real cast and character names | Possible | **No change** | They are public TVmaze data, used for offline tests |
| 1.6 | `.pytest_cache/` exists locally | Possible | **No change** | It is ignored and untracked |
| 1.7 | The pinned package versions were not checked | Could not verify | **Verified** | The tests (147) run in an environment installed from `requirements.txt`. A separate check found no imports that are missing from it, and nothing still imports Pillow, which was removed |
| 1.8 | The tests and the app were not run | Could not verify | **Verified** | See *Verification* |
| 1.9 | The screenshots were not viewed | Could not verify | **Checked** | All three show only the app, with no address bar or personal data |

## Run 2: 17 Dec 2026 (commit `587ac7b`, after the run 1 fixes)

This run used the same setup: a new agent without context and the same prompt. It had three extra instructions: check
that the README and this file match the repository, view the screenshots, and search the Git history of this folder for
key-like strings.

**Result:** no blocking issues.
- The history search found no key-like strings in any of the 32 commits that touch this folder. All of those commits
  use the GitHub noreply address.
- The screenshots show only the app.
- Every file that the README and this file name exists.
- The pool size (2,648 shows, 2.7 MB), the popularity cut-off (93), the levels (100 / 200 / 500) and the start date of
  the daily puzzle all match the code.

| # | Finding | Type | Decision | What I did |
|---|---|---|---|---|
| 2-1 | The number of pages for a full pool build differs: 384 in Data collection, "about 380" in Setup, "~360 calls" in `build_pool.py` | Confirmed (cosmetic) | **Fixed** | All three now say 384, the number the full build reached |
| 2-2 | The result-line example has `#12`, but the solved screenshot has no number | Confirmed (cosmetic) | **Fixed** | The README now says that only the daily puzzle has a number |
| 2-3 | The "Run 2" section of this file was still empty | Confirmed | **Fixed** | This section |
| 2-4 | "I … pushed" must be true at submission | Confirmed (minor) | **Keep** | Same as 1.3 |
| 2-5 | `docs/plan.md` mentions me by first name and contains the notes on how the agents worked | Recommendation | **Keep** | It is tracked on purpose: it documents the decisions and the multi-agent build |
| 2-6 | A short `NOTICE` for the CC BY-SA data could be added | Recommendation | **No change** | The README already states the data licence and that MIT covers only the code |
| 2-7 | Test count, package versions and timing claims were not checked (no code run) | Could not verify | **Verified** | See *Verification*. The timings are measured values recorded during the build |
| 2-8 | The screenshots show celebrities in TVmaze episode stills | Possible | **No change** | These are public promotional images, loaded from TVmaze under its licence |

The only changes after run 2 were the cosmetic ones above. No code changed.

## Verification

- **Tests:** 147 offline tests pass (`python -m pytest -q`). They cover the API client with saved responses, building
  the pool and ranking it, the database, game rules (filters, comparison, scoring, result line, daily pick), the
  history, and the app with Streamlit's `AppTest`.
- **Live API:** `python build_pool.py --max-pages 1` fetched 240 shows and kept 186, with no errors.
- **App:**
  - A fresh database fills itself from the snapshot with all 2,648 shows, each with a rank.
  - Started headless, the app answers with HTTP 200 and its health check is ok.
  - Full rounds were played in the browser after each playtest change: solved rounds, a lost round and the daily
    puzzle, including a reload of the finished daily.
- **Ignore rules:** `git check-ignore` confirms that `data/tvmaze.db` is ignored. No `.db`, `.env` or `__pycache__`
  file is tracked.

## Remaining limitations

- **The audit can't prove the project is safe.** The secret search is pattern-based, and the auditor ran no code.
  Runtime behaviour was tested separately (see *Verification*).
- **Commit history:** some early commits of project 1 carry a personal email address. This is documented in
  [`../momentum-dash/AUDIT.md`](../momentum-dash/AUDIT.md). All commits of this project use the GitHub noreply address.
- **Hosting:** on Streamlit Community Cloud the SQLite file is temporary and shared, so stats reset there (see README,
  Limitations).
