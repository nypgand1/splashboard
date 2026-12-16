# Splashboard

A game dashboard for Taipei Fubon Braves. It reads Sportradar DataCore / Synergy basketball REST API for PLG (`b1vqz`) and EASL (`b1e0z`), lists the selected league and season on Home (`/`), aggregates season statistics on Team Stats (`/team-stats`), computes roster On/Off and WOWY splits on On/Off (`/on-off`), shows Box Score, Rotation, Shot Chart, Lineup Stats, Matchups, Play-By-Play, and Report on the Game page (`/game/<league>/<game_id>`), and manages access on Admin (`/admin`).

## Requirements

- Python 3.10+
- Synergy credentials (see environment variables below)

```bash
python3 -m pip install -r requirements.txt
cp .env.example .env
# fill SYNERGY_PLG_* / SYNERGY_EASL_* credentials (and GOOGLE_CLIENT_* for local OAuth sign-in)
```

## Local run

```bash
uvicorn app:server --host 127.0.0.1 --port 8050 --workers 1
```

Open `http://localhost:8050` (not `127.0.0.1`; browsers do not share the OAuth state cookie across `127.0.0.1` and `localhost`). The live budget is process-local, so the process stays at one worker. Fly uses the same pin in `Procfile`. Authentication uses Google OIDC. Without `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` the process still starts, and `POST /login` answers that sign-in is unavailable. Only the permanent admin email (`linweihao.tw@gmail.com`) is seeded by default; for local sign-in with another Google account, add it to `AUTH_BOOTSTRAP_ADMINS` in `.env`.

## Tests

Tests do not call live Synergy. Running the unit suite requires only installing `requirements.txt`; browser smoke, PDF checks, and audit/lint tools require `requirements-dev.txt` (`python3 -m pip install -r requirements-dev.txt`). `.env` is optional.

Unit suite (every change):

```bash
python3 -m unittest discover -s tests -v
```

You can also run the unit suite via pytest (using `pythonpath = .` from `pytest.ini`):

```bash
python3 -m pytest tests --ignore=tests/e2e -q
```

Browser smoke (before commit, or when UI work is done). First-time setup requires installing Chromium once:

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m playwright install chromium
python3 -m pytest tests/e2e -q
```

Smoke drives a local app with fixtures and runs completely offline (`tests/e2e/conftest.py` stubs Iconify CDN hosts and blocks unexpected external origins). `tests/e2e` covers Home, Team Stats, On/Off & WOWY, Game, Auth, and Report (first-paint, delete page, reorder, notes, PDF, sticky). When Report PDF or font code changes, also run the PDF text-extraction check: `python3 -m pytest tests/e2e -q -m pdf_text -o addopts='-q --tb=short'`.

## Environment variables

| Variable | Purpose |
|---|---|
| `SYNERGY_PLG_CREDENTIAL_ID` | PLG credential id for the token endpoint |
| `SYNERGY_PLG_CREDENTIAL_SECRET` | PLG credential secret for the token endpoint |
| `SYNERGY_EASL_CREDENTIAL_ID` | EASL credential id for the token endpoint |
| `SYNERGY_EASL_CREDENTIAL_SECRET` | EASL credential secret for the token endpoint |
| `PORT` | Listen port locally or on Fly (Fly default 8080) |
| `SESSION_SECRET` | Signs `splashboard_session`; required on Fly |
| `GOOGLE_CLIENT_ID` | Google OAuth client id |
| `GOOGLE_CLIENT_SECRET` | Google OAuth client secret |
| `AUTH_BOOTSTRAP_ADMINS` | Comma-separated extra permanent admins |
| `PUBLIC_BASE_URL` | `http://localhost:8050` locally, `https://splashboard.fly.dev` on Fly |
| `AUTH_DB_PATH` | Optional SQLite path; default off Fly is `.auth/auth.db` (must be `/data/auth.db` on Fly) |
| `SEASON_CACHE_DB_PATH` | Optional SQLite path for latest-season snapshots; default off Fly is `.cache/season_cache.db` (`/data/season_cache.db` on Fly) |

Hosts, organization ids, and both season tables live in `synergy_inbounder/settings.py`. They are committed in git. Do **not** put credentials in `fly.toml` `[env]`.

Locally, use a gitignored `.env` (`python-dotenv` loads it when `synergy_inbounder/settings.py` is imported). On Fly, use `fly secrets`.

## Deploy

```bash
fly secrets set \
  SYNERGY_PLG_CREDENTIAL_ID='...' SYNERGY_PLG_CREDENTIAL_SECRET='...' \
  SYNERGY_EASL_CREDENTIAL_ID='...' SYNERGY_EASL_CREDENTIAL_SECRET='...' \
  SESSION_SECRET='...' GOOGLE_CLIENT_ID='...' GOOGLE_CLIENT_SECRET='...' \
  -a splashboard
fly deploy
```

Set secrets before the first deploy. Subsequent `fly deploy` runs preserve existing secrets. On Fly, the `splashboard_auth` 1 GB volume must be mounted at `/data` (storing both `/data/auth.db` and `/data/season_cache.db`), `fly.toml` uses `strategy = "immediate"` (single machine) with `min_machines_running = 0`, `auto_stop_machines = "suspend"`, and `--workers 1`, and FastAPI compresses responses (`GZipMiddleware`, `minimum_size=1000`, `compresslevel=5`). See [Authentication](docs/spec.md#authentication).

Dash links each file in `assets/` with `?m=` set to a content hash (`asset_url.py`), not the file mtime. The Paketo buildpack freezes mtimes at 1980-01-01, so an mtime query never changes and a mobile browser would keep previous CSS and JS.

## Architecture

- `inbound/` & `synergy_inbounder/`: Synergy HTTP client, parallel wave runner, repository facades (`inbound/repository.py`), priority publisher (`synergy_inbounder/publisher.py`), unified wall-clock (`inbound/cache/wall_clock.py`), persistent latest-season SQLite store (`inbound/cache/season_store.py`), and 3-module cache (`inbound/cache/catalog_cache.py`, `inbound/cache/frame_store.py`, `inbound/cache/live_cache.py`) with `SingleflightGroup` (`inbound/cache/singleflight.py`).
- `domain/`: Pure basketball calculation and domain rules (`clocks.py`, `periods.py`, `rates.py`, `ids.py`, `lineups.py`, `schedule_filters.py`, `shot_zones.py`). `synergy_reporter/` orchestrates post-game reports, rotation timelines, and season aggregations over `domain/`.
- `ui/`: Design tokens (`ui/tokens.py`), shared DMC components (`ui/components.py`), shared 4-card DMC and AG Grid table builders (`ui/tables/stat_cards.py`, `ui/tables/ag_grid.py`), Plotly/SVG chart renderers (`ui/charts/rotation_fig.py`, `ui/charts/shot_svg.py`), and Game tab controllers (`ui/game_tabs/`).
- `pages/`: Dash `use_pages` route entrypoints (`pages/home.py`, `pages/game.py`, `pages/team_stats.py`, `pages/on_off.py`, `pages/admin.py`).
- `auth/`: Login policy, SQLite allowlist, Google OIDC, and the ASGI gate. It does not import `domain/`, `inbound/`, `synergy_inbounder/`, `synergy_reporter/`, or `pages/`.

Documentation map: [Product spec](docs/spec.md) · [Synergy contract](docs/synergy.md) · [Domain glossary](CONTEXT.md) · [Agent entry](AGENTS.md).
