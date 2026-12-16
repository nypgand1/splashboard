# Agent entry

Read the matching spec before changing behavior or fixing a bug.

- Product behavior (pages, tabs, finished vs live, Rotation, English UI, Report canvas including GridStack / JS tables / DMC chrome / localStorage): [docs/spec.md](docs/spec.md)
- Synergy hosts, PLG and EASL organizations, official vs `/live`, token, roster, periodId, rate limits: [docs/synergy.md](docs/synergy.md)
- Domain glossary and controlled vocabulary: [CONTEXT.md](CONTEXT.md)
- Local run, tests, deploy, environment variables: [README.md](README.md)

## Daily

### Commands & Security

- Dev/test dependencies: `python3 -m pip install -r requirements-dev.txt` (production deploys consume `requirements.txt` only).
- Unit command: `python3 -m unittest discover -s tests -v`
- Browser smoke: `python3 -m pytest tests/e2e -q` (needs Chromium once: `python3 -m playwright install chromium`). In a no-network sandbox, `tests/e2e/test_auth.py::test_authenticated_home_and_account_menu` fetches the `DashIconify` account SVG from Iconify CDN; run the offline suite with `-k "not test_authenticated_home_and_account_menu"` and run that single test with network access.
- Report PDF text extract (when `assets/report_pdf.js`, `assets/report_blocks.js` PDF/font draw, or `NotoSansTC-Regular.ttf` change): `python3 -m pytest tests/e2e -q -m pdf_text -o addopts='-q --tb=short'`. Assert table-cell tokens (`PT` or `Min`, plus `20:00` or `Lin`). Score titles, page-header names, and notes do not count.
- Tests use mocks and small fixtures. They do not call live Synergy.
- Credentials travel only as `SYNERGY_PLG_CREDENTIAL_ID`, `SYNERGY_PLG_CREDENTIAL_SECRET`, `SYNERGY_EASL_CREDENTIAL_ID`, and `SYNERGY_EASL_CREDENTIAL_SECRET`. Do not commit them. Do not put them in `fly.toml` `[env]`.
- Do not `git push` or `fly deploy` unless asked.
- Git commit messages must be a single line (no multi-line bodies).
- UI strings are English.

### Session & ADR Workflow

- Resume unfinished work by querying `codebase-memory` MCP first and checking `git status -s` for modified file names. NEVER run bare `git diff` across the entire workspace. Inspect specific files (`git diff path/to/file.py`) only when strictly necessary. Do not reread whole page modules (`pages/game.py`, `pages/home.py`) when the targeted diff or graph already names the change.
- Save product decisions to `codebase-memory` by updating the ADR before ending the turn. Keep the test ladder in this file, out of the ADR.
- Do not create or edit `docs/adr/`. Behavior and the reason for a rule live in [docs/spec.md](docs/spec.md). The graph ADR stays a short index written with `manage_adr` `mode=set_sections`; when the merged document would exceed 8000 characters, shorten an older section in that same call. Do not use `mode=update`.
- Confirm product decisions before editing to avoid repeated Playwright runs.
- When changing user-visible UI (layout, tabs, routing, rendered data), run the Playwright command in Verification cadence. A single static screenshot is not enough.

## Verification cadence

When the diff only changes documentation files (`AGENTS.md`, `README.md`, `CONTEXT.md`, `docs/*.md`), skip the unit suite and Playwright.

1. After every code change, run the full unit suite (`python3 -m unittest discover -s tests -v`).
2. Run Playwright (`python3 -m pytest tests/e2e -q`) before `git commit`, or when the user says the UI work is done, whichever comes first. Skip a second run if this round already ran one. Non-UI changes (parser, cache, status helpers with no layout change) skip browser tests. See Playwright Contracts below for suite coverage.
3. Repair failures in this same session. Use the pytest short traceback and assertion message. Do not dump the page accessibility tree, inner HTML, or a screenshot into the transcript. Screenshots may be written under `scratch/` and left unread.

Acceptance for browser checks is the Playwright process exit code. That command is how this repo satisfies a generic instruction to verify in the browser. If the pytest traceback is not enough to fix the failure and a developer decision is required, ask the developer and wait. Leave chrome-devtools, Playwright MCP, and interactive browser-protocol sessions (page snapshots, per-click dumps, live `evaluate`) closed until that reply explicitly allows one.

## UI, DMC & AG Grid contracts

- **Spec reference**: When designing a new page/tab or performing major layout refactoring, follow [docs/spec.md](docs/spec.md) for color tokens, typography, badge mappings, and page layouts.
- **DMC docs**: DMC v2 maps to Mantine v8. Do not follow Mantine v9 docs. [DMC Component Reference](https://www.dash-mantine-components.com/assets/llms.txt).
- **DMC Primitives & No DBC**: Use `dash_mantine_components as dmc` exclusively (`dmc.AppShell`, `dmc.Stack` for vertical rhythm, `dmc.Group` for inline actions, `dmc.SimpleGrid` for cards). Never import or use Dash Bootstrap Components (DBC), raw `html.Div` layout grids/stacks (Dash callback/pane mount hosts are permitted), or React hook patterns (`@mantine/*`).
- **Four States for Every View**: Every data view must explicitly handle: `Loading` (`dmc.Skeleton`), `Empty` (English copy + next step), `Error` (`dmc.Alert`, recoverable, no traceback), and `Success`.
- **Custom Cell Rendering**: Custom AG Grid React cell renderers reside in `assets/ag_grid_cells.js` via `window.dashAgGridComponentFunctions` (and grid handlers on `window.dashAgGridFunctions`). `dash-ag-grid` `{"function": "..."}` expressions (formatters, `colSpan`, comparators, `postSortRows`) live in `ui/tables/ag_grid.py`.
- **Unit Test Contracts**: Unit tests cover Python contracts: per-column alignment on `headerClass` / `cellClass` / `textAlign`, DMC component types (`AppShell`, `Skeleton`, `Alert`), Python `style` colors (winner cells, team stripe, player dots), empty/error copy, auth/storage invariants, and fixture-status buckets (`synergy_inbounder/game_status.py`).
- **Playwright Contracts**: `tests/e2e` covers Home filters, Last Update, and row links; Team Stats tabs, filters, and cards; On/Off & WOWY tabs, dual-sticky `#`/`PLAYER`, team-grouped click-only picker sizing, 2-column card grid (5 cards), synchronized sorting, and async skeletons; Auth/Admin access & role-gated Report visibility; Game tabs (including 375px 3-column grid and responsive layout); Report first-paint, leave/return, delete page, drag-reorder + post-reorder delete, corner-centered overlay handles, notes auto-height & HTML sanitization, PDF export, and sticky chrome; Rotation wide/narrow lanes (`>= 768px` vs `< 768px`) and Show DNP alignment; 375px/1280px Home; table-pan hosts; and sampled AG Grid paint (`+/-` color, starter marker, `text-align`). Exact pixel and color tolerances live in [docs/spec.md](docs/spec.md).
