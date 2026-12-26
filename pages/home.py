import asyncio
from concurrent.futures import ThreadPoolExecutor
import contextvars
import datetime
import json
import time

from dash import (
    Input,
    Output,
    State,
    callback,
    clientside_callback,
    ctx,
    dcc,
    html,
    no_update,
    register_page,
)
from dash.development.base_component import Component
import dash_mantine_components as dmc
import pandas as pd

from inbound.cache.catalog_cache import cached_id_table
from inbound.cache.wall_clock import elapsed_since, wall_now
from poll_log import set_poll_response_meta
from synergy_inbounder.communicator import SynergyAuthError
from synergy_inbounder.http_wave import run_wave
from synergy_inbounder.live_budget import BUDGET
from synergy_inbounder.logs import auth as log_auth
from synergy_inbounder.logs import data as log_data
from synergy_inbounder.logs import season as log_season
from synergy_inbounder.logs import unexpected as log_unexpected
from synergy_inbounder.live_clock import (
    forget_finished,
    recall,
    refresh_summaries,
    summary_last_ok_epoch,
)
from synergy_inbounder.names import TEAM_TBD, display_name
from synergy_inbounder.runtime_cache import (
    LIVE_CADENCE_SECONDS,
    id_refresh_state,
    season_refresh_state,
)
from domain.schedule_filters import (
    LEAGUE_EASL,
    LEAGUE_OPTIONS,
    LEAGUE_PLG,
    default_season_id,
    fixture_type_options as game_type_options,
    plain_fixture_type,
    seasons_for,
)
from synergy_inbounder.settings import (
    EASL_SEASON_ID,
    EASL_SEASONS,
    SYNERGY_EASL_ORGANIZATION_ID,
    SYNERGY_ORGANIZATION_ID,
    SYNERGY_SEASON_ID,
    SYNERGY_SEASONS,
)
from synergy_inbounder.parser import Parser
from synergy_reporter.schedule_menu import named_side_options
from synergy_inbounder.game_status import (
    format_score_display,
    is_live_play_status,
    score_is_clickable,
    status_bucket,
)
from ui_kit import (
    EMPTY_HOME,
    EMPTY_HOME_FILTER,
    EMPTY_HOME_FILTER_NEXT,
    EMPTY_HOME_FILTER_TEAM_NEXT,
    EMPTY_HOME_NEXT,
    ERROR_HOME,
    REFRESH_DELAYED,
    empty_state,
    error_alert,
    filter_control,
    filter_pack,
    join_meta,
    last_update_line,
    loading_skeleton,
    matchup_line,
    matchup_score_parts,
    meta_cluster,
    sized_select,
    status_badge,
    to_jsonable as _jsonable,
)

register_page(
    __name__,
    name='Splashboard TFB | Home',
    top_nav=True,
    path='/'
)

SHOW_UPCOMING = 'upcoming'
SHOW_RESULTS = 'results'
SHOW_ALL = 'all'
SHOW_OPTIONS = [
    {'label': 'Upcoming', 'value': SHOW_UPCOMING},
    {'label': 'Results', 'value': SHOW_RESULTS},
    {'label': 'All', 'value': SHOW_ALL},
]
TEAM_ALL = 'all'
TEAM_ALL_LABEL = 'All Teams'
HOME_LAST_UPDATE_PENDING = 'Last Update: —'
_TAIPEI = datetime.timezone(datetime.timedelta(hours=8))
_HOME_EXECUTOR = ThreadPoolExecutor(max_workers=3, thread_name_prefix='home-sync')


def initial_home_filters():
    return {
        'show': SHOW_UPCOMING,
        'game_type': None,
        'team': TEAM_ALL,
        'league': LEAGUE_PLG,
        'seasons': {
            LEAGUE_PLG: SYNERGY_SEASON_ID,
            LEAGUE_EASL: EASL_SEASON_ID,
        },
        'loaded': False,
    }


def initial_home_scope():
    return {'league': LEAGUE_PLG, 'season_id': SYNERGY_SEASON_ID}


def layout():
    return html.Div([
        dcc.Interval(
            id='home-interval',
            interval=LIVE_CADENCE_SECONDS * 1000,
            n_intervals=0,
        ),
        dcc.Store(id='home-filter-store', data=initial_home_filters()),
        dcc.Store(id='home-scope-store', data=initial_home_scope()),
        dcc.Store(id='home-filter-pack-sync'),
        dcc.Store(id='home-poll-active-sync'),
        html.Div(
            id='home-poll-status',
            className='poll-status-slot no-print',
            role='status',
            **{'aria-live': 'polite'},
        ),
        html.Div(
            id='home-game-list',
            children=loading_skeleton(),
        ),
    ])


def _first_home_load(n_intervals):
    return not isinstance(n_intervals, int) or n_intervals == 0


def _home_filter_values(filters):
    if not isinstance(filters, dict):
        return SHOW_UPCOMING, None
    return filters.get('show') or SHOW_UPCOMING, filters.get('game_type')


