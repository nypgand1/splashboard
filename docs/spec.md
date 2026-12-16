# Splashboard product spec

This document is the source of truth for product behavior. Tests and feature work verify against it. Related docs: [Domain Glossary](../CONTEXT.md) · [Synergy / DataCore Contract](synergy.md) · [Setup & Deploy](../README.md) · [Agent Entry](../AGENTS.md).

## Contents

- [Scope](#scope)
- [Design system and shared rules](#design-system-and-shared-rules): [Four states and shared copy](#four-states-and-shared-copy) · [Theme tokens and AppShell](#theme-tokens-and-appshell) · [Responsive breakpoints](#responsive-breakpoints) · [Tables, alignment, and column-best coloring](#tables-alignment-and-column-best-coloring) · [Shared basketball metrics and possession walk](#shared-basketball-metrics-and-possession-walk) · [Player and team name formatting](#player-and-team-name-formatting) · [Select menu placement](#select-menu-placement)
- [Authentication](#authentication)
- [Fixture status buckets](#fixture-status-buckets)
- [Pages](#pages)
  - [Home](#home)
  - [Team Stats](#team-stats): [Filters and chrome](#filters-and-chrome) · [Team Box Score & four stat cards](#team-box-score--four-stat-cards) · [Team Game Logs](#team-game-logs) · [Team Rotation](#team-rotation) · [Team Shot Chart](#team-shot-chart) · [Team Lineup Stats & Matchups](#team-lineup-stats--matchups) · [Team Stats loading skeletons](#team-stats-loading-skeletons)
  - [On/Off](#onoff): [Roster On/Off](#roster-onoff) · [WOWY](#wowy)
  - [Game](#game): [Box Score period slices](#box-score-period-slices) · [Rotation](#rotation) · [Shot Chart](#shot-chart) · [Lineup Stats](#lineup-stats) · [Matchups](#matchups) · [Play-By-Play](#play-by-play) · [Report](#report)
  - [Admin](#admin)
- [Alternatives considered](#alternatives-considered)
- [Risks and operational limits](#risks-and-operational-limits)

## Scope

- **Problem**: Raw Sportradar DataCore APIs do not provide rate-limited live game tracking, consistent possession-walked season and single-game efficiency/lineup/on-off splits, or printable Traditional Chinese (CJK) post-game scouting reports. Coaches and analysts scan the league schedule on Home, open a live or finished game or season-level Team Stats / On/Off split, and (for admins) assemble a desktop A4 Report exported as PDF.
- **Personas**: Internal English-UI basketball analytics dashboard for Taipei Fubon Braves (TFB) covering two leagues: P. LEAGUE+ (`PLG`, organization `b1vqz`, 48-minute regulation) and East Asia Super League (`EASL`, organization `b1e0z`, 40-minute regulation). Two authenticated roles use the app: `member` (coaches and analysts reading Schedule, Game, and Team Stats) and `admin` (also accessing `/on-off`, managing `/admin` allowlists, and using the desktop Game Report builder).
- **Pages**: Schedule (`/`), Team Stats (`/team-stats`), On/Off & WOWY (`/on-off`), single-game views (`/game/<league>/<game_id>`), and Access Management (`/admin`).
- **Goals**:
  - Home filter changes render from cache without calling Synergy, while live-play polling stays within DataCore's 2 req/min per-route rate limit.
  - Season and single-game views share the possession walk and formulas defined in [Shared basketball metrics and possession walk](#shared-basketball-metrics-and-possession-walk).
  - Full seasons with more than 24 `CONFIRMED` games aggregate without dropping games or refetching on local filter clicks.
  - Desktop multi-page A4 scouting reports export selectable vector CJK PDFs on the client.
  - All pages and APIs enforce fail-closed Google OIDC allowlist access.
- **Non-goals**: Public/unauthenticated access, fake local login bypasses (`AUTH_DISABLED`), invitation emails, multi-user collaborative report editing, builtin play-type tables, manual cell edits on builtin report tables, and cross-league fixture fallback.
- **System overview**: Single-worker (`--workers 1`) Dash app (`dash_mantine_components` [DMC], `dash_ag_grid` [DAG], `dash.dcc`) wrapped in FastAPI/ASGI under Uvicorn on one 1 GB Fly.io machine (`GZipMiddleware`, `SessionMiddleware`, `AuthGate` against SQLite `/data/auth.db`). The same `/data` volume also stores `/data/season_cache.db`. Core operational terms referenced in this spec:
  - **Sportradar DataCore / Synergy**: The single external basketball REST provider. Settled games use **official** endpoints; in-progress games use **`/live`** endpoints (plus `summary/live` for lightweight Home clocks). Missing PLG or EASL credentials fail closed only for that organization before sending a token request (see [Token](synergy.md#token)).
  - **Game drawer (`read_game_drawer`)**: In-memory publisher snapshot holding serialized JSON payloads for the six Game tab stores (`bs`, `pbp`, `lineup`, `matchup`, `rotation`, `info`).
  - **Background queues (`P0`–`P3`)**: Single priority scheduler (`P0`: watched live games; `P1`: watched official games; `P2`: Home finished-game drawer prefetch; `P3`: incremental warmup of historical non-latest seasons). Latest seasons do not enter `P1` or `P3`. Cadence and budgets live in [Background publisher queues](synergy.md#background-publisher-queues).
  - **`PostGameReport`**: Single-game domain facade assembled from a fixture's official or live bundle, backing single-game tables, on-demand 4/3/2-player lineups, and the Report canvas.
  - **Companion docs**: Package architecture, environment variables, and Fly deploy live in [Setup & Deploy](../README.md#architecture); API hosts, season tables, cache layers/TTLs, rate-limit budgets, and publisher queues live in [Synergy / DataCore Contract](synergy.md); controlled terminology lives in [Domain Glossary](../CONTEXT.md).

## Design system and shared rules

### Four states and shared copy

Every data view handles four states: Loading (`dmc.Skeleton` — no `dcc.Loading` wrappers), Empty (English copy + next step), Error (`dmc.Alert`, recoverable, no traceback), and Success. Shared error copy: `Failed to load this view. Please try again later.` (Home uses `Failed to load games. Please try again later.`; Admin uses its own load/save copy under [Admin](#admin)). Default Game empty state: `No data available.` / `Open another game from Home.`

### Theme tokens and AppShell

- **Theme tokens**:
  - `--bg`: `#f8fafc` (page background); `--card-bg`: `#ffffff` (10px radius, `1px solid #e2e8f0` border)
  - `--navbar-bg`: `rgba(255, 255, 255, 0.95)` with `backdrop-filter: blur(16px)`; `--navbar-border`: `#e2e8f0` (`0 1px 4px rgba(15, 23, 42, 0.04)` shadow)
  - `--brand`: `#0077b6` (Royal Blue); `--brand-2`: `#00b4d8` (Braves Cyan)
  - `--thead-bg`: `#f1f5f9` (Report table headers; Box Score & AG Grid headers use `#f8fafc` with `1px solid #e2e8f0` bottom border); `--thead-text`: `#0f172a`
  - `--row-alt`: `#fbfdff`; `--row-hover`: `#e0f2fe`
- **Tabs & icons**: Top radius 10px; active tab uses `linear-gradient(135deg, #0077b6, #00b4d8)` with white text. Icons use `DashIconify` (Tabler, loaded from the public Iconify CDN); Dash Bootstrap Components (`dbc`) and Bootstrap Icons are never used.
- **AppShell**: `dmc.AppShell` (`AppShellHeader` + `AppShellMain`) shares one outer card border with only the outer corners rounded. Header stays in document flow (not `sticky`/`fixed`). `.app-shell` keeps `overflow: visible` so Report sticky chrome pins to the viewport; clip card radius on the header (top) and `.app-main-content` (bottom). A failed same-origin head stylesheet retries once on load to recover from transient HTTP/2 or cold-wake asset drops without a manual reload. Content-hashed `/assets/*?m=...` responses serve `Cache-Control: public, max-age=31536000, immutable`.
- **Navbar**:
  - **Left (`.app-navbar-brand`)**: 2-line vertical stack (`gap: 2px`). Line 1 links to `/` with wordmark `Splashboard` (`17px` desktop / `15px` under 768px) and the TFB gradient badge. Line 2 (outside the link, non-printing) reads `Designed by Wei-Hao Lin` (`11px` / `10px`, weight 400, `#64748b`, `letter-spacing: 0.2px`, nowrap). Report paper credit stays `9px` `#94a3b8`.
  - **Center (`<nav id="app-page-nav" aria-label="Pages">`)**: Inline soft-pill links for `Schedule` (`/`), `Team Stats` (`/team-stats`), and (admins only) `On/Off` (`/on-off`) — no icons, no fallback dropdown, no vertical divider. Desktop: `14px`, padding `6px 14px`, 8px radius, 6px gap; under 768px: `13px`, `5px 9px`, 4px gap. Current item (`data-current="true"`): weight 700, `#0077b6` on `#e8f4f8`; inactive: weight 600, `#475569` (hover `#f1f5f9` / `#0f172a`). `aria-current="page"` is set only on exact `/`, `/team-stats`, or `/on-off`. Game routes keep `Schedule` on `data-current="true"` without `aria-current`.
  - **Right (`.app-account-menu`)**: 34×34 circular trigger (`.app-account-button`, `aria-label="Account"`, `#f8fafc` fill, `1px solid #e2e8f0`, `#334155` ink; hover `#e8f4f8` / `#99d4e5` / `#0077b6`) with 20×20 `tabler:user-circle`. Dropdown displays email, `1px solid #e2e8f0` divider, `Admin` (`tabler:settings`, admins only), and `Logout` (`POST /logout`, `tabler:logout`). Anonymous render shows pill link `Log in`.

### Responsive breakpoints

| Viewport width | AppShell / Navbar | Tabs & Inputs | Charts & Tables |
|---|---|---|---|
| `< 768px` (`max-width: 767px`) | Two-row navbar (`height: auto`, `min-height: 60px`, brand + account row 1, centered pills row 2); AppShell full width (`margin: 0`, 10px radius, `padding: 12px`) | 3-column full-border tab button grid (`.braves-clean-tabs-2` overrides to 2 columns for 2-tab pages); `Select` / `.oo-wowy-trigger` font-size `max(1rem, 1em)` (prevents iOS zoom) | Rotation hides right lane (`margin.l: 56`, `margin.r: 24`, jersey-only left ticks, `STOPS` tag); Shot Chart stacks away over home; team names wrap via 2-line split; On/Off player span `max-width: 100px`; WOWY combo cell `max-width: 155px` |
| `= 768px` | Single-row 60px navbar (`column-gap: 28px`); AppShell full width (`margin: 0`, `padding: 12px`) | Single horizontally scrolling tab row (scrollbar hidden); `Select` / `.oo-wowy-trigger` font-size `max(1rem, 1em)` | Rotation wide layout (`margin.l/r: 112`, both lanes); Shot Chart side-by-side; team names 2-line split; On/Off player span `max-width: 100px`; WOWY combo cell `max-width: 155px` |
| `769px–1024px` | Single-row 60px navbar; AppShell `margin: 12px`, `border-radius: 12px` | Folder tabs; Mantine `xs` inputs (Season `w=132`) | Lineup/Matchups pinned column capped at `160px`; WOWY combo cell `150px–220px` |
| `1025px–1279px` | Single-row 60px navbar; AppShell `margin: 24px`, `max-width: 1440px`, `border-radius: 14px` | Folder tabs; Report tab hidden (`< 1280px`) | Lineup/Matchups cancel 18px main padding (`1025px–1280px` inclusive); Box Score quarter and Pace/ADVANCED cards stack below `1200px`; WOWY 2-column card grid (5 cards) activates at `>= 1200px` |
| `>= 1280px` | Single-row 60px navbar; AppShell `margin: 24px`, `max-width: 1440px`, `border-radius: 14px`, shadow `0 8px 30px rgba(15, 23, 42, 0.15)` | Folder tabs; Report tab enabled for `admin` on finished games | Full multi-column card grids; Report A4 desktop canvas enabled; Lineup/Matchups 18px padding cancel still applies at exactly `1280px` and restores `0` margin at `>= 1281px` |

- **Why `= 768px` splits `< 768px` and `<= 768px`**: Tablet portrait (`768px` wide) has enough horizontal space for the single-row navbar, side-by-side Shot Chart, and wide Rotation lanes (`>= 768px`), while keeping touch-target 16px input font sizing and compact table-column widths (`<= 768px`).

### Tables, alignment, and column-best coloring

- **Alignment**: Header and data cells are **center-aligned** by default (`Time`, `Player`, `Lineup`, `Team`, and all numeric/time columns). Exceptions: `Opp` / opponent label cells on Team Stats, Lineup Stats, and Matchups are right-aligned (`#0f172a`, weight 400); Matchups top viewpoint lineup cell is left-aligned (weight 700).
- **Display headers**: Display `AS` for data key `AST`, `PT` for data key `PTS`, and `BS` for blocks (`BS` on display surfaces, `BLK` in internal lineup/matchup aggregates).
- **Team indicators**: Team summary tables use a `3.5px` left stripe (Home `#0077b6`, Away `#94a3b8`); Player/Lineup sections use an `8px` dot (Home `#00b4d8`, Away `#94a3b8`).
- **Overflow, pan, borders, & sticky headers**:
  - Data tables never clip or drop columns to fit. Wider tables pan horizontally (`cursor: grab`/`grabbing` only when `scrollWidth > clientWidth`, hidden scrollbars, drag suppresses subsequent click) with the first column sticky (`#` + `Player` dual-sticky on Box Score Player Stats and Roster On/Off).
  - Two-row headers draw `1px solid #cbd5e1` vertical edges between adjacent column groups on data cells only (never in header rows, never on left edge or trailing single columns `PM`, `BP`, `PT`). Report and PDF use `1px solid #e2e8f0` cell borders with `#cbd5e1` group edges.
  - Box Score `dmc.Table` headers and AG Grid headers stick to the viewport top on scroll; Report `.report-js-table` tables scroll with the paper and never stick. Dragging AG Grid headers does not reorder columns/groups.
- **Box Score `dmc.Table` typography**: `#f8fafc` header with `1px solid #e2e8f0` bottom edge; rowspan headers `12px` (`6px 10px` / tight `6px 8px`), group headers `12px` (`4px 8px`), subheaders `11px` `#475569` (`4px 6px`), single-row headers `13px` (`7px 10px`), body cells `13px` `#1e293b` (`7px 10px`).
- **Sorting**:
  - **AG Grid (Game Box Score Player Stats, Lineup Stats, Matchups, Play-By-Play, Team Lineup Stats/Matchups)**: Sort arrow icons stay hidden; active sort draws a `3px solid #e63946` top bar (desc) or bottom bar (asc) on `#f1f5f9` header fill plus `#f8fafc` sorted-column wash. Stat columns (`Min` as seconds, `#` numerically, `eFG%`, `USG%`, `PPP`, etc.) cycle `desc → asc → clear` (blank rates below `0`/`.000`, `DNP` always last); `Player` cycles `asc → desc → clear` by family name then initials; `S`, `PM`, and `Lineup` cycle `asc → desc → clear`.
  - **`dmc.Table` (Team Stats Box Score / Game Logs, On/Off)**: Leaf headers are clickable buttons (group headers are not). Team Stats marks the sorted leaf with an arrow (no wash); On/Off displays a non-sticky `.oo-sort-bar` with `Reset`.
- **Zero-value display**:
  - **Blank `''` for numeric `0`**: Box Score Player Stats, Lineup Stats, Matchups, Box Score Timeouts, `TEAM / COACHES` summary rows, and all Report/PDF `tbody` tables.
  - **Keep `0`**: Box Score `Score`, `Fouls`, `Team Box`, `Key Stats`, `TOTAL` `tfoot` rows, `+/-` (`0` gray `#64748b`, positive `#0077b6`, negative `#e63946`, no `+` prefix), player `#` (`0`), percentage strings (`0.0%`), leading-dot rates (`.000`), and two-decimal rates (`0.00` for `PPP` / `AS/TO`).
  - **Shot percentages**: `2FG%`, `3FG%`, `FT%` (and `2PT%`/`3PT%` on On/Off) are blank when attempts = 0, `.000` when makes = 0 and attempts > 0, else 3 decimals with no leading zero (`.833`, `1.000`).
  - **`eFG%` & `USG%`**: `eFG%` is blank when `FGA == 0` or DNP, `0.0%` when `FGA > 0` and makes = 0. `USG%` is blank when DNP, on half slices, or when minutes are missing; `0.0%` when a real clock (including `PT0S`) is present and usage is 0/null.
- **Column-best coloring**: Applies to Team Stats (Box Score & Game Logs), Game Box Score (`Score`, `Fouls`, `Pace & Four Factors`, `ADVANCED`, `Key Stats`, `Team Box`), and those tables on Report/PDF. Compares displayed cell numbers: blank cells (including counting zeros drawn blank on Report `tbody`) do not participate; `0.0` and `.000` do. Fewer than two participating numbers or all-equal values stay uncolored; ties color all winners. Lowest wins for `TO`, `PF`, `TO%`, and all `Fouls` columns; highest wins for all other numeric columns. `TEAM`, `DATE`, `OPP`, `GP`, `Min`, `3P-R`, and `Timeouts` are uncolored. Team rows and Opp rows compare separately (team winner `#0077b6` bold; Opp winner `#e63946` bold; summary rows do not participate).

### Shared basketball metrics and possession walk

Common variables and abbreviations used below: `poss` is ended offensive possessions from the shared possession walk; `team_seconds` is the team-level API `minutes` duration summed across five players (so `team_seconds / 5` equals game-clock seconds on the active slice, including OT); `stint_seconds` is on-court wall-clock seconds for a lineup/On-Off stint; `reg_min` is the season's configured regulation minutes (`48` PLG, `40` EASL, defaulting to `48` PLG / `40` EASL when a season's regulation minutes are unset); `PIP` = Points in the Paint, `SCP` = Second Chance Points, `FBP` = Fast Break Points, `POT` = Points off Turnovers, `BP` = Bench Points; a **Kill** (`3+ STOPS`) is three or more consecutive zero-point defensive possessions.

| Metric | Formula | Format & blanking |
|---|---|---|
| `Pace` (Game Box Score) | Mean of both teams' `reg_min * 60 * poss / (team_seconds / 5)` | 1 decimal (`96.0`); blank when `team_seconds <= 0` or missing `poss` |
| `Pace` (Team Stats) | Each team's own `reg_min * 60 * poss / (team_seconds / 5)` on the active slice | 1 decimal; fallback `poss = FGA + 0.4*FTA + TO − ORB` if PBP missing (disclosed by coverage caption) |
| `Pace` (On/Off & WOWY) | Symmetric `reg_min * 60 * ((own_poss + opp_poss) / 2) / stint_seconds` (wall-clock seconds, not divided by 5) | 1 decimal |
| `ORtg` / `DRtg` / `NetRtg` | `ORtg = 100 * own_pts / own_poss`; `DRtg = 100 * opp_pts / opp_poss`; `NetRtg = rounded(ORtg) − rounded(DRtg)` | 1 decimal (`NetRtg` signed `+`/`-`); blank when denom = 0 |
| `eFG%` | `100 * (2M + 1.5 * 3M) / FGA` (API `fieldGoalsEffectivePercentage` on full/single-period) | 1 decimal + `%`; blank when `FGA = 0` |
| `TO%` | `100 * TO / POSS` | 1 decimal + `%`; blank when `POSS = 0` |
| `ORB%` | `100 * own_OR / (own_OR + opp_DR)` (Defense: `100 * opp_OR / (opp_OR + own_DR)`) | 1 decimal + `%`; blank when denom = 0 |
| `FT-R` | `100 * FTA / FGA` | 1 decimal + `%`; blank when `FGA = 0` |
| `PPP` | `PTS / POSS` (offensive only) | 2 decimals (`0.00` when `PTS = 0, POSS > 0`); blank when `POSS = 0` |
| `AS/TO` | `AST / TO` | 2 decimals (`0.00` when `AST = 0, TO > 0`); blank when `TO = 0` |
| `AST%` | `100 * AST / (2M + 3M)` | 1 decimal + `%`; blank when `FGM = 0` |
| `3P-R` | `100 * 3A / FGA` | 1 decimal + `%`; blank when `FGA = 0` |
| `TS%` | `100 * PTS / (2 * (FGA + 0.44 * FTA))` | 1 decimal + `%`; blank when denom = 0 |
| `PM` | `"{plus}-{minus}"` (`pointsFor-pointsAgainst` while player is on court; team `points-pointsAgainst` on `TOTAL` row) | String, uncolored; Player Stats only (not on `Team Box`, Four Factors, or Lineup tables) |
| Key Stats `/100` (On/Off) | `100 * stat_pts / own_poss` (Offense) or `opp_poss` (Defense) for `PIP`, `SCP`, `FBP`, `POT` | 1 decimal; blank when denom = 0 |

- **Possession walk**: Pace, `PPP`, `TO%`, Rotation kills, and Lineup/On-Off `POSS` share one play-by-play walk governed by five rules:
  1. **Order & filtering**: Walk events in API `data` order (never sorted by `sequence`), dropping soft-deleted rows (`status == "deleted"`) on parse and ignoring `eventType == "possession"`.
  2. **Same-clock FT cluster reorder**: Within same-`(periodId, clock)` clusters bounded by hard barriers (`2pt`, `3pt`, `turnover`, `jumpBall`, `period`, non-`drawn` `foul`, technical/unsportsmanlike free throws), walk free throws in `(total_of, attempt_num)` order so a rebound following a missed final free throw (`1Of1`/`2Of2`/`3Of3`) evaluates after that miss while stamping results back onto original row indices.
  3. **Trip-end conditions**: A used trip (containing a shot, free throw, or turnover) ends on a made field goal not followed by an and-one free throw, a made final free throw, a turnover (paired steal adds no extra end), an opponent defensive rebound, a period end, or when the opponent starts the next ball event.
  4. **Non-ending events**: Offensive rebounds and technical/unsportsmanlike free throws do not end trips.
  5. **Lineup crediting & fallbacks**: Non-FT trips credit the closing five; FT trips credit `POSS`, `FTA`, and FT points to the five on the floor at the awarding foul (Matchups require 5-on-5 at that foul). If no awarding foul is found (orphan free throw), credit stays on the free-throw row; stints with other than 5 players on the floor are excluded from 5-man lineup, matchup, and On/Off aggregates.
- **Period chips**: Shared order `All | 1Q | 2Q | 1H | 3Q | 4Q | 2H`, then overtimes (`OT`, `2OT`, …; DataCore official `periodId` 11 → `OT`, legacy feed `periodId` 5 → `OT`). `1H` requires periods 1 & 2; `2H` requires periods 3 & 4. `All` uses full-game totals endpoints; single quarters use period rows; halves sum period counts and recompute rates.

### Player and team name formatting

- **Player short names**: Latin `nameFullLocal` shortens at paint to `Initials.Family` with no space after the last initial (`J.Lee`, `K.Y.Lee`); CJK names stay full (`林書豪`). Rules: drop suffixes `Jr`/`Sr`/`II`/`III`/`IV`; comma names take last word before comma as family and first word after as given (unless only a suffix follows, e.g. `Henry Galinato, Jr.` → `H.Galinato`); all-caps strings take last token as family (`CJ CANSINO` → `C.Cansino`); leading all-caps surname followed by mixed-case given uses leading run (`TANAKA Makoto` → `M.Tanaka`); hyphenated given names take one initial per syllable (`LEE Kai-Yan` → `K.Y.Lee`), hyphenated surnames stay intact (`Rahlir Hollis-Jefferson` → `R.Hollis-Jefferson`); particles (`de`, `del`, `van`, `von`, `da`, `di`, `st`, `la`, `le`, `bin`, `al`) attach to family (`Juan Gomez De Liano` → `J.De Liano`); dotted initialisms stay given (`D.J Stephens` → `D.Stephens`); title-case output. Full `nameFullLocal` appears on Box Score / On-Off / WOWY hover tooltips (Report/PDF omit internal `_` columns).
- **Lineup collision suffix**: Lineup tokens sort players by jersey ascending and join with `-` (`J.Lee-M.Tanaka`). When two+ players on a team's collision pool (roster including DNP + on-court players) share a short label, append `#<bib>` with no space (`J.Lee#6`, `J.Lee#4`) across all lineup sizes, Matchups, Report, PDF, and Play-By-Play on-court columns.
- **2-line narrow team wrapping (`<= 768px`)**: On Home, Game Banner, and Team Stats (`TEAM`/`OPP` cells), names stay single-line above `768px`. At `<= 768px`, Latin names `<= 12` chars, single-word Latin names, and CJK names `<= 112px` estimated width (`16px` CJK, `10px` digit, `4px` space, `9px` other) stay one line. Wider CJK names split (preferring last 3 chars on line 2 if both `<= 112px`, else balanced cut); wider multi-word Latin names put first two words on line 1 if `<= 12` chars on 3-word names (`Taipei Fubon` / `Braves`), else last two words on line 2 (`Formosa` / `Dreamers`).
- **Missing entity fallback**: Missing team/venue renders `TBD` on Home, Game Banner, Box Score, and Report (including Report page headers); missing player names fall back to raw ID.

### Select menu placement

- All non-searchable `dmc.Select` filter menus position via `assets/select_menu.js`: 12px viewport gap, open downward if all options fit below, else upward if all fit above, else taller side snapped to whole rows (minimum 4 rows, then scroll). Closed widths size to the longest current option (including padding and chevron) and do not shrink when a shorter value is picked.

## Authentication

Every page, Dash route, and WebSocket requires authentication except the public allowlist below. There is no `AUTH_DISABLED` or fake login route.

- **Google OIDC & allowlist**: Sign-in validates Google OIDC state/nonce/ID-token via Authlib and requires `email_verified === true`. Emails are trimmed and lowercased and checked against SQLite (`users` table). Unknown emails are rejected (`This Google account is not on the list. Ask an admin to add it.`), log a `denied` row, and store no session. Cancelled/failed OAuth shows an English error + `Back to sign in` (`#0077b6`) and logs nothing. Missing Google client credentials return HTTP `503` (`Sign-in is unavailable. Try again later.`); importing the app module still succeeds when OAuth credentials are unset. Redirect URIs are built strictly from `PUBLIC_BASE_URL` (`https://splashboard.fly.dev/auth/callback`, `http://localhost:8050/auth/callback`); no `hd` restriction so both club and personal Google accounts on the allowlist can sign in.
- **Roles, startup guards, & enforcement**: `member` (Schedule, Game, Team Stats) and `admin` (also `/on-off`, `/admin`, and Game Report). Roles live in SQLite and are re-read on every request (cookie role is only a hint; reading does not rewrite the cookie). Removal or demotion applies on the next request. Permanent admins (`linweihao.tw@gmail.com` + `AUTH_BOOTSTRAP_ADMINS`) are seeded on startup and cannot be demoted or removed. Server callbacks for `/admin`, `/on-off`, and Report re-verify `admin` role (and finished status for Report). On Fly.io, startup fails fast unless `/data` is mounted, `AUTH_DB_PATH` resolves to `/data/auth.db`, and `SESSION_SECRET` is configured—preventing production from ever running without auth storage. With auth storage configured, missing principals fail closed; only storage-less offline/unit invocations outside an HTTP request treat a missing principal as `admin`.
- **Session cookie (`splashboard_session`)**: `HttpOnly`, `SameSite=Lax`, `Secure` when `PUBLIC_BASE_URL` starts with `https://`, non-sliding 7-day `Max-Age` from `issued_at`. Stores `email`, `role`, `issued_at` (no Google access token). Anonymous sessions without `email` are left untouched so OAuth `state` survives until `/auth/callback`. On callback success, `next` is popped and the session is cleared before writing the authenticated principal.
- **`next` validation**: Same-site relative path only (leading `/`, no scheme/host/`//`/backslash/control chars/`..`/`.`/`:`, first segment not `login` or `auth`; preserves query, drops hash).
- **`GET /login` & `POST /logout`**: `/login` is plain `#f8fafc` HTML (no AppShell) with a single light `Continue with Google` button (`#ffffff`, `1px solid #747775`, 4px radius, 40px tall, 20×20 inline Google G SVG, `#1f1f1f` 14/20 text, hover `#f8fafd`, focus `2px #0077b6` outline) posting to `POST /login`. Requests on a host other than `PUBLIC_BASE_URL` redirect to `PUBLIC_BASE_URL` first. `POST /logout` clears only `splashboard_session` and redirects to `/login`; `GET /logout` returns `405`.
- **Public paths, security headers, CSRF, & WebSockets**: Whole-path public allowlist: `/login`, `/auth/callback`, `/logout`, `/assets/`, `/_dash-component-suites/`, `/_favicon.ico` (paths with `.` or `..` segments are never public; `/docs`, `/redoc`, `/openapi.json`, `/_dash-layout`, `/_dash-dependencies` are gated). Static/logout/callback public paths skip SQLite lookups. Every HTTP response sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: same-origin`; Fly HTTPS deployments (`FLY_APP_NAME` set and `PUBLIC_BASE_URL` starting with `https://`) also send `Strict-Transport-Security: max-age=31536000` (without `includeSubDomains` or `preload`; omitted locally even when `.env` sets an HTTPS `PUBLIC_BASE_URL`, and browser rollback requires serving `max-age=0` over HTTPS); gated responses also send `Cache-Control: no-store`. State-changing methods (non-`GET`/`HEAD`/`OPTIONS`) and WebSocket handshakes fail closed with `403` (`{"error":"forbidden"}`) / WS `4403` when cross-site `Sec-Fetch-Site`, mismatched `Origin`, or **both** `Sec-Fetch-Site` and `Origin` are absent (CSRF origin checks accept `PUBLIC_BASE_URL` and Fly proxy's trusted `{scheme}://{Host}`). Anonymous `GET` pages redirect `303` to `/login?next=`; anonymous `/_dash-*` or non-GET returns `401` `{"error":"auth"}` (which `assets/auth_redirect.js` redirects to `/login?next=`). Unauthenticated WS closes `4401`; store failure returns `503` / WS `4503`.
- **Audit & retention**: SQLite (`/data/auth.db`) stores `users`, `admin_changes` (all rows kept), and `login_events` (`at`, `email`, `result` `ok`/`denied`, capped at the latest 10,000 rows to protect the 1 GB Fly volume; no IP addresses or tokens stored).

## Fixture status buckets

Source enum: DataCore `FixturesModel.status` (14 values, stripped; unknown/empty = unplayed). Full caching, TTLs, live budgets, and background P0–P3 queues live in [Synergy / DataCore Contract](synergy.md#rate-limits-caching-and-scheduler).

| Bucket | Statuses | Uses `/live` | Game polling | Report tab | Home score / link |
|---|---|---|---|---|---|
| Unplayed | `SCHEDULED`, `IF_NEEDED`, `DRAFT`, `POSTPONED`, unknown, empty | No | Off | Hidden | `@` (static) |
| Live-play (Pre-tipoff) | `PENDING`, `ABOUT_TO_START`, `WARM_UP`, `ON_PITCH` | `summary/live` only near tip-off (no 5-route `/live`; promotes only on `periodId >= 2` or `0 < clock < quarter_seconds`) | 400ms→2s until first load, then 60s | Hidden (6 live tabs hidden; shows Minimal Roster view) | Link: `A : H` or `@` |
| Live-play (`IN_PROGRESS`) | `IN_PROGRESS` | Yes (5 `LIVE_ROUTES`) | 400ms→2s until first load completes, then 35s | Hidden | Link: `A : H` or `@` |
| Finished (`FINISHED`) | `FINISHED` | No | 400ms→2s until first load completes, then 35s (catches `FINISHED → CONFIRMED` stat corrections) | Shown (`admin`, `>= 1280px`) | Link: `A : H` or `@` |
| Finished (`CONFIRMED`) | `CONFIRMED` | No | Off after first load | Shown (`admin`, `>= 1280px`) | Link: `A : H` or `@` |
| Void | `CANCELLED`, `BYE` | No | Off | Hidden | `@` (static) |
| Void (`ABANDONED`) | `ABANDONED` | No | Off | Hidden | Link: `A : H` or `@` |

- **Adaptive polling & failure bounds**: Browser intervals (`home-interval`, `interval-component`) disable automatically while `document.hidden` is `true`, and `assets/visibility_pause.js` honors `data-home-poll-active` and `data-game-poll-active` so returning a tab to the foreground never re-enables an interval that was disabled for `CONFIRMED` or idle views. Team Stats and On/Off have no background interval. These intervals read the in-process drawer; they do not call DataCore. The 2 req/min cap applies to origin fetches ([Rate-limit budget](synergy.md#rate-limit-budget)). On Game pages, `read_game_drawer` steps the wait interval across `(400, 600, 800, 1200, 2000)` ms (`READER_WAIT_STEPS_MS`, resetting to `400ms` on game/league changes while keeping the active interval on tab switches) until the first attempt completes (`pending` clears after a failed attempt so bad/404 fixture IDs back off to 35s/60s instead of looping rapidly). Leaving live-play switches banner, tabs, and interval together after the official bundle succeeds. Partial live stats failure keeps Box Score on its last success with `Refresh delayed. Showing the last update.` while PBP tabs advance.

## Pages

### Home

**Route:** `/`

- **Layout**: `Last Update` (`#home-last-update`, dimmed `sm`, `mb=8`, `no-print`, UTC+8 timestamp from last successful fetch), quiet filter row, then one list `dmc.Paper` (`#home-schedule-list`, `withBorder`, `radius="md"`, `shadow="xs"`). First load shows only the table `dmc.Skeleton`. League and Season changes show the table skeleton immediately; Team, Game Type, and Show filter locally without skeletons, refetches, or moving `Last Update`. A 35-second reload (`home-interval`, paused when `document.hidden`) never shows skeletons and never alters Show/Game Type/Team. `home-interval` is automatically disabled (`data-home-poll-active="0"`, preserved by `assets/visibility_pause.js` on tab focus) when the loaded schedule has no `LIVE_PLAY_STATUSES` fixture and no non-`IF_NEEDED` unplayed fixture whose `startTimeUTC` falls within `[-30m, +60m]` of UTC now (remaining enabled on initial load errors so transient failures can recover).
- **Error & delayed states**: Failed first load or league/season switch displays `dmc.Alert` (`Error` / `Failed to load games. Please try again later.`) outside the Paper with `Last Update: —` and hides Game Type; subsequent Show/Team/Game Type clicks leave the alert intact. Later reload serving stale cache adds `Refresh delayed. Showing the last update.` under `Last Update`. Auth 401/403 always clears to the red Alert and `Last Update: —`.
- **Filters & wrapping**: Left to right: `League` (`PLG`, `EASL`; default `PLG`), `Season` (`2026-27` default per league, configured in `synergy_inbounder/settings.py`, `w=132`), `Team` (`All Teams` + named teams sorted by code point then id; hidden if `< 2` named teams), `Game Type` (distinct non-empty `fixtureType`, title-cased, hidden if `<= 1`), `Show` (`Upcoming` / `Results` [`results`] / `All`). Measured-width wrapping keeps all 5 on one row when wide, else drops Game Type + Show to row 2, else drops Team to its own row. `home-filter-store` (memory) keeps Show, Game Type, Team, League, and per-league Season across in-app navigation; full reload, League change, or Season change resets Show/Game Type/Team to `all` and recomputes entry selection.
- **Entry selection priority**:
  1. Earliest live-play game → `Upcoming` + its `Game Type`.
  2. Else earliest real unplayed game (excluding `IF_NEEDED`) → `Upcoming` + its `Game Type`.
  3. Else latest finished game → `Results` + its `Game Type`.
  4. Else `Upcoming` (using earliest `IF_NEEDED` type if present; empty season shows `No games available.` / `Check back when the season schedule is published.`; void-only shows `No games in this view.`).
- **Filter transitions**: Clicking `Show` or changing `Team` keeps `Game Type` if the active slice has any candidate row, otherwise jumps to that Show's default `Game Type` (`Upcoming`: earliest live → real unplayed → `IF_NEEDED`; `Results`: latest finished). Clicking `Game Type` never jumps. Filtered-empty copy: `No games in this view.` / `Switch Game Type or Show.` (or `Switch Game Type, Show, or Team.` when a named team is active).
- **Compact game rows**: Grouped under `YYYY-MM-DD Day` headers.
  - **Score line**: Away (`16px` fw 800, right, ellipsis), score well (`22px` fw 900 `#0077b6`, two `min-width: 3ch` tabular slots around `:` or `@`; never fabricate `- : -`), Home (`16px` fw 800, left, ellipsis). Finished, live-play, and `ABANDONED` show `Away : Home` (or `@` if scores missing); unplayed / `CANCELLED` / `BYE` show `@`.
  - **Meta cluster**: Centered nowrap `HH:MM | Venue` + status badge `size="xs"` (raw API `status` label; `UNKNOWN` if empty; bucket colors: Unplayed `#e0f2fe`/`#0284c7`, Live-play `#fee2e2`/`#dc2626`, Finished `#f1f5f9`/`#475569`, Void `#e2e8f0`/`#334155`). For `IN_PROGRESS`, the time slot shows the live clock from `summary/live` (`2Q 3:41`, `OT 1:05`, `2Q 0:00`, or bare `0:05` when period is absent; `clock.running` ignored; falls back to last known clock or tip-off `HH:MM`).
  - **Sorting & links**: `Upcoming` sorts oldest start first; `Results` and `All` sort newest start first; missing start times last. Whole row is an anchor to `/game/<league>/<fixtureId>` only when status is live-play, finished, or `ABANDONED` (`--row-hover: #e0f2fe`).
- **Prefetch**: Initial Home load and league/season changes queue P2 drawer prefetch for the latest 2 finished games (and P3 Team Stats season warmup for historical non-latest seasons only; latest seasons use the 30-minute SQLite-backed snapshot instead). Filter changes re-queue P2 only for the active slice (live games are never prefetched; see [Background publisher queues](synergy.md#background-publisher-queues)).

### Team Stats

**Route:** `/team-stats`

#### Filters and chrome

- **Tabs (`braves-clean-tabs`)**: `Box Score` (`tab-bs`), `Game Logs` (`tab-game-logs`), `Rotation` (`tab-rotation`), `Shot Chart` (`tab-shot-chart`), `Lineup Stats` (`tab-lineup`), `Matchups` (`tab-matchups`). No Play-By-Play or Report tab.
- **Shared chrome**: `Last Update` + admin-only `Refresh` button (`#ts-admin-refresh`, omitted from DOM for non-admins and hidden via `#ts-refresh-wrap` on historical non-latest seasons), `League` (`PLG`, `EASL`), `Season` (excludes seasons without configured regulation minutes in `synergy_inbounder/settings.py`), `Game Type` (defaults to `Regular`, else first; hidden if `<= 1`), `Team` (`All Teams` + named teams in current Game Type, hidden if `< 2`), `Opponent` (`vs All Teams` + `vs <team>`, omitting selected `Team` while keeping full-type closed width), `Stadium` (`All Stadiums` + venues on finished games, hidden if `< 2`), `Home/Away` (`All | Away | Home`). Measured-width wrapping keeps League+Season+Game Type, Team+Opponent, and Stadium+Home/Away in three packs with no blank gaps when controls hide.
- **Period row (`ts-period-bar`)**: Shown on Box Score and Game Logs (`ts-period` chips + `Show Opp` switch on right; locking `Show Opp` on named-team Box Score runs clientside without a server round-trip); hidden on Rotation, Lineup Stats, and Matchups; Shot Chart hides the page bar and mirrors `ts-period` inside `#ts-shot-card` (`ts-shot-period`).
- **Loading, latest-season cache, dirty-tab skip, & coverage**: Opening load renders the selected Game Type's cards on first paint; subsequent League/Season switches paint menus from the fixture list while holding skeletons until play-by-play loads. Latest seasons (`PLG 2026-27`, `EASL 2026-27`) sync incrementally into the persistent SQLite season cache (`/data/season_cache.db`, 30-minute wall-clock TTL). The next open after 30 minutes re-reads the schedule, team totals, and team periods. A stored `CONFIRMED` fixture is downloaded again when its team-totals or period `statistics` digest differs, when `pbp_state` is not `ok`, or when the fixture changed from `FINISHED` to `CONFIRMED`. `empty_confirmed` is the exception: a normal open downloads it only when the digest differs, and admin `Refresh` downloads it even when the digest matches. A handled play-by-play failure stays `failed` and is downloaded on the next stale open. An unchanged `ok` game is not downloaded again, including on admin `Refresh`. Admin `Refresh` does not wait for the 30-minute TTL and re-fetches the schedule, team totals, and team periods. On non-auth upstream failure, the page keeps the last cached snapshot with a yellow `#ts-sync-warning` alert for a 60s cooldown, while 401/403 fails closed. Team Stats has no background polling. Full seasons with more than 24 `CONFIRMED` games aggregate completely from compact per-fixture summaries, and local filter/period/sort/Show Opp clicks never call Synergy and never move `Last Update`. Clientside per-tab version tracking (`ts-tab-versions` + per-tab fetch stores) skips server callbacks when revisiting an already-rendered tab under unchanged scope/filters (`0` `/_dash-update-component` requests on warm tab revisits). Whenever matched games lack play-by-play, views disclose partial coverage using On/Off's `X of Y games · Z unavailable` caption (Box Score and Game Logs append `(Pace uses box estimate)`). Included games are `FINISHED` and `CONFIRMED` only. Empty copy: `No games in this view.` / `Switch Game Type, Team, Opponent, Stadium, or Home/Away.`

#### Team Box Score & four stat cards

- **Layout**: Four `dmc.Table` cards — `Pace & Four Factors` and `ADVANCED` side-by-side (`>= 1200px`), then `Paint / 2nd Chance / Fastbreak / Off TO / Bench` (`Key Stats`) full width, then `Team Box` full width — each adding `GP` immediately right of sticky `TEAM`.
- **Single-team vs All Teams rows**:
  - `All Teams` + `vs All Teams`: One row per team (A→Z by `nameFullLocal`, excluding `TBD`), with `Opp` row underneath (`#f1f5f9`, right-aligned `Opp`, blank `GP`/`Min`) toggled by `Show Opp` (default off).
  - `All Teams` + single Opponent: Keeps only games against that opponent (omitting that opponent's own row); `Opp` cells display that opponent's bare name.
  - Named `Team` + `vs All Teams`: Pinned summary row at top (bare `nameFullLocal` fw 700, `Opp` row underneath with `2px solid #cbd5e1` bottom divider; excluded from column-best), followed by one matchup row per played opponent (`{nameFullLocal} vs` centered; `Opp` cell shows opponent's bare name right-aligned). Named `Team` + named `Opponent` shows only that matchup row (no summary). Choosing a named team locks `Show Opp` on for Box Score (remembering the unlocked choice in `ts-show-opp-memory` when returning to `All Teams` or switching to Game Logs).
- **Formulas**: `GP` is an integer; per-game counting stats (excluding `GP` and `Min`) are season sums divided by `GP` to 1 decimal (`0.0` for zero); `Min` is mean seconds as `M:SS`; `2FG%`/`3FG%`/`FT%`, Pace & Four Factors, and ADVANCED sum inputs before computing ratios (each team keeps its own Pace).
- **Sorting**: Shared memory sort (`ts-sort`) across all 4 cards (`stat`: `desc → asc → clear`; `TEAM`: `asc → desc → clear`; blanks rank below `0`/`.000`; summary row stays pinned; Opp rows follow parent; cleared on scope/filter changes, kept on period/Show Opp).

#### Team Game Logs

- Requires one team (`All Teams` shows `Select a team.` / `Choose one team.`). Renders the same 4 `dmc.Table` cards, one row per matching finished game (newest `startTimeLocal` first), no `GP` or summary row. Leading columns: sticky `DATE` (`YYYY-MM-DD` link to `/game/<league>/<fixtureId>`), `TEAM` (bare name), `OPP` (`vs <name>` home / `@ <name>` away; 2-line split at `<= 768px`). Counting stats are single-game integers; rates use single-game Box Score formulas; `Show Opp` stays freely toggleable; memory sort (`ts-game-logs-sort`) syncs all 4 cards (`DATE`/stats `desc → asc → clear`, `TEAM`/`OPP` `asc → desc → clear`).

#### Team Rotation

- Requires one team (`Select a team.` / `Choose one team.`). Per-minute on-court heatmap (no runs, no `3+ STOPS`, no playhead, no period filter, no zoom/pan). Top band: selected team (`#0077b6`); bottom band: named opponent (`#94a3b8`, omitted on `vs All Teams`); middle band: mean cumulative margin (`selected − opponent`, `hv` step splitting at zero, breaks where game count `N` changes in OT). Cell intensity is `seconds_on_floor / 60 / minute_N` on `[0, 1]`. Rows include players appearing in reconstructed lineups sorted by minute-1 rate descending through OT. Caption shows `N games` (or `X of Y games · Z unavailable` when any matched game cannot be walked) plus OT sample counts. Height `max(520, total_rows * 22 + 200)`, `margin.l/r = 112` (applies Game Rotation narrow layout under 768px). Empty on-court seconds shows `No rotation chart for this view.`

#### Team Shot Chart

- Uses `#ts-shot-card` (`max-width: 808px`) with mirrored `ts-shot-period` chips above `#ts-shot-body`. Requires one team (`Select a team.` / `Choose one team.`). Draws two 13-zone courts (`max-width: 380px` each; selected team left / opponent right at `>= 768px`, stacked below 768px; opponent title `Opp` on `vs All Teams`, bare name on named opponent) using the shared Game Shot Chart folding and zone rules. Shows `X of Y games · Z unavailable` above the courts when any matched game lacks play-by-play; zero chartable shots still draws courts with `-`.

#### Team Lineup Stats & Matchups

- Both require one team (`Select a team.` / `Choose one team.`), full-game only (hide `ts-period-bar`), summing 5-man stints (dropping non-5-player stints, no minutes floor) into the same 27 columns as Game Lineup (no column-best coloring), with `X of Y games · Z unavailable` above the grid when any matched game cannot be walked.
- **Lineup Stats**: `ts-lineup-size` (`5`/`4`/`3`/`2 Players`; 4/3/2 aggregate from unique fives) + `ts-lineup-show-opp` switch outside `#ts-lineup-body`. Paginates 20 lineups (40 visual rows with Show Opp on), no page-size selector. Empty lineups: `No lineups for this view.`
- **Matchups**: 5v5 only, paginates 20 pairs (40 rows), top row selected team five, bottom row opponent five (`#f1f5f9`, right-aligned). Empty pairs: `No 5-player matchups for this game.` / `No 5-player matchups for this view.`
- Both grids apply the `160px` pinned Lineup cap at `<= 1024px` and `-18px` horizontal padding cancel at `1025px–1280px`.

#### Team Stats loading skeletons

All six panes use `dmc.Skeleton` (no `dcc.Loading`, no minimum hold):

| Trigger | `#ts-body` | `#ts-game-logs` | `#ts-rotation` | `#ts-shot-body` | `#ts-lineup-body` & `#ts-matchups-body` |
|---|---|---|---|---|---|
| **League / Season** | Skeleton immediately | Skeleton (then `Select a team.` once Team resets to All) | Skeleton (then `Select a team.`) | Skeleton (then `Select a team.`) | Skeleton (then `Select a team.`) |
| **Game Type** | Rebuilds from cache / downloads if needed | Skeleton when named team active | Skeleton | Skeleton | Skeleton |
| **Team → named team** | Skeleton | Skeleton | Skeleton | Skeleton | Skeleton |
| **Team → `All Teams`** | Skeleton | Immediate `Select a team.` | Immediate `Select a team.` | Immediate `Select a team.` | Immediate `Select a team.` |
| **Opponent / Stadium / Home/Away** | Skeleton | Skeleton when named team active | Skeleton when named team active | Unchanged until tab renders | Unchanged until tab renders |
| **`ts-period` chip** | Skeleton | Skeleton when named team active | Unchanged (full-game only) | Unchanged (own period bar) | Unchanged (full-game only) |

### On/Off

**Route:** `/on-off`

Standalone player On/Off and With-or-Without-You (WOWY) analysis for authenticated `admin` users only (`On/Off` is hidden from the navbar for `member` users, direct `/on-off` navigation renders `"You don't have access to this page."` matching `/admin`, and all `oo-*` server callbacks fail closed for non-admins). Reuses cached finished-game lineup summaries (`fives` and `pairs` from [Team Lineup Stats & Matchups](#team-lineup-stats--matchups)) with no 35-second polling.

- **Chrome & filter flow**: `Last Update` + admin `Refresh` button (`#oo-admin-refresh`, shown on latest seasons only; bypasses the 30-minute snapshot TTL and runs the same latest-season delta sync as Team Stats), `League`, `Season`, `Game Type`, `Team` (auto-selects `臺北富邦勇士` / `Taipei Fubon Braves`, else first named team; no `All Teams`; hidden if `< 2`), `Opponent`, `Stadium`, `Home/Away`. No period chips or page `Show Opp`. Filter changes paint card skeletons immediately in both tab bodies, update dependent dropdowns first from schedule metadata, suppress stale out-of-order responses, and reuse warm `data_version`-keyed cached aggregates (`_on_off_scopes`, LRU=48) without Synergy calls. Clientside per-tab version tracking (`oo-tab1-version`, `oo-tab2-version`, `oo-tab1-fetch`, `oo-tab2-fetch`) skips server callbacks when revisiting an already-rendered tab under unchanged scope/filters (`0` `/_dash-update-component` requests on warm revisits). On non-auth latest-season sync failure with a cached snapshot, displays a yellow `#oo-sync-warning` alert while serving cached data.
- **Coverage & states**: Coverage caption above the cards shows `N games`, or `X of Y games · Z unavailable` when `0 < walked_ok < matched`. Total walk failure or auth 401/403 renders `dmc.Alert` (`Failed to load this view. Please try again later.`). Zero matched games shows `No games in this view.` / `Switch Game Type, Team, Opponent, Stadium, or Home/Away.`
- **Two tabs** (`.braves-clean-tabs braves-clean-tabs-2`, 2-column grid under 768px):
  1. [Roster On/Off](#roster-onoff)
  2. [WOWY](#wowy)

#### Roster On/Off

- One row per player with `On Min > 0` across 9 full-width two-row-header `dmc.Table` cards (`border-collapse: separate; border-spacing: 0`) with dual-sticky `#` (`42px`, `#64748b` fw 600, bare jersey) and `PLAYER` (`min-width: 95px`, `#1e293b` fw 700, shortened Latin / full CJK, full-name hover tooltip, `max-width: 100px` ellipsis at `<= 768px`, `tbody`-only right divider).
- **9 Cards & sub-columns** (Card 1 `Min` and `POSS` use `On | Off`; all other metrics across Cards 1–9 use `On | Off | Diff`; `2PT%` / `3PT%` are the intentional On/Off headers for 2pt/3pt FG%; `ST% = 100 * STL / POSS` and `BS% = 100 * BLK / 2PA`, 1 decimal percent, blank on zero denominator, `0.0%` on zero numerator with positive denominator):

| # | Card title | Metrics (`On \| Off \| Diff` except `Min`, `POSS`) | Diff favorable polarity |
|---|---|---|---|
| 1 | `Overview` | `Min`, `POSS` (`own['POSS']`), `ORtg`, `DRtg`, `NetRtg`, `PACE` | Higher: `ORtg`, `NetRtg` · Lower: `DRtg` · Neutral: `Min`, `POSS`, `PACE` |
| 2 | `Four Factors — Offense` | `eFG%`, `TO%`, `ORB%`, `FT-R` | Higher: `eFG%`, `ORB%`, `FT-R` · Lower: `TO%` |
| 3 | `Four Factors — Defense` | `Opp eFG%`, `Opp TO%`, `Opp ORB%`, `Opp FT-R` | Higher: `Opp TO%` · Lower: `Opp eFG%`, `Opp ORB%`, `Opp FT-R` |
| 4 | `Advanced — Offense` | `AS/TO`, `AST%`, `3P-R`, `TS%` | Higher: `AS/TO`, `AST%`, `TS%` · Neutral: `3P-R` |
| 5 | `Advanced — Defense` | `Opp AS/TO`, `Opp AST%`, `Opp 3P-R`, `Opp TS%` | Lower: `Opp AS/TO`, `Opp AST%`, `Opp TS%` · Neutral: `Opp 3P-R` |
| 6 | `Key Stats — Offense` | `PIP/100`, `SCP/100`, `FBP/100`, `POT/100` | Higher: all 4 |
| 7 | `Key Stats — Defense` | `Opp PIP/100`, `Opp SCP/100`, `Opp FBP/100`, `Opp POT/100` | Lower: all 4 |
| 8 | `Basic — Offense` | `2PT%`, `3PT%`, `Opp ST%`, `Opp BS%` | Higher: `2PT%`, `3PT%` · Lower: `Opp ST%`, `Opp BS%` |
| 9 | `Basic — Defense` | `Opp 2PT%`, `Opp 3PT%`, `ST%`, `BS%` | Lower: `Opp 2PT%`, `Opp 3PT%` · Higher: `ST%`, `BS%` |

- **Diff & low-sample rules**: `Diff` subtracts rounded display values (`On − Off`; `-0.0`/`-.000` normalize unsigned). Favorable `#0077b6` bold; unfavorable `#e63946` bold; neutral `#64748b` for zero, neutral metrics, or `< 20` possessions on either On or Off side (the 20-possession floor prevents noisy small-sample swings from coloring bold; offensive metrics including `Opp ST%`/`Opp BS%` check `own['POSS']` on both On and Off; defensive metrics including `ST%`/`BS%` check `opp['POSS']` on both On and Off; `NetRtg` checks `min(own, opp)` on both On and Off). When `Off duration == 0`, `Off Min` is `0:00`, `Off POSS` is `0`, and `Off` rates/`Diff` stay blank.
- **Controls & sort**: `Played-In Games Only` switch restricts each player's `Off` denominator to games where that player appeared. Clicking any leaf sync-sorts all 9 cards (`desc → asc → clear`; `#` and `PLAYER` start `asc` canonically across cards; default `On Min` desc; blanks pinned last) and shows `.oo-sort-bar` + `Reset` with zero Synergy refetches.

#### WOWY

- **Click-only team-grouped Players picker (2–4 players)**: `dmc.Popover` (`width="max-content"`, `withinPortal=True`, `keepMounted=True`) + `dmc.CheckboxGroup` (no text search input). Trigger `#oo-wowy-trigger` holds removable `.oo-wowy-pill` chips (`×` and `#oo-wowy-clear` update selection without toggling the popover), sized up to 4 widest pills (clamped to `100%`). Dropdown menu width sizes independently via `assets/wowy_picker.js`:
  - **1 team (`vs All Teams`)**: Dropdown width = `max(team name width, longest player checkbox width)` + padding (clamped to viewport available width), with inline opponent hint shown below trigger.
  - **2 teams (single `Opponent`, appending ` (Opp)` on duplicate names)**: When both team columns fit side-by-side within viewport available width (`colOwn + colOpp + gap + pad <= availW`), renders two side-by-side columns using each team's max width; when viewport is narrower, stacks into 1 column using `min(max(colOwn, colOpp) + pad, availW)`.
  - Selecting 4 players disables unchecked checkboxes. Changing `Opponent` reconciles/prunes unavailable players; changing `League`/`Season`/`Game Type`/`Team` clears selection. Empty own roster disables the popover (`No players available`).
  - Selecting or deselecting players when `2 <= count <= 4` immediately paints the 5-card `wowy_skeleton()` in `#oo-tab2-body` on the client while the server computes the updated split asynchronously.
- **5-Card Grid (`cols={'base': 1, 'lg': 2}`, `>= 1200px`)**: Row 1 `[Overview | Four Factors]`, Row 2 `[Advanced | Key Stats /100]`, Row 3 full-width `[Basic]` (`grid-column: 1 / -1`). Expands all `2^k` combinations (`fives` for own-only; `pairs` + `5v5 overlaps` badge whenever `>= 1` opponent player is selected, always from selected team's perspective). `< 2` selected shows `Select 2 to 4 players.`

| Card | Header layout | Columns (after sticky `COMBINATION`) |
|---|---|---|
| `Overview` | Flat | `Min`, `POSS`, `ORtg`, `DRtg`, `NetRtg`, `PACE` |
| `Four Factors` | `OFFENSE` \| `DEFENSE` | `eFG%`, `TO%`, `ORB%`, `FT-R` (each side) |
| `Advanced` | `OFFENSE` \| `DEFENSE` | `AS/TO`, `AST%`, `3P-R`, `TS%` (each side) |
| `Key Stats /100` | `OFFENSE` \| `DEFENSE` | `PIP/100`, `SCP/100`, `FBP/100`, `POT/100` (each side) |
| `Basic` (full-width) | `OFFENSE` \| `DEFENSE` | `OFFENSE`: `2PT%`, `3PT%`, `Opp ST%`, `Opp BS%` · `DEFENSE`: `Opp 2PT%`, `Opp 3PT%`, `ST%`, `BS%` |

- **Sticky `COMBINATION` width**: Uses a single `768px` breakpoint: `min-width: 150px; max-width: 220px` above `768px`, and `max-width: 155px` at `<= 768px`. Width is identical on all 5 cards; `Overview` and full-width `Basic` do not widen it. Long `.oo-wowy-player-name` values truncate with ellipsis and a full-name `title`.
- **Combination chips**: Stack blue `ON` (`#e8f4f8`/`#0077b6`) and gray `OFF` (`#f1f5f9`/`#64748b`) badges with 8px dots (`#00b4d8` own, `#94a3b8` opp), muted `#<bib>` (`#64748b` fw 600), and bold short player name (`#1e293b` fw 700).
- **`NetRtg` polarity**: Colors `#0077b6` (`> 0`) or `#e63946` (`< 0`) when `min(own_poss, opp_poss) >= 20`; `#64748b` for `0.0` or `< 20`; blank on `0:00` rows (caption: `NetRtg: Blue > 0, Red < 0 (≥ 20 poss)`).
- **Sorting**: Default order is `(duration desc, on_count desc, bitmask desc)` where each selected player maps MSB-to-LSB to `bitmask` in selection order; `0:00` rows stay pinned at the bottom, and active rows with blank (`None`) sort values rank below numeric active rows. Clicking `COMBINATION` or any metric sync-sorts all 5 cards (`desc → asc → clear`) with `.oo-sort-bar` + `Reset`.

### Game

**Route:** `/game/<league>/<game_id>` (`league` in `plg`/`easl`; `game_id` matches `^[A-Za-z0-9_-]{1,64}$`; invalid inputs show `Failed to load this view. Please try again later.` without calling Synergy; `/game/<fixtureId>` is not redirected).

- **Game banner**: Score line (same 2-line narrow wrapping as Home) + `YYYY-MM-DD | HH:MM | Venue` + status badge `size="md"`. For `IN_PROGRESS`, time and score come from the loaded play-by-play's latest clock event (falling back to nearest earlier complete scoreboard and ignoring post-clock scoreless rows; `PENDING`/`ABOUT_TO_START`/`WARM_UP`/`ON_PITCH` stay tip-off `HH:MM` and `@`). The banner never calls `summary/live` so its score and clock stay synchronized with the loaded PBP tabs without spending extra live requests.
- **Pre-tipoff Minimal Roster view (`PENDING`, `ABOUT_TO_START`, `WARM_UP`, `ON_PITCH`)**: Before tip-off (while `summary/live` reports neither `periodId >= 2` nor a moved Q1 clock `0 < clock < quarter_seconds` [`720s` PLG / `600s` EASL], so unmoved opening clocks and `PT0S` stay pregame), `#game-tabs-shell` (all 7 tabs) stays hidden and `#wrap-pregame` displays a dimmed status note (`Tip-off pending — live stats will appear automatically once the game starts.`) plus two responsive `dmc.Paper` Game-Day Roster cards (Away then Home) grouping **Starters** and **Bench** from official `/roster` (or `Game-day roster not published yet.` when empty). Pre-tipoff polling runs every 60s without reserving the 5 `LIVE_ROUTES`; once `IN_PROGRESS` or verified live play (`periodId >= 2` or `0 < clock < quarter_seconds`) is observed, the page builds the live bundle and switches to the 6-tab live view (or latches back to `#wrap-pregame` if both Play-By-Play and Box Score return empty).
- **7 Tabs (left to right, `dmc.Tabs`, default `tab-bs`, all panes use `dmc.Skeleton` with no `dcc.Loading`)**:
  1. [Box Score](#box-score-period-slices) (`tab-bs`)
  2. [Rotation](#rotation) (`tab-rotation`)
  3. [Shot Chart](#shot-chart) (`tab-shot-chart`)
  4. [Lineup Stats](#lineup-stats) (`tab-lineup`)
  5. [Matchups](#matchups) (`tab-matchups`)
  6. [Play-By-Play](#play-by-play) (`tab-pbp`)
  7. [Report](#report) (`tab-report`) — **gated** to `FINISHED`/`CONFIRMED` (preventing exports of live mid-game stats that change on the next tick), `admin` role, and desktop (`>= 1280px`); hidden otherwise (switches to `tab-bs` if active when hidden).
- `read_game_drawer` tracks synced stores via compact `game-drawer-hashes` and emits only `match_info_store` plus the active tab's store(s) (`tab-bs -> bs`, `tab-rotation -> rotation`, `tab-shot-chart`/`tab-pbp -> pbp`, `tab-lineup -> lineup`, `tab-matchups -> matchup`, `tab-report -> bs, lineup` with `update_pane_report` falling back to RAM `peek_game` if `bs_store` or `lineup_store` is `None`); switching tabs emits that tab's store without changing the poll interval. Hidden/store-driven tab callbacks set `prevent_initial_call=True` and return `no_update` without rebuilding, while all two-team sections place **away above home** by fixture team labels (falling back to team-name order with home colors first only when labels are missing or equal). Invalid/null store JSON is treated as `{}` without raising. When a tab has no recorded data while `status` is live play (`is_live_play_status`), empty placeholders display `Waiting for game stats.` / `Live stats will appear automatically once plays are recorded.` instead of `Open another game from Home.`.

#### Box Score period slices

- **Layout**: Mounted shell (updated in place on period/live ticks, reset to skeleton on `game_id` change):
  1. Quarter row (`dmc.SimpleGrid` 3-up at `>= 1200px`, stacked below): `Score`, `Fouls`, `Timeouts` (`dmc.Table`; columns `Team`, `Q1`..`Q4`, `OT`/`2OT`…, `Total`). Stay full-game regardless of period chip.
  2. Period bar (`#bs-period-bar`, `bs-period-control`): hidden on empty/error, resets to `All` on `game_id` change (never reset by live ticks; if person-period stats are empty, shows only `All`). Filters `Pace & Four Factors`, `ADVANCED`, `Key Stats`, `Team Box`, and both `Player Stats` grids.
  3. Efficiency pair (`dmc.SimpleGrid` 2-up at `>= 1200px`, stacked below): `Pace & Four Factors` (`Team`, `Pace`, `FOUR FACTORS`: `eFG%`, `TO%`, `ORB%`, `FT-R`) and `ADVANCED` (`Team`, `PPP`, `AS/TO`, `AST%`, `3P-R`, `TS%`).
  4. `Key Stats` (`Paint / 2nd Chance / Fastbreak / Off TO / Bench`, full width, 20 leaves): `Team`, `Points in the Paint` (`M`, `A`, `PT`), `Second Chance Points` (`2M`, `2A`, `3M`, `3A`, `PT`), `Fast Break Points` (`2M`, `2A`, `3M`, `3A`, `PT`), `Points off Turnovers` (`2M`, `2A`, `3M`, `3A`, `PT`), `BP`. Point totals and PIP M/A come from team API; the 12 SCP/FBP/POT `2M/2A/3M/3A` leaves count flagged 2pt/3pt PBP shots (blank if PBP missing; `0` on Box Score when PBP present).
  5. `Team Box` (full width, 21 columns): `Team`, `Min`, `2M`, `2A`, `2FG%`, `3M`, `3A`, `3FG%`, `FTM`, `FTA`, `FT%`, `OR`, `DR`, `REB`, `AS` (`AST`), `TO`, `ST`, `BS`, `PF`, `FD`, `PT` (`PTS`).
  6. Away then Home `Player Stats` (`dag.AgGrid`, `domLayout="autoHeight"`, `#` and `Player` pinned left, 27 columns): `#`, `Player` (`95px`, full-name hover), `S` (`○` starter), `Min`, `+/-`, `2M`, `2A`, `2FG%`, `3M`, `3A`, `3FG%`, `FTM`, `FTA`, `FT%`, `OR`, `DR`, `REB`, `AS` (`AST`), `TO`, `ST`, `BS`, `PF`, `FD`, `PT` (`PTS`), `eFG%`, `USG%`, `PM`. Opening order: `+/-` desc, `PT` (`PTS`) desc, `#` asc, DNP last. Pinned bottom summary rows `TEAM / COACHES` (blanks zero counts, `2px solid #cbd5e1` top divider) and `TOTAL` (keeps `0` counts) span `#` and `Player`.
- **DNP & missing minutes**: `participated === false` (including scratched starters) renders `DNP` in `Min` spanning from `Min` through the last column (AG Grid and Report) across every slice and sorts bottom. Missing minutes (`None`, NaN, blank, or strings `null`/`nul`/`none` case-insensitive) leave `Min` and `USG%` blank (sorted with played rows, not DNP). Real clocks (`PT0S` → `0:00`) format via `M:SS`; players with a game clock but no slice clock show `0:00` on that slice.

#### Rotation

- **Chrome**: `Last Update`, control row (**Live** follow chip left during live-play only; **Show DNP** `dmc.Switch` right), wrapping Run chips (`1Q 08:24–05:10  10–2`, home blue / away gray, click moves playhead `T` to run start; kills are not chips), then 100%-width Plotly 3-panel figure (`dragmode: false`, `fixedrange`, hover enabled, no period filter).
- **X-axis & playhead `T`**: Always full game `[0, game_end]`. Open Q1 uses season quarter (`12:00` for 48-min seasons, `10:00` otherwise); open Q2–Q4 use Q1 length; OT uses `5:00`. Live play leaves the unplayed tail empty; live margin endpoint shows `Now` + real clock. Clicking the chart sets `T` (2px `#0077b6` vertical line); live defaults to follow-now; finished games open at `0` (resetting once when a live page transitions to `FINISHED`/`CONFIRMED`; `ABANDONED` opens at `game_end`). On-court rows at `T` display a `●` prefix on half-open `[start, end)` stints (right-closed at terminal game end); bench bars dim.
- **Panels & styling**: Away Gantt (`#94a3b8`), margin step-line (`away − home`, away lead up / home lead down, step-5 ticks both sides), Home Gantt (`#0077b6`), vertical `#94a3b8` period dividers. Wide (`>= 768px` and Report): `margin.l/r = 112`, full `#7 J.Lee` labels repeated on right, `3+ STOPS` tags. Narrow (`< 768px` on tab only): right lane hidden, `margin.l = 56`, `margin.r = 24`, left ticks `#7` jersey-only, `STOPS` tag. Typography: team titles 14px `#1e293b`, player ticks 12px `#334155`, `3+ STOPS` 12px `#ef4444`, stop counts 11px `#ef4444` in seam, run scores 11px bold (home `#0077b6`, away `#475569`), margin ticks 10px `#334155`. Lower seam reserves 55px.
- **Run, Kill, & spike rules**:
  - **Runs**: Team net `>= 8`, opponent points `0..4`, starts at team's first basket, ends at first peak net (or when opponent scores `>= 4` unanswered points or `> 120s` passes without a basket); cannot cross halftime (period 2 → 3). Tie-break ascending by `(-delta, opp_tot, duration, start)`.
  - **Kills (`3+ STOPS`)**: `>= 3` consecutive zero-point opponent possessions (from shared possession walk; splits at halftime, crosses into OT). Drawn as opaque `#ef4444` bars on each team's margin-facing row (always present even with 0 kills).
  - **Transient score spikes**: To filter out mid-game scorer-table typos that revert on a later event, a pre-pass suppresses non-made-shot scoreboard jumps that return to the prior trajectory without offsetting made shots before computing margin and stint `+/-` (permanent administrative score edits stay intact).

#### Shot Chart

- **Chrome**: `Last Update`, `#shot-chart-card` (`max-width: 808px`, centered) containing shared period chips (`id=shot-chart-period`, independent of `bs-period`) above two half-courts (`max-width: 380px` each; away left / home right at `>= 768px`, stacked below) each with team title (`14px` fw 700) and player `dmc.Select` (`All` + shooters sorted by jersey; menu uses `select_menu.js`). Period/player selections survive live ticks and reset on `game_id` change.
- **13 B.League Zones & folding**: Adopts the standard 13-zone B.League half-court layout (`assets/bg_shootchart_court.svg`) with `#shot-rim-line` (0.5 stroke) over heat fills; plots `2pt` and `3pt` shots with `x, y` only (no free throws, no dots, no legend).

| Area IDs | Kind | Region |
|---|---|---|
| `1` | 2pt | Restricted area / rim |
| `2`, `3`, `4`, `5`, `6`, `7` | 2pt | Paint and left/right baseline, wing, and top mid-range zones |
| `8`, `12` | 3pt | Right baseline corner (`8`) and left baseline corner (`12`) — vertical `rotate(90)` labels |
| `9`, `10`, `11` | 3pt | Right wing (`9`), top of arc (`10`), and left wing (`11`) |
| `13` | 3pt | Center-line zone (midcourt band + non-rescued opposite-half 3pt shots) |

- **Basket vote & opposite-half rule**: Each period votes the team's offensive basket by majority `x >= 50` (ties go right with a `synergy.data` log). Coordinates clamp to `[0, 100]` and fold onto the voted basket keeping shooter's left on image left (`right`: `y_norm = y`; `left`: `y_norm = 100 - y`). Because upstream DataCore feeds occasionally record a shot on the wrong half of the court, opposite-half `2pt` shots and opposite-half `3pt` shots within 35% of that opposite baseline with clock absent or `> 4s` (excluding end-of-quarter heaves) fold onto the opposite basket; remaining opposite-half `3pt` shots land in area `13` (center-line zone). Boundary points belong to the closer-to-rim zone; mismatched 2pt/3pt coordinates snap by Euclidean distance to the nearest allowed zone.
- **Color, opacity, & labels**: Exact zone eFG%: `>= 50%` `#dc2626`, `40%–<50%` `#94a3b8`, `< 40%` `#0077b6`, 0 attempts uncolored. Opacity = `min(0.45, max(0.20, share / 0.25))`. Ink `#0f172a`: line 1 FG% (`16px` digits + `12px` ` %`, half-up 1 decimal), line 2 `M / A` (`10px`), or `-` when 0 attempts. Zero chartable shots still draws both courts with `-`.

#### Lineup Stats

- **Chrome**: `Last Update`, row with `lineup_size_dropdown` (`5`/`4`/`3`/`2 Players`, default `5`) left and `lineup-show-opp` switch (`Show Opp`, default off, session-only) right, then away grid above home grid (`dag.AgGrid`). Size 5 precomputes on game load (unpaginated); sizes 4/3/2 compute on demand from cached `PostGameReport` lineup JSON (paginated 20 lineups / 40 rows with Show Opp on, no page-size selector).
- **27 Columns**: `Lineup` (pinned left, `wrapText`, `autoHeight`; designed widths 150/190/230/250 for sizes 2/3/4/5; capped `160px` at `<= 1024px`; `-18px` padding cancel at `1025px–1280px`), `Min`, `+/-`, `2M`, `2A`, `2FG%`, `3M`, `3A`, `3FG%`, `FTM`, `FTA`, `FT%`, `OR`, `DR`, `REB`, `AS` (`AST`), `TO`, `ST`, `BS`, `PF`, `FD`, `PT` (`PTS`), `Key Stats` (`PIP`, `SCP`, `FBP`, `POT` — flagged PBP points), `PPP` (`PTS / POSS`, offensive only). Designed stat widths sum to `772px` (`1022px` with 5-man Lineup); second header row is `10px`.
- **Show Opp & sort**: Show Opp toggles `#f1f5f9` `Opp` rows (right-aligned `Opp`, blank `Min`/`+/-`) via external filter without rebuilding grids. Opening order: `+/-` desc, `PPP` desc, `Min` desc, `Lineup` asc (blank `PPP` below `0.00`). Clicking a column sorts by lineup row with `Opp` attached.

#### Matchups

- **Chrome**: `Last Update`, `matchup-team` segmented control (away then home, default away, session-only), then one mounted `dag.AgGrid` (`#matchup-grid`, unpaginated, same 27 columns and `1022px` designed width / responsive rules as Lineup Stats). Updates `rowData` in place so sort and Lineup filter survive viewpoint switches and live ticks.
- **Rows & sort**: 5-on-5 overlaps with duration `> 0` only (full game). Top row is selected team five (`#ffffff`, left-aligned fw 700, `Min` and `+/-`); bottom row is opponent five (`#f1f5f9`, right-aligned fw 400 `#0f172a`, blank `Min`/`+/-`). Opening order: viewpoint `+/-` desc, `PPP` desc, duration desc, name asc. Empty copy: `No 5-player matchups for this game.` / `Open another game from Home.` (or `Waiting for game stats.` / `Live stats will appear automatically once plays are recorded.` while live play is active).

#### Play-By-Play

- **Chrome**: `Last Update` above filterable/sortable `dag.AgGrid`, newest event first, 25 rows/page.
- **Columns**: `timestamp`, `sequence`, `periodId`, `clock`, `Team`, `Player` (short label; family-then-initial sort), `eventType`, `subType`, `success`, `scores`, plus one on-court 5-player column per team (using collision-safe `#` suffix). Not embedded in Report.

#### Report

Gated to finished games (`FINISHED`/`CONFIRMED`), `admin` role, and desktop (`>= 1280px`). Multi-page A4 portrait (`210mm × 297mm`) canvas sourced from `PostGameReport`.

- **Chrome & sticky rails**: Print-white papers (`0 8px 24px rgba(15, 23, 42, 0.12)` shadow) on `#f8fafc` workspace; solid `#f1f5f9` sticky toolbar (`top: 8px`, `2px #00b4d8` bottom edge, 210mm width aligned with papers) and sticky page-list rail (`2px #00b4d8` left edge, top aligned with first paper). Secondary controls are white `#ffffff` (`8px` radius, hover `#e0f2fe`/`#00b4d8`/`#0077b6`); `PDF` is the sole filled `#0077b6` primary. Toolbar icons (`DashIconify`): `Add note`, `Add image`, `Add table` (menu of 9 builtins: `"Score"`, `"Pace & Four Factors"`, `"Advanced Stats"`, `"Team Stats"` [Team Box], `"Key Stats"`, `"Away Player Stats"`, `"Home Player Stats"`, `"Away Lineup Stats"`, `"Home Lineup Stats"` + divider + `Import from Play-type CSV File` + `Import from CSV File`), `Add rotation`, `Add shot chart`, `Reset layout` (`dmc.Modal` confirmation).
- **Page header, deletion, & drag-reorder**: Every page has a non-draggable header (`Away score @ Home score Home`, then `date | time | venue` + right-aligned 9px `#94a3b8` `Designed by Wei-Hao Lin`; top padding `4mm`, bottom `calc(6mm - 2px)`, 58 rows at `cellHeight = 18px`, no page-number footer). Delete via paper top-right `×` (`dmc.Modal` `Delete this page?`, `min_pages = 1`). Dragging page buttons `1..N` reorders papers in place without detaching untouched papers, and deleting any page afterward removes the exact page the user clicked. Overflowing papers (`> 297mm` with 4px tolerance) light a `2px #e63946` ring (`no-print`) on paper and page button without shrinking type.
- **GridStack blocks, handles, & hug**: 12 columns, `cellHeight: 18px`, `margin: 6`, SE resize only (`noResize` on tables, rotation, shot chart; aspect-locked on images; free on notes). Unified 20×20 circular corner-centered overlay controls (`⋮⋮` top-left, `×` top-right, visible on hover). Table blocks hug exact content height (no buffer row), pushing lower blocks down on growth and pulling directly-below overlapping-x blocks up on shrink.
- **Block types**: `builtin_table` (9 builtins: Score, Pace & Four Factors, Advanced Stats, Team Box [UI menu label `"Team Stats"`], Key Stats, Away/Home Player Stats, Away/Home Lineup Stats), `text` (Notes), `image` (JPEG/PNG/WebP `<= 1_000_000` decoded bytes, base64 data URL validated on insert/hydrate/save), `rotation` (static full-game Plotly `0.75` scale, `margin.l/r = 112`, `w=12`, no title row; empty `No rotation chart for this game.` / error `Could not load rotation.`), `shot_chart` (static full-game both courts `0.75` scale, `w=12`, no title row; empty `No shot chart for this game.` / error `Could not load shot chart.`), and `csv_table` (`plain` `w=12` or `ppp` `w=6`, UTF-8 RFC 4180, `<= 64KB`, `<= 24` cols, `<= 40` rows, editable single-line title; Play-type `_off`/`_def` titles as `Offense/Defense | Play-type Stats`, wraps `Play Type` header column when constrained, colors exact `PPP` column `>= 1` `#0077b6` / `< 0.8` `#e63946` bold; invalid files open an English validation modal).
- **Default layout (`LAYOUT_VERSION = 5`)**:
  1. **Page 1**: Left stack `Score` (`h=6`), `Pace & Four Factors` (`h=6`), `Advanced Stats` (`h=6`) at `w=6`; empty right note (`x=6, y=0, w=6, h=18`); full-width `rotation` (`y=18, w=12, h=22`).
  2. **Page 2**: `Team Box` (UI menu label `"Team Stats"`), `Key Stats`, full-width `shot_chart` (`w=12, h=20`), two independent `w=6, h=4` notes below.
  3. **Page 3**: Away then Home `Player Stats` (`w=12`, no default note).
  4. **Page 4**: Away then Home `Lineup Stats` (`w=12`, no default note).
- **Layout migration**: Because v5 halved `cellHeight` from `36px` to `18px`, v4 drafts double `y`/`h` to v5; v3 drafts swap home/away Player/Lineup `y` pairs then double to v5; v1/v2 drafts reset to default.
- **Notes & sanitization**: `contenteditable` (`document.execCommand`) with shared formatting toolbar shown on focus (Bold, Italic [tooltip notes screen only; PDF uses regular font], Underline, Strikethrough, nested Bullet/Ordered lists via `Tab`/`Shift+Tab`, 8-color Text Color & Highlight pickers). Auto-grows past baseline height and shrinks back to baseline (`minH = 2`), rejecting edits that overflow remaining paper. Paste, hydration, and save enforce strict `DOMParser` HTML allowlisting (`p`, `div`, `br`, `b`, `strong`, `i`, `em`, `u`, `s`, `strike`, `del`, `ul`, `ol`, `li`, `span`, `font` + safe inline styles; strips scripts/handlers/`url()`/invisible Unicode chars).
- **Persistence & paint ownership**: Stored per game in `localStorage` (`splashboard.report.layout.{game_id}`; `QuotaExceededError` opens modal `Browser storage is full. Remove images or reset older game reports to save changes.`). Python/DMC owns chrome and empty paper shells (`report-page-cmd` `add`/`delete`/`reset`); Report browser JS (`report.css`, `report_blocks.js`, `report_canvas.js`, `report_pdf.js`) owns paper interiors (hydrating current page only by `page_id`, never remounting on tab returns while ready).
- **Tables in Report**: Native HTML `.report-js-table` (never AG Grid or `dmc.Table`, non-sticky, read-only, 9px body / `7.5px` second header row, `2px` horizontal padding on Lineup tables, `2px 3px` elsewhere). Paired Player Stats and Lineup Stats share stat-column widths across away/home (reserving jsPDF header widths) while Lineup names wrap at `-` between players. Blanks numeric `0` across `tbody` while keeping `0` on `TOTAL` `tfoot` rows, `+/-`, `#`, `%`, `.000`, `0.00`. Captioned blocks title as `[8px dot] {team} | Player Stats` / `| Lineup Stats`.
- **PDF export**: Client-side jsPDF (`compress: true`, filename `{YYYYMMDD}.pdf` or `splashboard-report.pdf`) emits selectable vector CJK text using bundled same-origin `/assets/NotoSansTC-Regular.ttf` (content-hashed `?m=`, cached immutably by browser after first Report render; bold double-drawn at `0.15mm` offset; italics render regular on PDF; starter `S` drawn as stroked circle). Hydrates and refits each paper, embeds Rotation (`Plotly.toImage` scale 2) and Shot Chart as PNGs (if a Shot Chart exceeds the 8-second capture timeout, export finishes and alerts the user that the chart was skipped). Warns via `dmc.Modal` (`This export will crop content that sits outside A4.`) when overflowing; disables `PDF` button (`aria-busy`) while running; falls back to `window.print()` if jsPDF/font fails.

### Admin

**Route:** `/admin`

- **Access**: `admin` role only. `member` sees only `You don't have access to this page.` Every mutation callback re-verifies SQLite role.
- **Blocks**:
  1. **Allowlist & add form**: Lists users (`email`, `role`, actions). Add form selects `member` or `admin` (default `member`). Removing asks for confirmation. Permanent admins cannot be demoted or removed (`This admin cannot be removed.`).
  2. **Admin change log**: Newest 100 rows (`at` in UTC+8, `actor`, `action`, `target`).
  3. **Login log**: Newest 100 rows (`at` in UTC+8, `email`, `result` `ok`/`denied`).
- **Error copy**: Load failure `Could not load this page. Try again later.`; save failure `Could not save this change. Try again later.`

## Alternatives considered

| Axis | Chosen | Rejected | Concrete trade-off |
|---|---|---|---|
| **Live ingestion** | REST `/live` polling under 2 req/min budget + `document.hidden` pause | DataCore MQTT-over-WebSocket Streaming + browser SSE/WS push | Streaming requires unverified `read:stream_*` scopes and a persistent MQTT reconnect, catch-up, and reconciliation lifecycle. Origin fetches stay request/response under the 2 req/min budget and meet the 35s refresh target; the process keeps `P0`–`P3` and `singleflight` in memory. |
| **Deployment topology** | Single Uvicorn worker (`--workers 1`) on one 1 GB Fly machine (`auto_stop_machines = "suspend"`, `/data/auth.db` and `/data/season_cache.db`) | Multi-worker + Redis or always-on 2+ machines | Keeps hosting on one Fly shared-cpu-1x / 1 GB machine and lets live budgets and in-process request coalescing (`singleflight`) stay in memory without distributed locking. Suspend restores process RAM. `strategy = "immediate"` replaces the process and clears RAM plus the container-disk HTTP cache. |
| **Authentication** | In-app Google OIDC + SQLite allowlist (`/data/auth.db`) with per-request role lookup | Edge Zero Trust proxy (e.g., Cloudflare Access) or Google Workspace `hd` domain restriction | Supports mixed club and personal Google accounts on one allowlist with instant admin role/removal enforcement and in-app audit logs, accepting in-app OIDC and SQLite maintenance. |
| **Report layout engine** | GridStack + Python/DMC chrome + JS native HTML tables | Sortable, Tabulator, AG Grid / `dmc.Table` inside GridStack, or Python-rendered table cells | GridStack gives 12-col drag/SE-resize; native HTML tables give A4 density, paired width sync, and direct jsPDF DOM walking without React/AG Grid remount overhead. |
| **Report persistence** | Browser `localStorage` JSON + base64 images | Server-side `/data` SQLite drafts or browser IndexedDB | Keeps one JSON document in the browser (single-browser scope, ~5 MB origin cap). Report drafts are not written onto `/data`, which holds auth and the latest-season snapshot. Rejects splitting one document across `localStorage` and async IndexedDB blob stores. |
| **Report PDF export** | Client-side jsPDF DOM walker + bundled `NotoSansTC-Regular.ttf` | `html2canvas` rasterization or headless Chromium server PDF | Produces selectable vector CJK text rendered client-side with zero server Chromium RAM cost, trading off italic PDF glyphs, a 6.8 MB cached font download on first Report open, and ~7–10 MB exported PDFs. |
| **Report Notes editor** | Native `contenteditable` (`execCommand`) + `DOMParser` allowlist sanitizer | Tiptap CDN / `dmc.RichTextEditor` | Avoids external editor bundle dependencies and keeps direct control over auto-height hug and PDF rich-text walking; accepts `execCommand` maintenance risk. |
| **Game tab loading** | `dmc.Skeleton` on all 7 panes | `dcc.Loading` + `SPLASHBOARD_E2E` env fork | Eliminates production-vs-E2E DOM divergence and matches Home, Team Stats, and On/Off loading behavior. |

## Risks and operational limits

| Risk / Limit | Impact | Mitigation / Revisit Trigger |
|---|---|---|
| **1 GB Fly RAM ceiling** | Full-season raw play-by-play DataFrames could OOM-kill the sole worker | Bounded in-process raw PBP, season-bundle, and compact summary LRUs keep RAM bounded while preserving full >24-game season aggregation (see [Cache layers](synergy.md#cache-layers-data-abstractions-and-ttls)). Revisit: upgrade to 2 GB RAM if Fly machine peak RSS exceeds 800 MB. |
| **Single worker, `GZipMiddleware` font load, & `immediate` deploy** | Cold Team Stats walks and uncached on-the-fly gzip of 6.8 MB `NotoSansTC-Regular.ttf` share one shared vCPU; deploys briefly disconnect active clients | Offload SQLite/Home I/O via `asyncio.to_thread`; serve `?m=` content-hashed `/assets/*` with `Cache-Control: immutable` so each browser downloads `.ttf` once; deploy outside live games. Revisit: set `min_machines_running = 1` on game days if Fly cold-wake first paint exceeds 8s, or exempt `.ttf` from gzip if font-fetch CPU spikes appear in Fly metrics. |
| **Synergy 2 req/min & monthly quota** | Multi-game live latency scales `~35s × N`; a focused tab can spend monthly quota | Round-robin live scheduler, `summary/live` 429 isolation, `document.hidden` polling pause, and 2s drawer-read backoff after the first Game attempt. Team Stats and On/Off do not poll. Revisit: evaluate DataCore Streaming API if `< 10s` live latency is required and stream scopes are provisioned, or if monthly Synergy origin usage exceeds 80% of quota. |
| **Suspend and process replacement** | `auto_stop_machines = "suspend"` restores process RAM, and wall-clock TTLs keep running during the pause. `strategy = "immediate"` clears RAM caches (`frame_store`, game drawer) and the container-disk HTTP cache (`requests_cache`). `/data/season_cache.db` remains | Latest seasons hydrate from `/data/season_cache.db`. A TTL that expired during suspend runs the synchronous delta sync on the next Team Stats or On/Off view. After a process replacement, historical seasons and game drawers rebuild through `P2`/`P3` and on-demand loads. `P2`/`P3` do not fill latest seasons. |
| **External Iconify CDN dependency** | `DashIconify` fetches Tabler SVGs from Iconify's public CDN at runtime; an outage hides nav/toolbar icons | Controls retain visible text labels or `aria-label`s and remain clickable without SVGs. Revisit: self-host the small set of used Tabler SVG paths if Iconify outages disrupt coaching sessions. |
| **Report `localStorage` 5 MB quota & PDF size** | About 3 images at the 1 MB decoded cap can exhaust browser origin storage; full embedded CJK font yields ~7–10 MB PDFs | `QuotaExceededError` modal guides cleanup; 1 MB decoded image cap; `compress: true` on jsPDF. Revisit: move Report drafts/images to IndexedDB or server SQLite if admins need cross-device sharing or more than 3 images per report. |
| **`contenteditable` & `execCommand` surface** | Deprecated browser API; custom sanitizer carries mutation-XSS (sanitizer bypass via HTML re-parsing) risk | Strict `DOMParser` tag/attribute/style allowlist on paste, hydrate, and save; static `X-Frame-Options: DENY` / `nosniff` headers; Report is admin-only. Revisit: add DOMPurify and strict CSP if untrusted external users ever gain Report access. |
