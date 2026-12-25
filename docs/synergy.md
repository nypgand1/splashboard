# Synergy / DataCore contract

Product behavior is in [docs/spec.md](spec.md). Related docs: [Domain Glossary](../CONTEXT.md) · [Setup & Deploy](../README.md) · [Agent Entry](../AGENTS.md). This file covers the external API, authentication tokens, HTTP/process caching, rate limits, and background scheduling.

## Hosts

- Token: `https://token.connect.sportradar.com/v1/oauth2/rest/token`
- REST: `https://api.dc.connect.sportradar.com/v1/basketball/...`
- Do not use `api.dc.prod.cloud.atriumsports.com` (HTTP 500 `AuthorizerConfigurationException`).
- Explicit `(connect, read)` HTTP timeouts apply to every outbound call: `(5, 15)` seconds for token and `/live` routes, and `(5, 30)` seconds for official routes.

## Organizations and seasons

Organization ids and both season tables live in `synergy_inbounder/settings.py`.

- PLG is `b1vqz`. `SYNERGY_SEASON_ID` is the `2026-27` season. Game status lookup searches the PLG default season first, then the rest of that table.
- EASL is `b1e0z`. `EASL_SEASON_ID` is the `2026-27` season. Champions Week 2023 is excluded from the regular-season table. Season ids and regulation minutes are maintained in `synergy_inbounder/settings.py` (rather than fetching a seasons catalog on Home) as an intentional low-complexity choice for a two-league dashboard. Game status lookup searches the EASL default season first, then the rest of that table.
- There is no cross-organization fallback. When a game is not found in a cached season table, `cached_regulation_minutes` falls back to `40` for EASL and `48` for PLG.

## Token

- POST JSON: `credentialId`, `credentialSecret`, `sport=basketball`, `organization.id` as a one-id list of the organization being requested, scopes `read:organization` and `read:organization_live`.
- Each organization keeps its own bearer token and its own process-local refresh lock. A refresh or stall for one organization does not replace or block the other.
- Success envelope has `data.token`. If `data.expiresIn` (seconds) is present, refresh 60 seconds before expiry. A 401 or 403 response from the token endpoint raises `SynergyAuthError` (failing closed rather than serving stale caches); other non-200, non-JSON, or missing-token responses raise `SynergyApiError`.
- Both 401 and 403 on data endpoints trigger one refresh-and-retry.
- Concurrent first hits and concurrent 401/403 refresh once per organization.
- PLG credentials are `SYNERGY_PLG_CREDENTIAL_ID` and `SYNERGY_PLG_CREDENTIAL_SECRET`. EASL credentials are `SYNERGY_EASL_CREDENTIAL_ID` and `SYNERGY_EASL_CREDENTIAL_SECRET`. There is no fallback to `SYNERGY_CREDENTIAL_ID` or `SYNERGY_CREDENTIAL_SECRET`. A missing pair raises `MissingSynergyCredentials` before sending a token POST (failing only that organization; empty strings are never posted). They are not in git and not baked into the image.

## Official vs live