def _triggered_id():
    try:
        return ctx.triggered_id
    except Exception as exc:
        log_data.debug('home triggered id unavailable: %s', exc)
        return None


def _scope_values(scope, filters):
    from synergy_inbounder.communicator import is_valid_fixture_id
    if isinstance(scope, dict) and scope.get('league') and scope.get('season_id'):
        league = scope['league'] if scope['league'] in (LEAGUE_PLG, LEAGUE_EASL) else LEAGUE_PLG
        season_id = scope['season_id'] if is_valid_fixture_id(scope['season_id']) else default_season_id(league)
        return league, season_id
    filters = filters if isinstance(filters, dict) else {}
    league = filters.get('league') or LEAGUE_PLG
    if league not in (LEAGUE_PLG, LEAGUE_EASL):
        league = LEAGUE_PLG
    seasons = filters.get('seasons') if isinstance(filters.get('seasons'), dict) else {}
    raw_season = seasons.get(league)
    if not is_valid_fixture_id(raw_season):
        raw_season = default_season_id(league)
    return league, raw_season


def _season_map(filters):
    raw = {}
    if isinstance(filters, dict) and isinstance(filters.get('seasons'), dict):
        raw = dict(filters['seasons'])
    raw.setdefault(LEAGUE_PLG, SYNERGY_SEASON_ID)
    raw.setdefault(LEAGUE_EASL, EASL_SEASON_ID)
    return raw


def _stored_team(value):
    text = str(value or '').strip()
    return text or TEAM_ALL


def _active_team(team, filters):
    if team is not None:
        return _stored_team(team)
    if isinstance(filters, dict):
        return _stored_team(filters.get('team'))
    return TEAM_ALL


def apply_home_filters(
    show, game_type, league, season_id, filters, triggered, records=None, team=None,
):
    filters = filters if isinstance(filters, dict) else {}
    seasons = _season_map(filters)
    current = filters.get('league') or LEAGUE_PLG
    if current not in (LEAGUE_PLG, LEAGUE_EASL):
        current = LEAGUE_PLG
    next_show = filters.get('show') or SHOW_UPCOMING
    next_type = filters.get('game_type')
    next_team = _active_team(team, filters)
    scope = None
    if triggered == 'home-show':
        next_show = show or SHOW_UPCOMING
        next_type = game_type
        if isinstance(records, list):
            next_team = coerce_team(records, next_team)
            next_type = game_type_for_show(records, next_show, game_type, next_team)
    elif triggered == 'home-game-type':
        next_type = game_type
    elif triggered == 'home-team':
        next_team = _stored_team(team)
        if isinstance(records, list):
            next_team = coerce_team(records, next_team)
            next_type = game_type_for_show(records, next_show, game_type, next_team)
    elif triggered == 'home-league':
        next_league = league if league in (LEAGUE_PLG, LEAGUE_EASL) else LEAGUE_PLG
        if next_league != current:
            current = next_league
            next_type = None
            next_team = TEAM_ALL
            scope = {'league': current, 'season_id': seasons[current]}
        else:
            next_team = _active_team(None, filters)
    elif triggered == 'home-season':
        if season_id and season_id != seasons[current]:
            seasons[current] = season_id
            next_type = None
            next_team = TEAM_ALL
            scope = {'league': current, 'season_id': seasons[current]}
        else:
            next_team = _active_team(None, filters)
    data = {
        'show': next_show,
        'game_type': next_type,
        'team': next_team,
        'league': current,
        'seasons': seasons,
        'loaded': False if scope is not None else bool(filters.get('loaded', False)),
    }
    return data, scope


def _parse_utc_timestamp(value):
    if value is None or value == '':
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    try:
        parsed = pd.to_datetime(value, utc=True)
    except Exception:
        return None
    if pd.isna(parsed):
        return None
    return parsed.to_pydatetime()


def should_poll_home(records, now_utc=None):
    """True when any game is live/pre-tipoff or an unplayed game tips off within [-30m, +60m] UTC."""
    now = (
        datetime.datetime.now(datetime.timezone.utc)
        if now_utc is None
        else now_utc
    )
    if now.tzinfo is None:
        now = now.replace(tzinfo=datetime.timezone.utc)
    for row in records or ():
        if not isinstance(row, dict):
            continue
        status = _status_value(row)
        if is_live_play_status(status):
            return True
        if status_bucket(status) != 'unplayed' or _is_if_needed(row):
            continue
        start_utc = _parse_utc_timestamp(row.get('startTimeUTC'))
        if start_utc is None:
            continue
        delta_seconds = (start_utc - now).total_seconds()
        if -30 * 60 <= delta_seconds <= 60 * 60:
            return True
    return False


