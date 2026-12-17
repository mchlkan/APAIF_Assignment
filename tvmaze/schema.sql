-- TVmaze guess-the-show game: SQLite schema.
-- Executed by db.init() on every connect; "if not exists" makes that safe to repeat.

-- The game pool: well-known shows from the TVmaze /shows index (filled by pool.py).
create table if not exists shows (
  id integer primary key,          -- TVmaze show id
  name text not null,
  type text,
  language text,
  genres text not null,            -- JSON list, e.g. '["Drama","Crime"]'
  status text,                     -- Running / Ended / To Be Determined / In Development
  runtime integer,                 -- runtime, or averageRuntime when runtime is null
  premiered text,                  -- ISO date
  ended text,
  premiered_year integer,          -- derived, for the era filter
  rating real,
  weight integer,                  -- TVmaze popularity score 0-100
  rank integer,                    -- 1 = most recognisable show (pool.assign_rank); Easy/Medium/Hard = top 100/200/500
  network text,                    -- network name, or webChannel name for streaming shows
  country_code text,
  country text,
  image_medium text,
  image_original text,
  summary text,                    -- raw HTML from the API
  tvmaze_url text,
  updated_at text
);

-- Cache of the per-round API calls, so a show is fetched at most once.
create table if not exists show_details (
  show_id integer primary key references shows(id),
  details_json text not null,      -- /shows/:id?embed[]=cast&embed[]=episodes, as returned
  akas_json text not null,         -- /shows/:id/akas, as returned
  fetched_at text not null
);

-- Play history: one row per game ...
create table if not exists games (
  id integer primary key autoincrement,
  mode text not null check (mode in ('custom', 'daily')),
  daily_date text,                 -- YYYY-MM-DD for daily games, null for custom games
  filters_json text,               -- the filters a custom game was played with
  rounds_planned integer not null,
  score integer not null default 0,
  started_at text not null,
  finished_at text
);

-- At most one daily game per day.
create unique index if not exists games_one_daily_per_day on games(daily_date) where mode = 'daily';

-- ... and one row per round.
create table if not exists rounds (
  id integer primary key autoincrement,
  game_id integer not null references games(id),
  round_no integer not null,
  show_id integer not null,
  clues_used integer not null,     -- how many clues were visible when the round ended
  solved integer not null check (solved in (0, 1)),
  wrong_guesses integer not null,
  points integer not null
);