Finished-game detection is in [Fixture status buckets](spec.md#fixture-status-buckets). Every fixture-scoped and season-scoped URL validates `fixtureId` / `seasonId` against `^[A-Za-z0-9_-]{1,64}$` (URL-encoded, raising `SynergyApiError` on invalid input before sending an outbound request). `Parser.parse_game_bundle` uses one `live` flag:

| Resource | Finished | Live |
|---|---|---|
| play-by-play | `.../playbyplay` | `.../playbyplay/live` |
| team stats | `.../statistics/for/entity/in/fixtures/{id}` | same + `/live` |
| team period stats | `.../periods` | same + `/live` |
| player stats | `.../statistics/for/person/in/fixtures/{id}` | same + `/live` |
| player period stats | `.../periods` (`limit=1000`; no `isPlayer`) | same + `/live` |
| fixture roster | always official `.../roster` | same |
| org persons / entities / venues | always official | same |
| season fixtures | always official | same |
| fixture live summary | — | `.../fixtures/{fixtureId}/summary/live` |

Documented `/live` routes enforce a **2 requests per minute** rate limit per route. PLG and EASL have separate budgets. One live bundle is one generation of the five `LIVE_ROUTES`: `playbyplay/live`, team stats `/live`, team period stats `/live`, player stats `/live`, and player period stats `/live`. `summary/live` is not in that bundle: `live_route()` classifies it as `summary`, so it has its own 2-per-minute counter and isolated 429 cooldown (`_summary_cooldown_until`), `acquire()` does not reserve it, `in_hold(org, route)` does not exempt it while a Game live bundle is in flight, and `drop_cached_live_urls` leaves `summary/live` intact. A 429 on `summary/live` pauses only `summary` and does not pause the five live Game routes.

### Pagination & soft-deleted events

- `playbyplay` and `playbyplay/live` accept `limit <= 2000` (`MAX_PBP_DATACORE_LIMIT`). Other list endpoints use `limit <= 1000` (`MAX_DATACORE_LIMIT`). `_paged_rows` requests `300`. DataCore returns `links.next` when more rows exist.
- Season fixtures, season team totals and periods, player totals and periods, fixture roster, org `persons` / `entities` / `venues`, and play-by-play paginate through `Communicator._paged_payload` or `_paged_rows`. Pagination follows `links.next` first. Without `links.next`, a page counts as full when it holds `meta.limit` rows (otherwise the requested page size). `meta.count` stays a secondary stop. Official lists stop at a 25-page safety cap (`MAX_DATACORE_PAGES = 25`). Live play-by-play stops after two pages and fails the build if rows remain.
- Play-by-play parsing (`Parser._pbp_df_from_json`) filters out rows whose `status` is `deleted` before downstream possession, lineup, rotation, and shot-chart walks.

Home calls `summary/live` only for `IN_PROGRESS` fixtures visible under the active league, Show, Game Type, and Team filters, ordered least-recently-attempted first (breaking ties by earliest `startTimeLocal`) and coalesced per `(org_id, fixture_id)` via `SingleflightGroup` so three or more simultaneous live games rotate instead of starving later ones; budget- or 429-rejected attempts do not advance a fixture's attempt timestamp. It reads `status.periodId` and `clock.main`, ignores `clock.running`, and does not call `acquire()`. A remembered clock is dropped only when the rows being rendered list that fixture with a non-`IN_PROGRESS` status; fixtures absent from those rows (another season or filter) keep their clocks. When the local window is full, the rest of that list is not sent. The game banner does not call this route; it uses the play-by-play already loaded for that game.

## Response envelope

- Success: JSON has `data`.
- HTTP 5xx, or 200 without `data`: treat as an error. Callbacks must not raise unhandled; UI renders the page's English error copy defined in [Scope](spec.md#scope) (`Failed to load this view. Please try again later.` on Game/Team Stats/On/Off; `Failed to load games. Please try again later.` on Home).
- `payload_from_response` is the entry point for that rule.

## Roster and jersey

- Fixture roster `bib` wins over player-stats `shirtNumber`.
- Starters come from the fixture roster (fall back to stats when roster is missing).
- `participated` comes from player stats. In `Parser._merge_roster`, roster-only rows with no entry in a non-empty stats payload default to `false` (DNP); when the stats payload is empty (pre-tipoff or stats fetch failure), roster rows default to `true`.

## periodId

- Regulation: 1–4.
- Official OT: 11, 12, …
- Legacy data may use 5 as the first OT. The display layer reads both as `OT`.
- Team and person period statistics have no `pace` or `possessions` field. Pace possessions are counted from play-by-play in API `data` order (see [Shared basketball metrics and possession walk](spec.md#shared-basketball-metrics-and-possession-walk)). A missing play-by-play falls back to `FGA + 0.4*FTA + TO − ORB`.
- Person `/periods` and `/periods/live` reject query `isPlayer` with HTTP 400. Person totals still accept `isPlayer=true`.

## Rate limits, caching, and scheduler

### Cache layers, data abstractions, and TTLs

Core process-local abstractions referenced by the app:
- **`id table`**: Per-org dictionary merging `persons` (`personId -> name`), `entities` (`entityId -> nameFullLocal`), and `venues` (`venueId -> name`).
- **`shirt map`**: Process map `team_id -> {person_id -> bib}` preferring fixture roster `bib` over player-stats `shirtNumber`.
- **`FixtureFrame` (`frame_store`)**: Per-fixture container holding parsed `playbyplay_df`, `team_df`, `periods_df`, `roster`, `starters`, and piece timestamps. Unpinned `CONFIRMED` raw `playbyplay_df` frames are capped by `RAW_PBP_LRU_LIMIT = 24` in RAM (preserving open-game and Home hotspot pins). On `CONFIRMED` download, compact per-fixture summaries (`_pbp_summaries`, `_shot_summaries`, and inferred-starter `_summaries` / `_lineup_summaries`) are populated eagerly before raw `playbyplay_df` eviction so full seasons (>24 games) aggregate completely without refetching. Season bundles (`frame_store._bundles`) are capped by `SEASON_BUNDLE_LRU_LIMIT = 12`.
- **`LatestSeasonSnapshot` (`frame_store._latest_snapshots` + `season_store.py`)**: 2-slot immutable RAM cache (PLG latest + EASL latest, keyed by `(org_id, season_id)`) backed by persistent SQLite (`/data/season_cache.db` on Fly, `<repo>/.cache/season_cache.db` locally, or `SEASON_CACHE_DB_PATH`). Uses SQLite 3.22-compatible DDL/DML (`INSERT OR REPLACE` inside `BEGIN IMMEDIATE`, WAL + `synchronous=NORMAL` + `busy_timeout=5000`, explicit zlib-JSON codecs, `pbp_state` tracking `FINISHED`/`CONFIRMED`). Holds pre-indexed season totals/periods/entity maps, per-fixture compact summaries (`pbp`, `shot`, `rotation`, `lineup`), fixture facts/starters, incremental shirt map, `content_hash`, and monotonic `data_version`.
- **`PostGameReport`**: Single-game domain facade assembled from the 7-call game bundle (`playbyplay`, team totals, team periods, player totals, player periods, fixture roster, plus org `id table`).
- **Game drawer (`_game_snaps`, `read_game_drawer`)**: In-memory publisher map holding serialized JSON payloads for the 6 Game Dash stores (`bs`, `pbp`, `lineup`, `matchup`, `rotation`, `info`) plus fingerprint.

Process-local caches live in RAM and all TTL/cooldown checks use unified wall-clock time (`inbound/cache/wall_clock.py` — `time.time()`) so TTLs expire accurately across Fly Firecracker `auto_stop_machines = "suspend"` pauses where `time.monotonic()` freezes. HTTP response caching (`requests_cache`) uses an ephemeral local SQLite file (`synergy_communicator_cache.sqlite`) on container disk with `wal=True`, `busy_timeout=5000`, and `timeout=30.0` (no Fly volume), while latest-season compact summaries persist on the `/data` volume in `/data/season_cache.db` so cold starts hydrate without refetching settled games. Parallel HTTP waves (`run_wave`) allocate one isolated `requests.Session` per worker thread (capped at `MAX_WAVE_WORKERS = 12`, closed on wave exit; nested calls inside an active wave execute sequentially on the enclosing worker's session).

| Resource | Layer(s) | TTL / Retention | Invalidation & Notes |
|---|---|---|---|
| Five `/live` routes (`*/playbyplay/live`, etc.) & `summary/live` | HTTP (`requests_cache`) | 30s | Partial hits on the 5 bundle routes dropped on bundle failure (`summary/live` left intact) so rebuilds never mix generations |
| Live `PostGameReport` memo | Process RAM | 30s | Five routes written and expire together; failed round keeps prior memo |
| Season fixture list | HTTP (`requests_cache`) + Process RAM | 30s (both) | Process cache uses singleflight (parsed schedule preserves `startTimeUTC` alongside `startTimeLocal` for Home's UTC tip-off window); failures not stored; stale served as delayed except 401/403 |
| Season team totals & team periods | HTTP (`requests_cache`) + Process RAM (`frame_store._bundles`, 12-season LRU) | 30s | Refetched by an on-demand Team Stats or On/Off load, by `P3` historical warmup, and by the latest-season delta sync. No season watch polls them |
| Org persons / entities / venues & id table | HTTP (`requests_cache`) + Process RAM | 2h | Singleflight on id table; failures not stored |
| Official per-fixture bodies (`FINISHED`) | HTTP (`requests_cache`) | 30s | Refetched ~2 min under `force_body_refresh` while watched (catches `FINISHED -> CONFIRMED` corrections) |
| Official per-fixture bodies (`CONFIRMED`) | HTTP (`requests_cache`) | 2h when unwatched / 30s while a Game watch is active | Cold `CONFIRMED` and cold `FINISHED` opens skip `_official_digest` cache wipes; warm `CONFIRMED` drawers short-circuit cleanly, `FINISHED -> CONFIRMED` runs `_official_digest`, and watched `FINISHED` 2-min refreshes refetch under `force_body_refresh` and drop the memo when the body hash changes. No production caller notes a season, so `refresh_watched_pbp` does not run |
| Unwatched finished reports & Game drawers (`_report_cache`, `_game_snaps`) | Process RAM | 12-game per-org LRU (`REPORT_CACHE_LIMIT = 12`) | Aligned with `OPEN_PIN_LRU_LIMIT = 8` + `HOME_PIN_LRU_LIMIT = 4`; eviction preserves pinned season frames/summaries; watched game drops memo when official body hash changes |
| `FixtureFrame` & fixture facts (`frame_store`) | Process RAM (shared Game + Team Stats + On/Off) | Pinned (`CONFIRMED` stays fresh; `FINISHED` rebuildable after 30s) | `Parser.parse_game_bundle` absorbs facts directly into `frame_store`; league/season change evicts unpinned raw frames |
| Compact PBP summaries (`_pbp_summaries`, `_shot_summaries`, `_summaries`, `_lineup_summaries`) | Process RAM (`OrderedDict` LRUs) | `_pbp_summaries`: 200; `_shot_summaries`: 200; `_summaries` (rotation): 200; `_lineup_summaries`: 120 | All four store `{pbp_id, confirmed, summary}` keyed by `(org_id, fixture_id)`. `confirmed=True` entries survive `RAW_PBP_LRU_LIMIT = 24` raw-frame eviction within a season; `_lineup_summaries` also survives `pin_season()` switches while the other three drop on `_drop_released()`. `mark_stale()`, `invalidate_piece(..., 'playbyplay_df')`, `store()` (PBP replacement or `pbp_failed=True`), `put_frame()`, `clear()`, and `clear_rotation_cache()` purge unconditionally. `summary_for()` coalesces lineup walks via `frame_store.singleflight` |
| Latest-season snapshot (`_latest_snapshots` + `/data/season_cache.db`) | Process RAM (2-slot) + `/data` SQLite | 30 min wall-clock (`LATEST_SEASON_TTL_SECONDS = 1800`) | Coalesced via `singleflight`. Re-reads schedule, team totals, and team periods. Downloads a finished fixture in 24-fixture chunks when it is missing, when `pbp_state` is not `ok`, when status changes `FINISHED` → `CONFIRMED`, or when its team-totals or period `statistics` digest differs. A fixture that remains `FINISHED` is downloaded only when that digest differs. `empty_confirmed` is selected on a normal open only when the digest differs, and on admin `Refresh` even when it matches. A handled play-by-play failure is stored as `failed` and selected again on the next stale open. A matching `CONFIRMED` `ok` fixture is not downloaded, including on admin `Refresh`. The full head is committed and `synced_at_epoch` advances when the attempt finishes. A member open does not force-refresh the head. Admin `Refresh` enters `force_body_refresh(SHORT_CACHE_SECONDS)` only inside the schedule, totals, and periods calls. Selected fixture downloads set `_force_refresh` and keep `fixture_body_expire` (`CONFIRMED` 2h, `FINISHED` 30s). `force=True` does not adopt an in-flight `force=False` result and still ignores the 60s cooldown. `prune_non_latest` deletes rows that are no longer a latest season. Non-auth failures with a snapshot keep it plus a 60s retry cooldown; with no snapshot the error is re-raised. 401/403 fails closed |
| Compiled On/Off scopes (`frame_store._on_off_scopes`) | Process RAM | 48-entry LRU (`ON_OFF_SCOPE_LRU_LIMIT = 48`) | Keyed by 7-tuple `(org_id, season_id, game_type, team_id, opponent_id, stadium_id, site)` storing `(version, stamp, payload)` (`pairs_buckets` populated only when a single `Opponent` is active). Validated against `data_version` so unchanged snapshots survive syncs; invalidation is scoped per `(org_id, season_id)` |
| Bearer token | Process RAM | Synergy `expiresIn` minus 60s | Per-org lock; 401/403 triggers one refresh-and-retry |

### Rate-limit budget

- Each organization allows **2 origin calls per live route per rolling 60 seconds**. Reserving a bundle takes one call on all five `LIVE_ROUTES` before `PostGameReport` runs. `summary/live` is outside that reserve. Page 1 of each live route uses that reserved stamp. Every later page spends its own slot, including while the bundle hold is active.
- A game whose live play-by-play needed two pages waits until two `pbp` slots are free before `acquire()` returns `fetch`.
- A local page-2 block keeps the last snapshot and does not mark it delayed. With no snapshot it raises `LiveBudgetWait`. A `429` cooldown still marks the last snapshot delayed.
- A cache hit does not count against the budget. A live route does not retry a 5xx. A non-live 5xx may retry once. A 401/403 retries once after token refresh when that route still has room.
- HTTP `429` pauses that organization's live calls until `Retry-After` (capped at 300 seconds), or 60 seconds when the header is missing, non-numeric, non-finite, or `<= 0`. Official non-live 429 responses are not written into `LiveBudget`. Each live `429` logs one `WARNING` with `Retry-After`, the rate-limit headers, the cooldown applied, and the local window count.
- Home and Game poll every 35 seconds while active (Home auto-disables outside live games and `[-30m, +60m]` UTC tip-off windows; Team Stats has no background polling). One watched live game fetches about every 35 seconds. Two or more games watched within 70 seconds share one origin bundle per organization every 35 seconds, round-robin (`~35s × N`, e.g., ~70s for 2 games, ~105s for 3). A game leaves the rotation after 70 seconds without a poll.
- Two newly opened games may both fetch immediately, spending the minute's 2 calls; no live origin request follows until 60 seconds later (expected schedule, not failure). A game that has already reserved a bundle waits for its turn and 35-second slot even when the build stored no snapshot.
- Concurrent lookups for the same organization and `game_id` build once (singleflight). The budget, singleflight, memos, watches, and drawer are process-local. Running more than one worker invalidates these guarantees; keep `--workers 1`.

### Background publisher queues

Game polling callbacks (`read_game_drawer`) do not build reports and do not wait on in-flight fetches; they note a watch (org + `game_id`) and read the process drawer, emitting `match_info_store` plus only the active tab's store(s) tracked via compact `game-drawer-hashes` (`update_pane_report` falls back to `peek_game` in RAM when `bs_store` or `lineup_store` is `None`), while `_paint_info` resolves only from process RAM (`peek_game` / `cached_fixture_match` / `cached_id_table`) with zero schedule network scans. Home's async callback (`serve_home_game_list`) runs `load_home_game_list` on a dedicated 3-thread `_HOME_EXECUTOR` via `contextvars.copy_context().run(...)` (isolating auth's default 5-thread `asyncio.to_thread` pool while preserving `poll_meta_var` and request principal), opts into `catalog_cache` stale-while-revalidate with a 25-second follower `wait_timeout`, caps `refresh_summaries()` scans at 15 seconds (`budget_seconds=15.0`, pre-loop seeding + non-blocking in-flight recall via `SingleflightGroup.is_inflight`, plus one-cycle filter-return grace in `summary_last_ok_epoch`), fetches the season schedule and cold id table in a flat `run_wave`, and queues deferred P2/P3 prefetch (`defer_seconds=2.0`, starting past the Home response window). Chained `update_home_view` reads cached RAM clocks only (`refresh=False`, zero outbound `summary/live`). Moving Home polling onto `publisher.py` is deferred to Phase 2 (revisit on `>= 3` Home aborts or `>= 2` concurrent Home timeouts in one live game, or `> 5` concurrent Home tabs across 2 consecutive live games). Team Stats and `/on-off` read the 30-minute SQLite-backed `LatestSeasonSnapshot` on latest seasons (`ensure_latest_season_synced`) inside the request. Latest seasons are not queued on P1 or P3. Historical seasons are not queued on P1 (`note_season` has no production caller); Home and Team Stats queue them on P3 via `note_prefetch_season`. Synchronous on-demand exceptions are cold Team Stats/On/Off loads and Game Lineup sizes 4/3/2. There are no ad-hoc background threads; `publisher.py` is the single `threading.Event`-woken priority scheduler:

- **P0**: Watched live games (~35s cadence).
- **Pre-tipoff (`kind='pregame'`)**: Watched `PENDING`/`ABOUT_TO_START`/`WARM_UP`/`ON_PITCH` games (60s cadence, 150s watch TTL); skips all 5 `LIVE_ROUTES`, fetches official `/roster`, and probes isolated `summary/live` via `probe_pregame_started` / `summary_play_started` only near tip-off (when no active `IN_PROGRESS` Home live clocks need the org's `summary` budget) to transition only on `periodId >= 2` or moved opening-quarter clock (`0 < clock < quarter_seconds`, where `PT0S` and unmoved opening clocks hold `#wrap-pregame`, and an empty PBP + Box Score bundle latches back to `_build_pregame_snapshot`).
- **P1**: Watched official games (~2 min cadence). Seasons are not watched.
- **P2**: Home hotspot finished Game Drawer pre-assembly (`pin_home` 4-slot LRU per org): phase 1 builds all 6 stores into `_game_snaps`; phase 2 warms 4/3/2-player lineups.
- **P3**: Cross-page Team Stats incremental season warmup for historical non-latest seasons only (`note_prefetch_season` is a no-op for latest seasons): season bundle totals + periods, then play-by-play in batches of 4, then fixture facts and remaining rotation/lineup summaries in batches of 4.
- **Team Stats & `/on-off` summary reuse & auth fail-closed**: Team Stats tabs pass `allow_confirmed_summary=True` (`summary_kind='pbp'|'shot'|'rotation'|'lineup'`) so >24-game seasons read warm compact `CONFIRMED` summaries (and `FINISHED` summaries inside `LatestSeasonSnapshot`) without refetching evicted raw PBP. `/on-off` does not enqueue P3; it calls `schedule_chrome(..., pin=False, honor_ttl=True)`, `rotation_games(..., allow_confirmed_summary=True, summary_kind='lineup')`, and `load_fixture_facts(..., allow_confirmed_summary=True)`. Both `team_season._download_pbp()`, `team_rotation.load_fixture_facts._one()`, and `latest_season_sync.ensure_latest_season_synced()` re-raise `SynergyAuthError` so 401/403 responses always fail closed.

- A watch drops after 70 seconds without a note (150 seconds for `kind='pregame'`). The same key does not start a second job while one is running. `read_game_drawer` steps initial pending waits across `READER_WAIT_STEPS_MS = (400, 600, 800, 1200, 2000)` ms (resetting to `400ms` on game/league change while keeping the current interval on tab switches); after a watched game completes its first attempt (`last_run` set), `game_pending()` returns `False` even if no snapshot was stored (preventing perpetual rapid polling on permanent 404/upstream errors, settling to `60s` pregame or `35s` active/`FINISHED`). Browser tabs also disable `home-interval` and `interval-component` while `document.hidden` is `true`, and `assets/visibility_pause.js` honors `data-home-poll-active="0"` and `data-game-poll-active="0"` so idle Home schedules and settled `CONFIRMED` games are never re-enabled on tab focus.

## Diagnostics: player minutes log

`Parser.parse_game_bundle` writes `synergy.live.minutes` at INFO with prefix `player-minutes`. Box Score display is unchanged. A live bundle is logged. An official bundle for that same organization and fixture is logged only after this process has already logged a live bundle for it; other official games stay quiet. A repeat snapshot with identical gap counts and gap rows writes nothing.

- `missing` counts totals rows whose `statistics` object has no `minutes` key, or whose value is null or blank. `missing_with_counts` also requires a non-zero counting stat.
- Row lines record `starter`, `participated`, `minutes`, `present` (`missing`, `null`, or `blank`), and `points`. `period=all` is the totals row; period rows use `periodId`.
- When a totals row lacks `minutes`, one `keys=` line lists sorted statistics names for that route once. A later duration for a logged gap writes `filled`. A failed player-totals payload writes `failed=1` and no row lines.
- Official follow-up tracking lives in this process only; a restart or Fly sleep drops it. Grep `player-minutes` in process stdout.

## Diagnostics: polling observability (`poll_log.py`)

Pure-ASGI middleware `PollObservabilityMiddleware` sits between `SessionMiddleware` and `AuthGate` (zero imports from `auth`, `domain`, `ui`, or `pages`). It binds a fresh mutable `dict` in `poll_meta_var` per `POST /_dash-update-component` request so worker threads mutate metadata in place, takes a shallow snapshot at response start and `finally`, and emits UTC-timestamped `INFO` lines to `sys.stdout` (`propagate=False`):

- Startup emits `poll_boot boot=<8-hex>` once.
- Five optional response headers feed client State B (`LiveBudget.expected_cadence_seconds` doubles whenever any watched fixture needs 2-page PBP; `LiveBudget.cooldown_remaining_seconds` decays on the client): `X-Poll-Has-Live`, `X-Poll-Snap-Age-S`, `X-Poll-Cadence-S`, `X-Poll-Cooldown-S`, `X-Poll-Delayed` (`stats_delayed` folds in on `tab-bs` only; `failed=True` Home errors emit `delayed=0`).
- Four sanitized request headers (`re.fullmatch`, `<= 64` bytes, allowlist): `X-Poll-Tab`, `X-Poll-Seq`, `X-Poll-Reason`, `X-Poll-Fails`. Authenticated requests echo sanitized values on `seq == 1`, `fails > 0`, non-normal reasons, non-200 status, `disc=1` (`http.disconnect`/`CancelledError`), or slow calls (`>= 3000ms` Game, `>= 8000ms` Home), suppressing healthy `seq >= 2`. HTTP `401`/`403`/`503` omit duplicate `poll` lines; unexpected unauthenticated outcomes log static fields with `unauthed=1`. Zero PII is logged.
- Client diagnostics stay in closure memory (`window.dash_clientside.poll_guard.getLog()`, 8-hex `tab_id`, `<= 80` deep-cloned entries).