def _home_poll_meta(rows, show, game_type, league, team, delayed):
    org = _organization_for_home_league(league)
    dict_rows = [row for row in (rows or ()) if isinstance(row, dict)]
    visible_live = [
        str(row['fixtureId'])
        for row in filter_schedule_records(
            candidates_for_team(dict_rows, team), show, game_type,
        )
        if str(row.get('status') or '').strip().upper() == 'IN_PROGRESS' and row.get('fixtureId')
    ]
    all_live = [
        str(row['fixtureId'])
        for row in dict_rows
        if str(row.get('status') or '').strip().upper() == 'IN_PROGRESS' and row.get('fixtureId')
    ]
    has_live = 1 if visible_live else 0
    cadence_s = LIVE_CADENCE_SECONDS * len(all_live) if has_live else LIVE_CADENCE_SECONDS
    snap_ts = summary_last_ok_epoch(org, visible_live, cadence_s=cadence_s) if has_live else None
    snap_age_s = int(elapsed_since(snap_ts, now=wall_now())) if snap_ts is not None else None
    cooldown_s = BUDGET.cooldown_remaining_seconds(org, 'summary')
    set_poll_response_meta(
        route='home',
        has_live=has_live,
        snap_age_s=snap_age_s,
        cadence_s=cadence_s,
        cooldown_s=cooldown_s,
        delayed=1 if delayed else 0,
    )


def load_home_game_list(n_intervals=0, scope=None, filters=None):
    t_total = time.monotonic()
    first = _first_home_load(n_intervals) or (
        isinstance(filters, dict) and filters.get('loaded') is False
    )
    triggered = _triggered_id()
    scope_change = triggered == 'home-scope-store'
    show, game_type = _home_filter_values(filters)
    team = _active_team(None, filters)
    league, season_id = _scope_values(scope, filters)
    prefetch = bool(first or scope_change)
    try:
        df = df_data(prefetch=prefetch, league=league, season_id=season_id)
        org = _organization_for_home_league(league)
        season_key = season_id or default_season_id(league)
        refresh = season_refresh_state(org, season_key)
        names = id_refresh_state(org)
    except SynergyAuthError:
        log_auth.exception('home game list auth failed')
        set_poll_response_meta(
            route='home',
            has_live=0,
            snap_age_s=None,
            cadence_s=LIVE_CADENCE_SECONDS,
            cooldown_s=0,
            delayed=0,
        )
        return render_home_page(
            None,
            show=show,
            game_type=None,
            league=league,
            season_id=season_id,
            failed=True,
        ), no_update, False
    except Exception:
        log_unexpected.exception('home game list failed')
        if first or scope_change:
            set_poll_response_meta(
                route='home',
                has_live=0,
                snap_age_s=None,
                cadence_s=LIVE_CADENCE_SECONDS,
                cooldown_s=0,
                delayed=0,
            )
            return render_home_page(
                None,
                show=show,
                game_type=None,
                league=league,
                season_id=season_id,
                failed=True,
            ), no_update, False
        set_poll_response_meta(
            route='home',
            has_live=0,
            snap_age_s=None,
            cadence_s=LIVE_CADENCE_SECONDS,
            cooldown_s=BUDGET.cooldown_remaining_seconds(
                _organization_for_home_league(league), 'summary',
            ),
            delayed=1,
        )
        return no_update, no_update, no_update
    df_attrs = getattr(df, 'attrs', None) if df is not None else None
    raw_timings = df_attrs.get('timings') if isinstance(df_attrs, dict) else None
    timings = raw_timings if isinstance(raw_timings, dict) else {}
    season_ms = float(timings.get('season_ms') or 0.0)
    id_table_ms = float(timings.get('id_table_ms') or 0.0)
    records = [] if df is None or df.empty else schedule_records(df, league=league)
    poll_disabled = not should_poll_home(records)
    stamp = refresh.get('label')
    delayed = bool(refresh.get('delayed') or names.get('delayed'))
    if first or scope_change:
        show, game_type = entry_home_view(records)
        team = TEAM_ALL
    else:
        team = coerce_team(records, team)
    t_clocks = time.monotonic()
    records = _apply_live_clocks(records, show, game_type, league, team)
    clocks_ms = (time.monotonic() - t_clocks) * 1000.0
    total_ms = (time.monotonic() - t_total) * 1000.0
    _home_poll_meta(records, show, game_type, league, team, delayed)
    log_season.info(
        'home load league=%s season=%s season_ms=%.0f id_table_ms=%.0f clocks_ms=%.0f total_ms=%.0f rows=%d',
        league,
        season_key,
        season_ms,
        id_table_ms,
        clocks_ms,
        total_ms,
        len(records),
    )
    if first or scope_change:
        page = render_home_page(
            records,
            show=show,
            game_type=game_type,
            team=team,
            league=league,
            season_id=season_id,
            stamp=stamp,
            delayed=delayed,
            poll_active=not poll_disabled,
        )
        return page, home_filters_after_default(
            filters, league, season_id, show, game_type,
        ), poll_disabled
    page = render_home_page(
        records,
        show=show,
        game_type=game_type,
        team=team,
        league=league,
        season_id=season_id,
        stamp=stamp,
        delayed=delayed,
        poll_active=not poll_disabled,
    )
    stored_team = _active_team(None, filters)
    if team != stored_team and isinstance(filters, dict):
        data = dict(filters)
        data['show'] = show
        data['game_type'] = game_type
        data['team'] = team
        return page, data, poll_disabled
    return page, no_update, poll_disabled


@callback(
    Output('home-game-list', 'children'),
    Output('home-filter-store', 'data', allow_duplicate=True),
    Output('home-interval', 'disabled'),
    Input('home-interval', 'n_intervals'),
    Input('home-scope-store', 'data'),
    State('home-filter-store', 'data'),
    prevent_initial_call='initial_duplicate',
)
async def serve_home_game_list(n_intervals=0, scope=None, filters=None):
    loop = asyncio.get_running_loop()
    ctx_copy = contextvars.copy_context()
    return await loop.run_in_executor(
        _HOME_EXECUTOR, ctx_copy.run, load_home_game_list, n_intervals, scope, filters,
    )


@callback(
    Output('home-filter-store', 'data', allow_duplicate=True),
    Output('home-scope-store', 'data'),
    Output('home-game-type', 'value'),
    Input('home-show', 'value'),
    Input('home-game-type', 'value'),
    Input('home-league', 'value'),
    Input('home-season', 'value'),
    Input('home-team', 'value'),
    State('home-filter-store', 'data'),
    State('home-schedule-store', 'data'),
    prevent_initial_call=True,
)
def remember_home_filters(show, game_type, league, season_id, team, filters, records):
    triggered = ctx.triggered_id
    data, scope = apply_home_filters(
        show, game_type, league, season_id, filters, triggered, records, team=team,
    )
    type_out = no_update
    if scope is None and data.get('game_type') != game_type:
        type_out = data.get('game_type')
    if (
        scope is None
        and isinstance(filters, dict)
        and data == filters
        and type_out is no_update
    ):
        return no_update, no_update, no_update
    if scope is None:
        return data, no_update, type_out
    return data, scope, no_update


@callback(
    Output('home-schedule-list', 'children', allow_duplicate=True),
    Input('home-schedule-store', 'data'),
    Input('home-show', 'value'),
    Input('home-game-type', 'value'),
    Input('home-team', 'value'),
    State('home-scope-store', 'data'),
    prevent_initial_call=True,
)
def update_home_view(records, show, game_type, team=None, scope=None):
    if isinstance(records, dict) and records.get('_ui') == 'error':
        set_poll_response_meta(
            route='home',
            has_live=0,
            snap_age_s=None,
            cadence_s=LIVE_CADENCE_SECONDS,
            cooldown_s=0,
            delayed=0,
        )
        return error_alert(ERROR_HOME)
    rows = list(records or [])
    team = _active_team(team, None)
    triggered = _triggered_id()
    if triggered in ('home-show', 'home-team'):
        if triggered == 'home-team':
            team = coerce_team(rows, team)
        game_type = game_type_for_show(rows, show, game_type, team)
    head = rows[0] if rows else None
    if isinstance(scope, dict) and scope.get('league'):
        league, season_id = _scope_values(scope, None)
    else:
        league = head.get('league') if isinstance(head, dict) and head.get('league') else LEAGUE_PLG
        season_id = default_season_id(league)
    org = _organization_for_home_league(league)
    if triggered in ('home-team', 'home-game-type', 'home-show') and rows:
        try:
            from synergy_inbounder.runtime_cache import prefetch_latest_games
            prefetch_latest_games(
                rows,
                max_games=2,
                organization_id=org,
                team=team,
                game_type=game_type,
                league=league,
            )
        except Exception:
            log_unexpected.exception('home adaptive prefetch failed')
    rows = _apply_live_clocks(rows, show, game_type, league, team, refresh=False)
    delayed = bool(
        season_refresh_state(org, season_id).get('delayed')
        or id_refresh_state(org).get('delayed')
    )
    _home_poll_meta(rows, show, game_type, league, team, delayed)
    return render_schedule_list(rows, show, game_type, team)


clientside_callback(
    'function() { return %s; }' % json.dumps(_jsonable(loading_skeleton())),
    Output('home-schedule-list', 'children', allow_duplicate=True),
    Input('home-league', 'value'),
    Input('home-season', 'value'),
    prevent_initial_call=True,
)


clientside_callback(
    """
    function() {
        var api = window.dash_clientside && window.dash_clientside.filter_pack;
        if (api && api.sync) {
            api.sync();
        }
        return window.dash_clientside.no_update;
    }
    """,
    Output('home-filter-pack-sync', 'data'),
    Input('home-game-list', 'children'),
)


clientside_callback(
    """
    function(children) {
        var props = children && children.props;
        var val = props && props['data-home-poll-active'];
        if (document.body) {
            document.body.setAttribute('data-home-poll-active', val === '0' ? '0' : '1');
        }
        return window.dash_clientside.no_update;
    }
    """,
    Output('home-poll-active-sync', 'data'),
    Input('home-game-list', 'children'),
)


def _plain(value):
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except Exception as exc:
        log_data.debug('home value na check failed: %s', exc)
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if hasattr(value, 'item'):
        try:
            return value.item()
        except Exception as exc:
            log_data.debug('home scalar unwrap failed: %s', exc)
    return value


def _start_value(row):
    return row.get('startTimeLocal') or row.get('Time')


def _status_value(row):
    return row.get('status') if row.get('status') not in (None, '') else row.get('Status')


def _fixture_type_value(row):
    primary = plain_fixture_type(row.get('fixtureType'))
    if primary:
        return primary
    return plain_fixture_type(row.get('Game Type')) or None


def _parse_start(value):
    if value is None or value == '':
        return None
    try:
        if pd.isna(value):
            return None
    except Exception as exc:
        log_data.debug('home start na check failed: %s', exc)
    try:
        return pd.to_datetime(value)
    except Exception as exc:
        log_data.debug('home start parse failed: %s', exc)
        return None


def format_row_date(value):
    parsed = _parse_start(value)
    if parsed is not None:
        return parsed.strftime('%Y-%m-%d %a')
    text = str(value or '')
    if 'T' in text:
        return text.split('T', 1)[0]
    return text[:10] if text else ''


def format_row_time(value):
    parsed = _parse_start(value)
    if parsed is not None:
        return parsed.strftime('%H:%M')
    text = str(value or '')
    if 'T' in text:
        return text.split('T', 1)[1][:5]
    return text[:5] if text else ''


def _row_meta_time(record):
    if (
        isinstance(record, dict)
        and str(record.get('status') or '').strip() == 'IN_PROGRESS'
        and record.get('liveClock')
    ):
        return record['liveClock']
    start = record.get('startTimeLocal') if isinstance(record, dict) else None
    return format_row_time(start)


def _apply_live_clocks(records, show, game_type, league, team=None, refresh=True):
    rows = list(records or [])
    dict_rows = [row for row in rows if isinstance(row, dict)]
    org = _organization_for_home_league(league)
    forget_finished(org, dict_rows)
    visible = _by_start([
        row for row in filter_schedule_records(
            candidates_for_team(dict_rows, team), show, game_type,
        )
        if str(row.get('status') or '').strip() == 'IN_PROGRESS' and row.get('fixtureId')
    ])
    if refresh:
        refresh_summaries(org, visible)
    for row in dict_rows:
        if str(row.get('status') or '').strip() != 'IN_PROGRESS':
            row.pop('liveClock', None)
            continue
        label = recall(org, row.get('fixtureId'))
        if label:
            row['liveClock'] = label
        else:
            row.pop('liveClock', None)
    return rows


def _score_text(value):
    plain = _plain(value)
    if plain is None:
        return '—'
    text = str(plain).strip()
    if not text or text.lower() in ('nan', 'none'):
        return '—'
    return text


def schedule_records(df, league=LEAGUE_PLG):
    records = []
    for row in df.to_dict('records'):
        status = _plain(_status_value(row)) or ''
        start = _plain(_start_value(row))
        start_utc = _plain(row.get('startTimeUTC'))
        home_score = _plain(row.get('teamScoreHome'))
        away_score = _plain(row.get('teamScoreAway'))
        clickable = bool(score_is_clickable(status))
        records.append({
            'league': league,
            'fixtureId': str(_plain(row.get('fixtureId')) or ''),
            'status': str(status).strip(),
            'fixtureType': str(_plain(_fixture_type_value(row)) or ''),
            'venue': _plain(row.get('Venue')) or '',
            'homeTeam': _plain(row.get('Home Team')) or '',
            'awayTeam': _plain(row.get('Away Team')) or '',
            'score': format_score_display(status, home_score, away_score),
            'startTimeLocal': '' if start is None else str(start),
            'startTimeUTC': '' if start_utc is None else str(start_utc),
            'homeScore': home_score,
            'awayScore': away_score,
            'statusBucket': status_bucket(status),
            'scoreClickable': clickable,
            'teamIdHome': _entity_id(row.get('teamIdHome')),
            'teamIdAway': _entity_id(row.get('teamIdAway')),
        })
    records.sort(key=lambda item: _parse_start(item['startTimeLocal']) or pd.Timestamp.max)
    return records


def _entity_id(value):
    plain = _plain(value)
    if plain is None:
        return ''
    text = str(plain).strip()
    if not text or text.lower() in ('nan', 'none'):
        return ''
    return text


def _named_side(record, id_key, name_key):
    entity_id = _entity_id(record.get(id_key) if isinstance(record, dict) else None)
    name = str((record or {}).get(name_key) or '').strip() if isinstance(record, dict) else ''
    if not entity_id or not name or name == TEAM_TBD:
        return None
    return entity_id, name


def team_menu(records):
    """Named clubs on the rows this page passes. Home passes the whole season."""
    def name_of(record, side):
        if side == 'home':
            return _named_side(record, 'teamIdHome', 'homeTeam')
        return _named_side(record, 'teamIdAway', 'awayTeam')

    return named_side_options(records, name_of, TEAM_ALL_LABEL, TEAM_ALL)


def coerce_team(records, team):
    team = _stored_team(team)
    _options, visible = team_menu(records)
    if not visible or team == TEAM_ALL:
        return TEAM_ALL
    ids = {
        option['value'] for option in _options if option['value'] != TEAM_ALL
    }
    if team in ids:
        return team
    return TEAM_ALL


def candidates_for_team(records, team):
    rows = [row for row in records or [] if isinstance(row, dict)]
    team = _stored_team(team)
    if team == TEAM_ALL:
        return rows
    return [
        row for row in rows
        if row.get('teamIdHome') == team or row.get('teamIdAway') == team
    ]


def game_type_for_show(records, show, game_type, team):
    return game_type_after_show_change(
        candidates_for_team(records, team), show, game_type,
    )


def _stage(record):
    value = _fixture_type_value(record)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _is_if_needed(record):
    return str(_status_value(record) or '').strip() == 'IF_NEEDED'


def _bucket(record):
    return status_bucket(_status_value(record))


def _by_start(records):
    return sorted(
        records,
        key=lambda record: (
            _parse_start(record.get('startTimeLocal')) is None,
            _parse_start(record.get('startTimeLocal')) or pd.Timestamp.max,
        ),
    )


def _earliest(records):
    ordered = _by_start(records)
    dated = [
        record for record in ordered
        if _parse_start(record.get('startTimeLocal')) is not None
    ]
    pool = dated or ordered
    return pool[0] if pool else None


def _latest(records):
    ordered = _by_start(records)
    dated = [
        record for record in ordered
        if _parse_start(record.get('startTimeLocal')) is not None
    ]
    pool = dated or ordered
    return pool[-1] if pool else None


def _matching(records, predicate):
    return [record for record in records or [] if predicate(record)]


def entry_home_view(records):
    records = list(records or [])
    live = _matching(records, lambda record: _bucket(record) == 'live')
    real = _matching(
        records,
        lambda record: _bucket(record) == 'unplayed' and not _is_if_needed(record),
    )
    if live:
        return SHOW_UPCOMING, _stage(_earliest(live))
    if real:
        return SHOW_UPCOMING, _stage(_earliest(real))
    finished = _matching(records, lambda record: _bucket(record) == 'finished')
    if finished:
        return SHOW_RESULTS, _stage(_latest(finished))
    needed = _matching(records, _is_if_needed)
    if needed:
        return SHOW_UPCOMING, _stage(_earliest(needed))
    if records:
        return SHOW_UPCOMING, _stage(_earliest(records))
    return SHOW_UPCOMING, None


def _in_show(record, show):
    bucket = _bucket(record)
    if show == SHOW_UPCOMING:
        return bucket in ('live', 'unplayed')
    if show == SHOW_RESULTS:
        return bucket == 'finished'
    return True


def stage_has_games(records, show, game_type):
    stage = _stage({'fixtureType': game_type})
    if not stage:
        return False
    return any(
        _stage(record) == stage and _in_show(record, show)
        for record in records or []
    )


def default_stage_for_show(records, show):
    records = list(records or [])
    if show == SHOW_RESULTS:
        finished = _matching(records, lambda record: _bucket(record) == 'finished')
        return _stage(_latest(finished)) if finished else None
    if show == SHOW_ALL:
        _picked_show, stage = entry_home_view(records)
        if stage and stage_has_games(records, SHOW_ALL, stage):
            return stage
        return None
    live = _matching(records, lambda record: _bucket(record) == 'live')
    if live:
        return _stage(_earliest(live))
    real = _matching(
        records,
        lambda record: _bucket(record) == 'unplayed' and not _is_if_needed(record),
    )
    if real:
        return _stage(_earliest(real))
    needed = _matching(records, _is_if_needed)
    if needed:
        return _stage(_earliest(needed))
    return None


def game_type_after_show_change(records, show, game_type):
    records = list(records or [])
    show = show or SHOW_UPCOMING
    if stage_has_games(records, show, game_type):
        return game_type
    fallback = default_stage_for_show(records, show)
    if fallback:
        return fallback
    if show == SHOW_UPCOMING and _matching(
        records, lambda record: _bucket(record) in ('live', 'unplayed'),
    ):
        return None
    if show == SHOW_ALL and records:
        return None
    return game_type


def home_filters_after_default(filters, league, season_id, show, game_type):
    seasons = _season_map(filters)
    if league not in (LEAGUE_PLG, LEAGUE_EASL):
        league = LEAGUE_PLG
    seasons[league] = season_id or seasons.get(league) or default_season_id(league)
    return {
        'show': show,
        'game_type': game_type,
        'team': TEAM_ALL,
        'league': league,
        'seasons': seasons,
        'loaded': True,
    }


def filter_schedule_records(records, show, game_type):
    rows = list(records or [])
    if game_type:
        rows = [row for row in rows if row.get('fixtureType') == game_type]
    if show == SHOW_UPCOMING:
        rows = [
            row for row in rows
            if status_bucket(row.get('status')) in ('live', 'unplayed')
        ]
        rows.sort(key=lambda item: _parse_start(item.get('startTimeLocal')) or pd.Timestamp.max)
    elif show == SHOW_RESULTS:
        rows = [
            row for row in rows
            if status_bucket(row.get('status')) == 'finished'
        ]
        rows.sort(key=lambda item: _parse_start(item.get('startTimeLocal')) or pd.Timestamp.min, reverse=True)
    else:
        rows.sort(key=lambda item: _parse_start(item.get('startTimeLocal')) or pd.Timestamp.min, reverse=True)
    return rows


def grouped_by_date(records):
    groups = []
    index = {}
    for record in records:
        date_key = format_row_date(record.get('startTimeLocal'))
        if date_key not in index:
            index[date_key] = []
            groups.append((date_key, index[date_key]))
        index[date_key].append(record)
    return groups


def _last_update_stamp():
    when = datetime.datetime.now(tz=_TAIPEI)
    return f'Last Update: {when}'


def _last_update_line(text, delayed=False):
    node = last_update_line(text, delayed=delayed)
    children = node if isinstance(node, list) else [node]
    return html.Div(children, id='home-last-update')


def _compact_row(record):
    away_team = record.get('awayTeam') or ''
    home_team = record.get('homeTeam') or ''
    status = record.get('status') or ''
    away_display, home_display = matchup_score_parts(
        status,
        record.get('homeScore'),
        record.get('awayScore'),
    )
    inner = dmc.Stack(
        [
            matchup_line(away_team, home_team, away_display, home_display),
            meta_cluster(
                join_meta(
                    _row_meta_time(record),
                    record.get('venue') or '',
                ),
                status_badge(status, 'xs'),
            ),
        ],
        gap=4,
        px='md',
        py='sm',
        className='home-schedule-row-body',
    )
    fixture_id = record.get('fixtureId') or ''
    if 'scoreClickable' in record:
        clickable = bool(record.get('scoreClickable'))
    else:
        clickable = score_is_clickable(record.get('status'))
    if clickable:
        league = record.get('league') or LEAGUE_PLG
        slug = 'easl' if league == LEAGUE_EASL else 'plg'
        return html.A(
            inner,
            href=f'/game/{slug}/{fixture_id}',
            className='home-schedule-row home-schedule-row-clickable',
            style={'display': 'block', 'textDecoration': 'none', 'color': 'inherit'},
        )
    return dmc.Box(inner, className='home-schedule-row home-schedule-row-static')


def render_schedule_list(records, show, game_type, team=None):
    source = list(records or [])
    if not source:
        body = empty_state(EMPTY_HOME, EMPTY_HOME_NEXT)
    else:
        filtered = filter_schedule_records(
            candidates_for_team(source, team), show, game_type,
        )
        if not filtered:
            next_step = (
                EMPTY_HOME_FILTER_NEXT
                if _stored_team(team) == TEAM_ALL
                else EMPTY_HOME_FILTER_TEAM_NEXT
            )
            body = empty_state(EMPTY_HOME_FILTER, next_step)
        else:
            children = []
            for date_key, group in grouped_by_date(filtered):
                children.append(
                    dmc.Text(
                        date_key,
                        size='xs',
                        fw=700,
                        c='dimmed',
                        px='md',
                        pt='sm',
                        pb=4,
                    )
                )
                children.extend(_compact_row(row) for row in group)
            body = dmc.Stack(children, gap=0)
    return dmc.Paper(
        body,
        withBorder=True,
        radius='md',
        shadow='xs',
        className='braves-card-wrapper home-schedule-list',
        style={'overflow': 'hidden'},
    )


def _season_select_data(league):
    return [
        {'label': label, 'value': season_id}
        for label, season_id in seasons_for(league)
    ]


def _team_select(options, value):
    labels = [item['label'] for item in options] or [TEAM_ALL_LABEL]
    return sized_select('home-team', None, labels, options, value)


def render_home_page(
    records,
    show=SHOW_UPCOMING,
    game_type=None,
    team=None,
    league=LEAGUE_PLG,
    season_id=None,
    failed=False,
    stamp=None,
    delayed=False,
    poll_active=None,
):
    if league not in (LEAGUE_PLG, LEAGUE_EASL):
        league = LEAGUE_PLG
    if not season_id:
        season_id = default_season_id(league)
    rows = [] if failed else list(records or [])
    options = game_type_options(rows)
    selected_type = game_type or None
    team_options, team_visible = team_menu(rows)
    selected_team = coerce_team(rows, team)
    league_control = dmc.SegmentedControl(
        id='home-league',
        data=LEAGUE_OPTIONS,
        value=league,
        radius='md',
        size='xs',
    )
    season_control = dmc.Select(
        id='home-season',
        data=_season_select_data(league),
        value=season_id,
        allowDeselect=False,
        clearable=False,
        searchable=False,
        size='xs',
        radius='md',
        w=132,
        comboboxProps={'withinPortal': True},
    )
    type_control = dmc.SegmentedControl(
        id='home-game-type',
        data=options,
        value=selected_type,
        radius='md',
        size='xs',
    )
    show_control = dmc.SegmentedControl(
        id='home-show',
        data=SHOW_OPTIONS,
        value=show or SHOW_UPCOMING,
        radius='md',
        size='xs',
    )
    if failed:
        stamp = HOME_LAST_UPDATE_PENDING
        delayed = False
        store_data = {'_ui': 'error'}
        list_body = error_alert(ERROR_HOME)
    else:
        if not stamp:
            stamp = _last_update_stamp()
        store_data = rows
        list_body = render_schedule_list(rows, show, game_type, selected_team)
    active = (
        True if failed
        else (should_poll_home(rows) if poll_active is None else bool(poll_active))
    )
    return dmc.Stack(
        [
            dcc.Store(id='home-schedule-store', data=store_data),
            _last_update_line(stamp, delayed=delayed),
            dmc.Stack(
                [
                    filter_pack(
                        'home-filter-pack',
                        [
                            (
                                'league',
                                [
                                    filter_control('', league_control, wrap_id='home-league-wrap'),
                                    filter_control('', season_control, wrap_id='home-season-wrap'),
                                ],
                            ),
                            (
                                'team',
                                [
                                    filter_control(
                                        '',
                                        _team_select(team_options, selected_team),
                                        wrap_id='home-team-wrap',
                                        visible=team_visible,
                                    ),
                                ],
                            ),
                            (
                                'type',
                                [
                                    filter_control(
                                        '',
                                        type_control,
                                        wrap_id='home-game-type-wrap',
                                        visible=len(options) > 1,
                                    ),
                                    filter_control('', show_control),
                                ],
                            ),
                        ],
                    ),
                    html.Div(list_body, id='home-schedule-list'),
                ],
                gap='md',
            ),
        ],
        gap=0,
        **{'data-home-poll-active': '1' if active else '0'},
    )


def _decorate_schedule(df):
    if df is None or df.empty:
        return df
    df = df.copy()
    df['Time'] = df['startTimeLocal']
    df['Status'] = df['status'].astype(str).str.strip()
    df['rawStatus'] = df['Status']
    df['Game Type'] = df['fixtureType']
    df['Score'] = [
        format_score_display(status, home_score, away_score)
        for status, home_score, away_score in zip(
            df['status'], df['teamScoreHome'], df['teamScoreAway'],
        )
    ]
    df['statusBucket'] = df['status'].apply(status_bucket)
    df['scoreClickable'] = df['status'].apply(score_is_clickable)
    for key in ('teamIdHome', 'teamIdAway', 'startTimeUTC'):
        if key not in df.columns:
            df[key] = None
    return df[[
        'Time', 'Status', 'rawStatus', 'Game Type', 'Venue',
        'Home Team', 'Score', 'Away Team', 'fixtureId',
        'statusBucket', 'scoreClickable',
        'startTimeLocal', 'startTimeUTC', 'fixtureType', 'status',
        'teamScoreHome', 'teamScoreAway',
        'teamIdHome', 'teamIdAway',
    ]]


def _organization_for_home_league(league):
    if league == LEAGUE_EASL:
        return SYNERGY_EASL_ORGANIZATION_ID
    return SYNERGY_ORGANIZATION_ID


def df_data(prefetch=True, league=LEAGUE_PLG, season_id=None):
    org = _organization_for_home_league(league)
    default_season = EASL_SEASON_ID if league == LEAGUE_EASL else SYNERGY_SEASON_ID
    resolved_season = season_id or default_season
    timings = {'season_ms': 0.0, 'id_table_ms': 0.0}

    def _fetch_season():
        t0 = time.monotonic()
        res = Parser.parse_season_game_list_df(
            org, resolved_season, allow_stale=True, wait_timeout=25.0,
        )
        timings['season_ms'] = (time.monotonic() - t0) * 1000.0
        return res

    def _fetch_ids():
        t0 = time.monotonic()
        res = Parser.parse_id_tables(org, allow_stale=True, wait_timeout=25.0)
        timings['id_table_ms'] = (time.monotonic() - t0) * 1000.0
        return res

    if cached_id_table(org) is None:
        game_list_df, id_table = run_wave([_fetch_season, _fetch_ids])
    else:
        game_list_df = _fetch_season()
        id_table = _fetch_ids()

    if prefetch:
        try:
            from synergy_inbounder.runtime_cache import prefetch_latest_games
            prefetch_latest_games(
                game_list_df,
                max_games=2,
                organization_id=org,
                season_id=resolved_season,
                league=league,
                defer_seconds=2.0,
            )
        except Exception:
            log_unexpected.exception('home prefetch failed to start')

    df = game_list_df.copy()
    if df.empty:
        for col in ('Venue', 'Home Team', 'Away Team'):
            df[col] = pd.Series(dtype=object)
        out = _decorate_schedule(df)
    else:
        df['Venue'] = df['venueId'].map(lambda v: display_name(id_table, v))
        df['Home Team'] = df['teamIdHome'].map(lambda v: display_name(id_table, v))
        df['Away Team'] = df['teamIdAway'].map(lambda v: display_name(id_table, v))
        out = _decorate_schedule(df)
    if isinstance(out, pd.DataFrame):
        out.attrs['timings'] = timings
    return out
