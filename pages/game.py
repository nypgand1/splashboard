import datetime
import hashlib
import io
import json
import os
import threading
import time

from dash import ALL, ctx, dcc, html, Input, Output, State, callback, register_page, clientside_callback, no_update
import dash_mantine_components as dmc
import pandas as pd

from auth.config import load_config
from auth.current import get as current_principal
from inbound.cache.catalog_cache import cached_fixture_match, cached_id_table
from inbound.cache.wall_clock import elapsed_since, wall_now
from poll_log import set_poll_response_meta
from synergy_inbounder.communicator import LiveBudgetWait, SynergyAuthError, is_valid_fixture_id
from synergy_inbounder.live_budget import BUDGET
from synergy_inbounder.logs import auth as log_auth
from synergy_inbounder.logs import build as log_build
from synergy_inbounder.logs import data as log_data
from synergy_inbounder.logs import payload as log_payload
from synergy_inbounder.logs import unexpected as log_unexpected

_BUILD_TIMINGS = threading.local()
from synergy_inbounder.live_clock import probe_pregame_started, scoreboard_from_pbp_frame
from synergy_inbounder.names import display_name
from synergy_inbounder.settings import (
    SYNERGY_EASL_ORGANIZATION_ID,
    organization_for_league,
    season_ids_for_organization,
)
from synergy_inbounder.parser import Parser
from synergy_inbounder.frame_store import mark_stale
from synergy_inbounder.publisher import (
    PREGAME_CADENCE_SECONDS,
    READER_WAIT_MS,
    READER_WAIT_STEPS_MS,
    game_pending,
    note_game,
    peek_game,
    register_game_builder,
)
from synergy_inbounder.runtime_cache import (
    LIVE_CADENCE_SECONDS,
    cached_regulation_minutes,
    forget_finished_report,
    get_cached_report,
    lookup_game_status,
    report_generation,
    report_refresh_state,
    warmup_game_report,
)


def _open_report(*args, **kwargs):
    """Game page reads and pins the open fixture frame."""
    kwargs['pin'] = 'open'
    return get_cached_report(*args, **kwargs)
from synergy_inbounder.game_status import (
    is_finished_status,
    is_live_play_status,
    is_pre_tipoff_status,
    normalize_status,
    status_bucket,
)
from synergy_reporter.column_winners import winning_indexes
from synergy_reporter.report_components import (
    apply_page_cmd,
    lineup_tables_for_size,
    read_split_frame,
    render_report_workspace,
)
from synergy_reporter.report_layout import (
    default_layout,
    report_tab_is_visible,
)
from synergy_reporter.rotation import (
    build_rotation_figure,
    format_run_label,
    live_playhead_t,
    report_rotation_figure,
)
from synergy_reporter.matchups import matchup_grid_records
from synergy_reporter.team_order import (
    order_named_items,
    order_team_frame,
    section_dot,
    side_names,
    team_stripe,
)
from synergy_reporter.shot_chart import (
    COURT_IMAGE_STYLE,
    court_data_uri,
    court_zones,
    period_chips as shot_period_chips,
    player_options,
    report_shot_chart_payload,
)
from ui_kit import (
    EMPTY_GAME,
    EMPTY_GAME_LIVE,
    EMPTY_GAME_LIVE_NEXT,
    EMPTY_GAME_NEXT,
    EMPTY_MATCHUPS,
    ERROR_GAME,
    REFRESH_DELAYED,
    empty_state,
    error_alert,
    filter_control,
    game_banner,
    icon,
    loading_skeleton,
    shot_chart_paper,
    shot_court_column,
)
from ui.game_tabs.box_score import (
    BS_SYNC_KEYS,
    _BS_BAR,
    _BS_HIDE,
    _BS_SHOW,
    _bs_blank,
    _bs_frames,
    _bs_player_outputs,
    _bs_shell,
    _box_score_wrap,
    _format_metric,
    _player_grid_options,
    _player_model,
    _row_id_records,
    _table_children,
    box_score_screen,
    box_score_sync_values,
    period_bar_state,
    render_bs_children,
    render_bs_sections,
    resolve_bs_period,
)
from ui.game_tabs.common import (
    _empty_view,
    _error_store,
    _error_view,
    _is_live_info,
    _last_update_span,
    _pane,
    _pbp_frame,
    _pbp_split_text,
    safe_loads,
)
from ui.game_tabs.lineup_matchups import (
    _lineup_controls,
    _lineup_wrap,
    _matchup_wrap,
    matchup_team_value,
    render_lineup_children,
)
from ui.game_tabs.pbp_report import (
    _report_org,
    _report_rotation_figure_json,
    _report_shot_chart_json,
    render_pbp_children,
    render_report_children,
)
from ui.game_tabs.pregame import (
    build_pregame_roster_payload,
    pregame_roster_skeleton,
    render_pregame_roster_view,
)
from ui.game_tabs.rotation import (
    DEFAULT_ROTATION_VIEW,
    ROTATION_GRAPH_CONFIG,
    _render_run_buttons,
    _rotation_chip,
    _rotation_controls,
    _rotation_figure_from_view,
    _rotation_graph_paper,
    _rotation_view,
    _rotation_wrap,
    apply_rotation_view_event,
    render_rotation_children,
    resolve_rotation_playhead,
)
from ui.game_tabs.shot_chart import (
    _court_image,
    _shot_chart_court,
    _shot_chart_wrap,
    resolve_shot_chart_filters,
    shot_chart_outputs,
    shot_chart_panel,
    shot_chart_period_state,
    shot_chart_player_state,
)
from ui.tables.ag_grid import (
    DESC_FIRST_SORT,
    LINEUP_COL_SIZES,
    _DESC_SORT_FIELDS,
    _LINEUP_FIT_EVENTS,
    _LINEUP_POST_SORT,
    _PLAYER_NAME_COMPARATOR,
    _ag_grid_from_df,
    _append_def_class,
    _apply_click_sort,
    _apply_click_sort_columns,
    _apply_lineup_pair_columns,
    _apply_matchup_pair_columns,
    _build_stats_column_defs,
    _display_cell,
    _lineup_col_size,
    _lineup_pair_comparator,
    _lineup_pair_records,
    _lineup_visible_columns,
    _lock_column_move,
    _mark_ag_group_edges,
    _matchup_column_defs,
    _matchup_grid,
    _numeric_rank_js,
    _stamp_designed_widths,
)
from ui.tables.stat_cards import (
    boundary_columns as _boundary_columns,
    dmc_table_from_df as _dmc_table_from_df,
    parse_numeric_stat as _parse_numeric_stat,
    stat_header_label as _stat_header,
    stat_th as _th,
)

register_page(
    __name__,
    name='Splashboard TFB | Game',
    top_nav=True,
    path_template='/game/<league>/<game_id>'
)


def layout(game_id=None, league='plg'):
    return html.Div([
        html.Div([
            html.Span(id='game_league', children=league, hidden=True),
            html.Span(id='game_id', children=game_id, hidden=True),
        ]),
        
        # Game Info Banner Card (visible across all tabs)
        html.Div(id='game-info-banner-wrap'),

        html.Div(
            id='game-poll-status',
            className='poll-status-slot no-print',
            role='status',
            **{'aria-live': 'polite'},
        ),

        # Pre-tipoff Minimal Roster view (visible only while pre-tipoff)
        html.Div(id='wrap-pregame', children=pregame_roster_skeleton(), style={'display': 'none'}),

        html.Div(
            [
                dmc.Tabs(
                    [
                        dmc.TabsList(
                            [
                                dmc.TabsTab("Box Score", value="tab-bs", leftSection=icon("tabler:table", width=14)),
                                dmc.TabsTab("Rotation", value="tab-rotation", leftSection=icon("tabler:chart-bar", width=14)),
                                dmc.TabsTab("Shot Chart", value="tab-shot-chart", leftSection=icon("tabler:ball-basketball", width=14)),
                                dmc.TabsTab("Lineup Stats", value="tab-lineup", leftSection=icon("tabler:users", width=14)),
                                dmc.TabsTab("Matchups", value="tab-matchups", leftSection=icon("tabler:users-group", width=14)),
                                dmc.TabsTab("Play-By-Play", value="tab-pbp", leftSection=icon("tabler:list-numbers", width=14)),
                                dmc.TabsTab(
                                    "Report",
                                    value="tab-report",
                                    id="report-tab",
                                    leftSection=icon("tabler:file-text", width=14),
                                    style={"display": "none"},
                                ),
                            ],
                        )
                    ],
                    id="tabs",
                    value="tab-bs",
                    variant="default",
                    className="braves-clean-tabs",
                    style={
                        "margin": "0 0 16px 0",
                        "padding": "0",
                        "borderBottom": "none",
                    }
                ),
                _box_score_wrap(),
                _rotation_wrap(hidden=True),
                _shot_chart_wrap(hidden=True),
                _pane('wrap-pbp', 'pane-pbp', 'table', hidden=True),
                _lineup_wrap(hidden=True),
                _matchup_wrap(hidden=True),
                _pane('wrap-report', 'pane-report', 'table', hidden=True),
                html.Div(id='pbp_table', style={'display': 'block'}),
            ],
            id='game-tabs-shell',
            style={'display': 'block'},
        ),
        dcc.Store(id='game-poll-active-sync'),
        
        # Background Stores & Intervals
        dcc.Interval(
            id='interval-component',
            interval=READER_WAIT_STEPS_MS[0],
            n_intervals=0
        ),
        dcc.Store(id='bs_store'),
        dcc.Store(id='bs-period', data='all'),
        dcc.Store(id='bs-player-columns'),
        dcc.Store(id='bs-view-reset'),
        dcc.Store(id='pbp_store'),
        dcc.Store(id='lineup_store'),
        dcc.Store(id='lineup-show-opp-sync'),
        dcc.Store(id='matchup_store'),
        dcc.Store(id='rotation_store'),
        dcc.Store(id='rotation-click-t'),
        html.Button(id='rotation-click-fire', n_clicks=0, style={'display': 'none'}),
        dcc.Store(id='rotation_view_store', data={
            't': None,
            'show_dnp': False,
            'follow_live': True,
            'saw_live': False,
            'finished_reset': False,
        }),
        dcc.Store(id='match_info_store'),
        dcc.Store(id='report-pane-ready', data=''),
        dcc.Store(id='game-drawer-hashes', data={}),
    ])



def _organization(league):
    return organization_for_league(league)


def _triggered_id():
    try:
        return ctx.triggered_id
    except Exception as exc:
        log_data.debug('triggered id unavailable: %s', exc)
        return None


def _is_game_load(n_intervals, triggered):
    """A load is a game or league change, or the callback before the interval ticks."""
    if triggered in ('game_id', 'game_league'):
        return True
    return not isinstance(n_intervals, int) or n_intervals == 0


def _fixture_status(game_id, org):
    return lookup_game_status(game_id, org)


def _report_slot(report, name):
    """Return ``(present, value)`` for a real attribute. Misses Mock children."""
    try:
        data = object.__getattribute__(report, '__dict__')
    except Exception:
        return False, None
    if not isinstance(data, dict) or name not in data:
        return False, None
    return True, data[name]


def _store_slot(report, name, value):
    try:
        data = object.__getattribute__(report, '__dict__')
    except Exception as exc:
        log_data.debug('report memo skipped: %s', exc)
        return
    if isinstance(data, dict):
        data[name] = value


def _memo_unlocked(report, name, builder):
    present, cached = _report_slot(report, name)
    if present and cached is not None:
        return cached
    value = builder()
    _store_slot(report, name, value)
    return value


def _memo_on_report(report, name, builder):
    """Return a cached raw payload. A second caller waits out the first build."""
    present, lock = _report_slot(report, '_derive_lock')
    if present and lock is not None:
        with lock:
            return _memo_unlocked(report, name, builder)
    return _memo_unlocked(report, name, builder)


def _box_dict(report, game_id):
    _, cached = _report_slot(report, '_box_dict')
    if isinstance(cached, dict) and cached.get('game_id') == game_id:
        return cached

    def build():
        return {
            'game_id': game_id,
            'qt_pts_df': report.get_period_team_pts_df().to_json(date_format='iso', orient='split'),
            'qt_foul_df': report.get_period_team_fouls_df().to_json(date_format='iso', orient='split'),
            'qt_tout_df': report.get_period_team_timeout_df().to_json(date_format='iso', orient='split'),
            't_adv_df': report.get_team_advance_stats_df().to_json(date_format='iso', orient='split'),
            'adv_df': report.get_team_advanced_df().to_json(date_format='iso', orient='split'),
            't_df': report.get_team_stats_df().to_json(date_format='iso', orient='split'),
            'k_df': report.get_team_key_stats_df().to_json(date_format='iso', orient='split'),
            'p_df_dict': report.get_player_stats_json_dict(),
            'p_summary_dict': report.get_player_box_score_summary_json_dict(),
            'period_chips': report.box_score_period_chips() if hasattr(report, 'box_score_period_chips') else [],
            'slices': report.box_score_slice_json() if hasattr(report, 'box_score_slice_json') else {},
        }

    value = _memo_on_report(report, '_box_dict', build)
    if isinstance(value, dict) and value.get('game_id') != game_id:
        return build()
    return value


def _box_payload(report, game_id):
    return json.dumps(_box_dict(report, game_id))


def _pbp_split_json(report):
    def build():
        return report.get_play_by_play_df().to_json(date_format='iso', orient='split')
    return _memo_on_report(report, '_pbp_split_json', build)


def _lineup_dict(report):
    return _memo_on_report(
        report,
        '_lineup_store_dict',
        lambda: report.get_all_lineup_stats_json_dict(sizes=(5,)),
    )


def _lineup_payload(report):
    return json.dumps(_lineup_dict(report))


def _matchup_dict(report, info):
    if not info.get('home_team_id') or not info.get('away_team_id'):
        return {}
    key = (str(info.get('home_team_id')), str(info.get('away_team_id')))
    _, cached = _report_slot(report, '_matchup_store_dict')
    _, cached_key = _report_slot(report, '_matchup_store_key')
    if cached is not None and cached_key == key:
        return cached
    data = report.get_matchup_payload(
        home_team_id=info.get('home_team_id'),
        away_team_id=info.get('away_team_id'),
    )
    _store_slot(report, '_matchup_store_dict', data)
    _store_slot(report, '_matchup_store_key', key)
    return data


def _matchup_payload(report, info):
    return json.dumps(_matchup_dict(report, info))


def _rotation_dict(report, info):
    live = is_live_play_status(info.get('status'))
    season_id = info.get('season_id')
    key = (
        str(info.get('home_team_id')),
        str(info.get('away_team_id')),
        bool(live),
        str(season_id or ''),
    )
    _, cached = _report_slot(report, '_rotation_store_dict')
    _, cached_key = _report_slot(report, '_rotation_store_key')
    if cached is not None and cached_key == key:
        return cached
    data = report.get_rotation_payload(
        home_team_id=info.get('home_team_id'),
        away_team_id=info.get('away_team_id'),
        live=live,
        season_id=season_id,
    )
    _store_slot(report, '_rotation_store_dict', data)
    _store_slot(report, '_rotation_store_key', key)
    return data


def _rotation_payload(report, info):
    return json.dumps(_rotation_dict(report, info))


def _info_from_row(org, row, id_table, season_id=None):
    dt_str = str(row['startTimeLocal'])
    try:
        dt = pd.to_datetime(dt_str)
        date_display = dt.strftime('%Y-%m-%d')
        time_display = dt.strftime('%H:%M')
    except Exception as exc:
        log_data.debug('fixture start time parse failed: %s', exc)
        date_display = dt_str
        time_display = ''
    home_id = row.get('teamIdHome')
    away_id = row.get('teamIdAway')
    season_raw = row.get('seasonId') if season_id is None else season_id
    try:
        season_missing = season_raw is None or pd.isna(season_raw)
    except (TypeError, ValueError):
        season_missing = False
    utc_raw = row.get('startTimeUTC')
    try:
        utc_missing = utc_raw is None or pd.isna(utc_raw)
    except (TypeError, ValueError):
        utc_missing = False
    names = id_table if isinstance(id_table, dict) else {}
    info = {
        'date': date_display,
        'time': time_display,
        'start_time_local': dt_str,
        'start_time_utc': '' if utc_missing else str(utc_raw),
        'venue': display_name(names, row.get('venueId')),
        'home_team': display_name(names, home_id),
        'away_team': display_name(names, away_id),
        'home_team_id': None if pd.isna(home_id) else str(home_id),
        'away_team_id': None if pd.isna(away_id) else str(away_id),
        'home_score': str(row.get('teamScoreHome', '')),
        'away_score': str(row.get('teamScoreAway', '')),
        'status': str(row.get('status', '')).strip(),
        'organization_id': org,
        'season_id': None if season_missing else str(season_raw),
    }
    info['poll_active'] = _is_poll_active_info(info)
    return info


def _paint_info(match_info, game_id, league):
    """RAM-only fixture name resolution for paints; callbacks never scan schedules."""
    info = match_info if isinstance(match_info, dict) else safe_loads(match_info)
    if not isinstance(info, dict):
        info = {}
    ready = (
        info.get('home_team') and info.get('away_team')
        and info.get('home_team_id') and info.get('away_team_id')
        and info.get('organization_id')
    )
    if ready or not game_id or info.get('_ui') in ('error', 'waiting') or not is_valid_fixture_id(game_id):
        return info
    org = info.get('organization_id') or _organization(league)
    if not org:
        return info
    fresh = None
    try:
        snap = peek_game(org, game_id)
        snap_info = safe_loads((snap or {}).get('stores', {}).get('info'))
        if (
            isinstance(snap_info, dict)
            and snap_info.get('_ui') not in ('error', 'waiting')
            and (snap_info.get('home_team') or snap_info.get('home_team_id'))
        ):
            fresh = snap_info
        else:
            season_id, row = cached_fixture_match(org, game_id)
            if row is not None:
                fresh = _info_from_row(org, row, cached_id_table(org) or {}, season_id=season_id)
    except Exception as exc:
        log_data.debug('fixture names unavailable: %s', exc)
        return info
    if not isinstance(fresh, dict):
        return info
    merged = dict(fresh)
    for key, value in info.items():
        if value not in (None, ''):
            merged[key] = value
    return merged


def _info_dict(org, game_id):
    row = Parser.find_game_row(org, game_id, season_ids_for_organization(org))
    if row is None:
        return None
    id_table = Parser.parse_id_tables(org)
    return _info_from_row(org, row, id_table, season_id=row.get('seasonId'))


def _success_text(previous):
    """Return the previous store text when it is a painted success."""
    if previous is None:
        return None
    kept = safe_loads(previous)
    if not isinstance(kept, dict) or kept.get('_ui') in ('error', 'waiting'):
        return None
    useful = (
        kept.get('status')
        or kept.get('qt_pts_df')
        or kept.get('columns')
        or kept.get('frame')
        or kept.get('pairs')
        or kept.get('teams')
        or kept.get('generation')
        or any(str(key).isdigit() for key in kept)
    )
    if not useful:
        return None
    return previous if isinstance(previous, str) else json.dumps(kept)


def _keep_previous(previous, game_id=None):
    kept = _success_text(previous)
    if kept is not None:
        return kept
    return _error_store(game_id=game_id)


def _waiting_store(game_id=None):
    payload = {'_ui': 'waiting'}
    if game_id is not None:
        payload['game_id'] = game_id
    return json.dumps(payload)


def _keep_or_wait(previous, game_id=None):
    kept = _success_text(previous)
    if kept is not None:
        return kept
    return _waiting_store(game_id)


def _already_painted(previous, generation, game_id, org):
    if not generation:
        return False
    prev = safe_loads(previous)
    if prev.get('game_id') and str(prev.get('game_id')) != str(game_id):
        return False
    if prev.get('_ui') in ('error', 'waiting') or prev.get('generation') != generation:
        return False
    state = report_refresh_state(game_id, org)
    if state.get('delayed') and prev.get('delay_seen') != state.get('label'):
        return False
    return True


def _frame_text(payload):
    """A play-by-play split string wrapped so generation can stamp it once."""
    if isinstance(payload, dict) and set(payload) == {'frame'} and isinstance(payload.get('frame'), str):
        return payload['frame']
    return None


def _with_generation(payload, generation, game_id, org):
    frame = _frame_text(payload)
    if not generation:
        if frame is not None:
            return frame
        if isinstance(payload, str):
            return payload
        return json.dumps(payload)
    state = report_refresh_state(game_id, org)
    delay = state.get('label') if state.get('delayed') else None
    if frame is not None:
        wrapped = {
            'generation': generation,
            'game_id': game_id,
            'frame': frame,
        }
        if delay:
            wrapped['delay_seen'] = delay
        return json.dumps(wrapped)
    if isinstance(payload, str):
        data = safe_loads(payload)
        if isinstance(data, dict) and 'columns' in data and 'data' in data:
            wrapped = {
                'generation': generation,
                'game_id': game_id,
                'frame': payload,
            }
            if delay:
                wrapped['delay_seen'] = delay
            return json.dumps(wrapped)
        if not isinstance(data, dict):
            return payload
    elif isinstance(payload, dict):
        data = dict(payload)
    else:
        return payload
    data['generation'] = generation
    data['game_id'] = game_id
    if delay:
        data['delay_seen'] = delay
    else:
        data.pop('delay_seen', None)
    return json.dumps(data)


def _stale(game_id, org, generation):
    if not generation:
        return False
    return report_generation(game_id, org) != generation


def _banner_time_and_scores(info):
    status = str(info.get('status') or '').strip()
    tip = info.get('time') or ''
    if status == 'IN_PROGRESS':
        if not info.get('banner_ready'):
            return tip, None, None
        clock = info.get('banner_clock')
        return clock or tip, info.get('banner_home_score'), info.get('banner_away_score')
    if is_live_play_status(status):
        return tip, None, None
    return tip, info.get('home_score'), info.get('away_score')


def update_bs_store(n, game_id, league='plg', previous=None, *, _status=None):
    if not game_id:
        return json.dumps({})
    org = _organization(league)
    if org is None:
        return _error_store(game_id=game_id)
    if _status is not None:
        status = _status
    else:
        try:
            status = _fixture_status(game_id, org)
        except SynergyAuthError:
            log_auth.exception('box score status failed game=%s', game_id)
            return _error_store(game_id=game_id)
        except Exception:
            log_unexpected.exception('box score status failed game=%s', game_id)
            return _keep_previous(previous, game_id)
    if not is_live_play_status(status):
        return no_update
    try:
        report = _open_report(game_id, org)
    except LiveBudgetWait:
        return _keep_or_wait(previous, game_id)
    except SynergyAuthError:
        return _error_store(game_id=game_id)
    except Exception:
        return _keep_previous(previous, game_id)
    generation = report_generation(game_id, org)
    if getattr(report, 'stats_failed', False):
        if _stale(game_id, org, generation):
            return no_update
        kept = safe_loads(previous)
        if kept.get('qt_pts_df') and kept.get('_ui') != 'error':
            if kept.get('stats_delayed') and kept.get('generation') == generation:
                return no_update
            if _stale(game_id, org, generation):
                return no_update
            kept['stats_delayed'] = True
            kept['generation'] = generation
            return json.dumps(kept)
        return _error_store(game_id=game_id)
    if _already_painted(previous, generation, game_id, org):
        return no_update
    if _stale(game_id, org, generation):
        return no_update
    try:
        payload = _box_dict(report, game_id)
    except Exception:
        log_payload.exception('box score payload failed game=%s', game_id)
        return _keep_previous(previous, game_id)
    if _stale(game_id, org, generation):
        return no_update
    return _with_generation(payload, generation, game_id, org)

def update_match_info_store(n, game_id, league='plg', previous=None, *, _info=None):
    if not game_id:
        return json.dumps({})
    org = _organization(league)
    if org is None:
        return _error_store(game_id=game_id)
    if _info is not None:
        info = dict(_info) if isinstance(_info, dict) else _info
    else:
        try:
            info = _info_dict(org, game_id)
        except SynergyAuthError:
            log_auth.exception('match info failed game=%s', game_id)
            return _error_store(game_id=game_id)
        except Exception:
            log_unexpected.exception('match info failed game=%s', game_id)
            return _keep_previous(previous, game_id)
    if not info:
        return json.dumps({})
    if not is_live_play_status(info.get('status')):
        return no_update
    info['poll_active'] = _is_poll_active_info(info)
    if info.get('status') != 'IN_PROGRESS':
        if safe_loads(previous) == info:
            return no_update
        return json.dumps(info, ensure_ascii=False)
    try:
        report = _open_report(game_id, org)
    except LiveBudgetWait:
        kept = _success_text(previous)
        return kept if kept is not None else json.dumps(info, ensure_ascii=False)
    except SynergyAuthError:
        return _error_store(game_id=game_id)
    except Exception:
        kept = _success_text(previous)
        return kept if kept is not None else json.dumps(info, ensure_ascii=False)
    generation = report_generation(game_id, org)
    previous_info = safe_loads(previous)
    if (
        generation
        and previous_info.get('banner_generation') == generation
        and previous_info.get('status') == info.get('status')
    ):
        return no_update
    frame = getattr(report, 'playbyplay_df', None)
    clock, home_score, away_score = scoreboard_from_pbp_frame(
        frame, info.get('home_team_id'), info.get('away_team_id'),
    )
    info['banner_ready'] = True
    info['banner_clock'] = clock
    info['banner_home_score'] = home_score
    info['banner_away_score'] = away_score
    info['banner_generation'] = generation
    if _stale(game_id, org, generation):
        return no_update
    return json.dumps(info, ensure_ascii=False)

@callback(
    Output('game-info-banner-wrap', 'children'),
    Input('match_info_store', 'data'),
    prevent_initial_call=True,
)
def render_game_info_banner(match_info_store):
    info = safe_loads(match_info_store)
    if not info or info.get('_ui') == 'error':
        return html.Div()
    time_display, home_score, away_score = _banner_time_and_scores(info)
    return game_banner(
        home_team=info.get('home_team') or 'Home',
        away_team=info.get('away_team') or 'Away',
        home_score=home_score,
        away_score=away_score,
        status=info.get('status') or '',
        date=info.get('date') or '',
        time=time_display,
        venue=info.get('venue') or '',
    )

def _is_poll_active_info(info):
    if not info or info.get('_ui') == 'error':
        return True
    status = normalize_status(info.get('status')).upper()
    if not status:
        return True
    if status == 'CONFIRMED':
        return False
    return is_live_play_status(status) or status == 'FINISHED'


@callback(
    Output('interval-component', 'disabled'),
    Input('match_info_store', 'data'),
    prevent_initial_call=True,
)
def set_interval_disabled(match_info_store):
    """Keep polling on for live-play and unconfirmed FINISHED; stop on CONFIRMED/unplayed/void."""
    return not _is_poll_active_info(safe_loads(match_info_store))


@callback(
    Output('wrap-pregame', 'children'),
    Input('match_info_store', 'data'),
    prevent_initial_call=True,
)
def render_pregame_pane(match_info_store):
    info = safe_loads(match_info_store)
    if not info or info.get('_ui') == 'error' or not info.get('pregame'):
        return no_update
    return render_pregame_roster_view(info.get('roster'), info)


clientside_callback(
    """
    function(match_info_store) {
        var info = {};
        if (typeof match_info_store === 'string' && match_info_store) {
            try { info = JSON.parse(match_info_store) || {}; } catch (_err) { info = {}; }
        } else if (match_info_store && typeof match_info_store === 'object') {
            info = match_info_store;
        }
        var active = typeof info.poll_active === 'boolean'
            ? info.poll_active
            : (!info.status || info._ui === 'error');
        if (document.body) {
            document.body.setAttribute('data-game-poll-active', active ? '1' : '0');
        }
        var pregame = Boolean(info.pregame && info._ui !== 'error');
        return [
            pregame ? {display: 'none'} : {display: 'block'},
            pregame ? {display: 'block'} : {display: 'none'},
            active
        ];
    }
    """,
    Output('game-tabs-shell', 'style'),
    Output('wrap-pregame', 'style'),
    Output('game-poll-active-sync', 'data'),
    Input('match_info_store', 'data'),
)


def _auth_storage_active():
    cfg = load_config()
    return bool(cfg.fly or cfg.db_path)


def _viewer_role():
    """Role of the request principal. ``AuthGate`` re-reads it from SQLite per request.

    With auth storage configured (Fly or ``AUTH_DB_PATH``) a missing principal
    fails closed. Only the storage-less local run treats it as ``admin``.
    """
    user = current_principal()
    if user is None:
        return None if _auth_storage_active() else 'admin'
    return getattr(user, 'role', None)


def _report_allowed(match_info_store):
    if _viewer_role() != 'admin':
        return False
    return is_finished_status(safe_loads(match_info_store).get('status'))


@callback(
    Output('report-tab', 'style'),
    Output('tabs', 'value'),
    Input('match_info_store', 'data'),
    State('tabs', 'value'),
    prevent_initial_call=True,
)
def toggle_report_tab(match_info_store, active_tab):
    info = safe_loads(match_info_store)
    visible = report_tab_is_visible(info.get('status'), role=_viewer_role())
    style = {} if visible else {'display': 'none'}
    if (not visible) and active_tab == 'tab-report':
        return style, 'tab-bs'
    return style, no_update

def _live_report(game_id, org, status=None):
    """Return ``(report, generation)`` while the fixture is still live."""
    if status is None:
        status = _fixture_status(game_id, org)
    if not is_live_play_status(status):
        return None, None
    t_bundle = time.monotonic()
    report = _open_report(game_id, org)
    if getattr(_BUILD_TIMINGS, 'active', False) and not getattr(_BUILD_TIMINGS, 'bundle_recorded', False):
        _BUILD_TIMINGS.bundle_ms = (time.monotonic() - t_bundle) * 1000.0
        _BUILD_TIMINGS.bundle_recorded = True
    generation = report_generation(game_id, org)
    if _stale(game_id, org, generation):
        return None, generation
    return report, generation


def _finish_outputs(game_id, org, report, info):
    if isinstance(info, dict):
        info = dict(info)
        info['poll_active'] = _is_poll_active_info(info)
    return (
        _box_payload(report, game_id),
        _pbp_split_json(report),
        _lineup_payload(report),
        _matchup_payload(report, info),
        _rotation_payload(report, info),
        json.dumps(info, ensure_ascii=False),
    )


def publish_finished_snapshot(n, game_id, league='plg', _sentinel='finished', *, _status=None):
    hold = (no_update, no_update, no_update, no_update, no_update, no_update)
    if not game_id or not is_valid_fixture_id(game_id):
        return hold
    org = _organization(league)
    if org is None:
        return hold
    if _status is not None:
        status = _status
    else:
        try:
            status = _fixture_status(game_id, org)
        except SynergyAuthError:
            log_auth.exception('finished game status failed game=%s', game_id)
            err = _error_store(game_id=game_id)
            return (err, err, err, err, err, err)
        except Exception:
            log_unexpected.exception('finished game status failed game=%s', game_id)
            return hold
    if is_live_play_status(status):
        return hold
    try:
        if _is_game_load(n, _triggered_id()) and is_finished_status(status):
            warmup_game_report(game_id, organization_id=org)
        t_bundle = time.monotonic()
        report = _open_report(game_id, org)
        if getattr(_BUILD_TIMINGS, 'active', False):
            _BUILD_TIMINGS.bundle_ms = (time.monotonic() - t_bundle) * 1000.0
            _BUILD_TIMINGS.bundle_recorded = True
        info = _info_dict(org, game_id)
    except SynergyAuthError:
        err = _error_store(game_id=game_id)
        return (err, err, err, err, err, err)
    except Exception:
        log_unexpected.exception('finished game load failed game=%s', game_id)
        if report_generation(game_id, org):
            return hold
        err = _error_store(game_id=game_id)
        return (err, err, err, err, err, err)
    if not info or is_live_play_status(info.get('status')):
        return hold
    try:
        t_ser = time.monotonic()
        outputs = _finish_outputs(game_id, org, report, info)
        if getattr(_BUILD_TIMINGS, 'active', False):
            _BUILD_TIMINGS.build_ms = (time.monotonic() - t_ser) * 1000.0
            _BUILD_TIMINGS.build_recorded = True
        return outputs
    except Exception:
        log_payload.exception('finished game payload failed game=%s', game_id)
        return hold


def update_pbp_store(n, game_id, league='plg', previous=None, *, _status=None):
    if not game_id:
        return json.dumps({})
    org = _organization(league)
    if org is None:
        return _error_store()
    try:
        report, generation = _live_report(game_id, org, status=_status)
    except LiveBudgetWait:
        return _keep_or_wait(previous, game_id)
    except SynergyAuthError:
        return _error_store(game_id=game_id)
    except Exception:
        return _keep_previous(previous, game_id)
    if report is None:
        return no_update
    if _already_painted(previous, generation, game_id, org):
        return no_update
    try:
        payload = {'frame': _pbp_split_json(report)}
    except Exception:
        log_payload.exception('play-by-play payload failed game=%s', game_id)
        return _keep_previous(previous, game_id)
    if _stale(game_id, org, generation):
        return no_update
    return _with_generation(payload, generation, game_id, org)

def update_lineup_store(n, game_id, league='plg', previous=None, *, _status=None):
    if not game_id:
        return json.dumps({})
    org = _organization(league)
    if org is None:
        return _error_store()
    try:
        report, generation = _live_report(game_id, org, status=_status)
    except LiveBudgetWait:
        return _keep_or_wait(previous, game_id)
    except SynergyAuthError:
        return _error_store(game_id=game_id)
    except Exception:
        return _keep_previous(previous, game_id)
    if report is None:
        return no_update
    if _already_painted(previous, generation, game_id, org):
        return no_update
    try:
        payload = _lineup_dict(report)
    except Exception:
        log_payload.exception('lineup payload failed game=%s', game_id)
        return _keep_previous(previous, game_id)
    if _stale(game_id, org, generation):
        return no_update
    return _with_generation(payload, generation, game_id, org)

def update_matchup_store(n, game_id, league='plg', previous=None, *, _status=None, _info=None):
    if not game_id:
        return json.dumps({})
    org = _organization(league)
    if org is None:
        return _error_store()
    try:
        status = _status if _status is not None else _fixture_status(game_id, org)
        if not is_live_play_status(status):
            return no_update
        info = (_info if _info is not None else _info_dict(org, game_id)) or {}
    except SynergyAuthError:
        log_auth.exception('matchups status failed game=%s', game_id)
        return _error_store(game_id=game_id)
    except Exception:
        log_unexpected.exception('matchups status failed game=%s', game_id)
        return _keep_previous(previous, game_id)
    if not info.get('home_team_id') or not info.get('away_team_id'):
        return json.dumps({})
    try:
        report, generation = _live_report(game_id, org, status=status)
    except LiveBudgetWait:
        return _keep_or_wait(previous, game_id)
    except SynergyAuthError:
        return _error_store(game_id=game_id)
    except Exception:
        return _keep_previous(previous, game_id)
    if report is None:
        return no_update
    if _already_painted(previous, generation, game_id, org):
        return no_update
    try:
        payload = _matchup_dict(report, info)
    except Exception:
        log_payload.exception('matchups payload failed game=%s', game_id)
        return _keep_previous(previous, game_id)
    if _stale(game_id, org, generation):
        return no_update
    return _with_generation(payload, generation, game_id, org)

def update_rotation_store(n, game_id, league='plg', previous=None, *, _status=None, _info=None):
    if not game_id:
        return json.dumps({})
    org = _organization(league)
    if org is None:
        return _error_store()
    try:
        info = (_info if _info is not None else _info_dict(org, game_id)) or {}
    except SynergyAuthError:
        log_auth.exception('rotation status failed game=%s', game_id)
        return _error_store(game_id=game_id)
    except Exception:
        log_unexpected.exception('rotation status failed game=%s', game_id)
        return _keep_previous(previous, game_id)
    if not info.get('home_team_id') or not info.get('away_team_id'):
        return no_update
    try:
        report, generation = _live_report(game_id, org, status=_status)
    except LiveBudgetWait:
        return _keep_or_wait(previous, game_id)
    except SynergyAuthError:
        return _error_store(game_id=game_id)
    except Exception:
        return _keep_previous(previous, game_id)
    if report is None:
        return no_update
    if _already_painted(previous, generation, game_id, org):
        return no_update
    try:
        payload = _rotation_dict(report, info)
    except Exception:
        log_payload.exception('rotation payload failed game=%s', game_id)
        return _keep_previous(previous, game_id)
    if _stale(game_id, org, generation):
        return no_update
    return _with_generation(payload, generation, game_id, org)


_GAME_STORE_KEYS = ('bs', 'pbp', 'lineup', 'matchup', 'rotation', 'info')


def _official_digest(org, game_id, status):
    """Hash the official bodies. The fetch is the refresh; the hash only gates the rebuild."""
    from synergy_inbounder.communicator import Communicator, force_body_refresh
    from synergy_inbounder.http_wave import run_wave
    from synergy_inbounder.live_budget import SHORT_CACHE_SECONDS

    calls = (
        lambda: Communicator.get_game_play_by_play_synergy(
            org, game_id, live=False, fixture_status=status,
        ),
        lambda: Communicator.get_game_team_stats_synergy(
            org, game_id, live=False, fixture_status=status,
        ),
        lambda: Communicator.get_game_team_stats_periods_synergy(
            org, game_id, live=False, fixture_status=status,
        ),
        lambda: Communicator.get_game_player_stats_synergy(
            org, game_id, live=False, fixture_status=status,
        ),
        lambda: Communicator.get_game_player_stats_periods_synergy(
            org, game_id, live=False, fixture_status=status,
        ),
        lambda: Communicator.get_fixture_roster_synergy(
            org, game_id, fixture_status=status,
        ),
    )
    with force_body_refresh(SHORT_CACHE_SECONDS):
        blobs = run_wave(calls)
    raw = json.dumps(blobs, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _merge_game_stores(previous, values):
    prev = previous or {}
    stores = {}
    for key, value in zip(_GAME_STORE_KEYS, values):
        if value is no_update:
            stores[key] = prev.get(key)
        else:
            stores[key] = value
    return stores


def _snapshot_kind(status, stores):
    if is_live_play_status(status):
        return 'live'
    if is_finished_status(status):
        return 'official'
    info = safe_loads((stores or {}).get('info'))
    if info.get('_ui') == 'error' or not info.get('status'):
        return 'official'
    return 'idle'


def _parse_tipoff_utc(info, org):
    raw_utc = str((info or {}).get('start_time_utc') or '').strip()
    if raw_utc:
        try:
            dt = pd.to_datetime(raw_utc, utc=True)
            if not pd.isna(dt):
                return dt.to_pydatetime()
        except Exception as exc:
            log_data.debug('tipoff utc parse failed value=%r: %s', raw_utc, exc)
    raw_local = str((info or {}).get('start_time_local') or '').strip()
    if raw_local:
        try:
            dt = pd.to_datetime(raw_local)
            if not pd.isna(dt):
                py_dt = dt.to_pydatetime()
                if py_dt.tzinfo is None:
                    offset_hours = 9 if str(org) == SYNERGY_EASL_ORGANIZATION_ID else 8
                    py_dt = py_dt.replace(tzinfo=datetime.timezone(datetime.timedelta(hours=offset_hours)))
                return py_dt.astimezone(datetime.timezone.utc)
        except Exception as exc:
            log_data.debug('tipoff local parse failed value=%r org=%s: %s', raw_local, org, exc)
    return None


def _pregame_summary_probe_allowed(status, info, org, now_utc=None):
    norm = normalize_status(status)
    if norm in ('ABOUT_TO_START', 'WARM_UP', 'ON_PITCH'):
        return True
    if norm != 'PENDING':
        return False
    tipoff = _parse_tipoff_utc(info, org)
    if tipoff is None:
        return True
    moment = datetime.datetime.now(tz=datetime.timezone.utc) if now_utc is None else now_utc
    return moment >= (tipoff - datetime.timedelta(minutes=10))


def _build_pregame_snapshot(org, game_id, status, shared_info):
    from synergy_inbounder.communicator import Communicator

    info = dict(shared_info) if isinstance(shared_info, dict) else {
        'status': status,
        'organization_id': org,
    }
    roster_error = False
    roster_rows = []
    try:
        payload = Communicator.get_fixture_roster_synergy(org, game_id, fixture_status=status)
        if isinstance(payload, dict) and isinstance(payload.get('data'), list):
            roster_rows = payload['data']
    except SynergyAuthError:
        raise
    except Exception as exc:
        log_data.debug('pregame roster fetch failed game=%s: %s', game_id, exc)
        roster_error = True
    try:
        id_table = Parser.parse_id_tables(org)
    except SynergyAuthError:
        raise
    except Exception as exc:
        log_data.warning('pregame id table lookup failed game=%s org=%s: %s', game_id, org, exc)
        id_table = {}
    info['pregame'] = True
    info['poll_active'] = _is_poll_active_info(info)
    info['roster'] = build_pregame_roster_payload(
        roster_rows,
        id_table,
        away_id=info.get('away_team_id'),
        away_name=info.get('away_team'),
        home_id=info.get('home_team_id'),
        home_name=info.get('home_team'),
        error=roster_error,
    )
    serialized = json.dumps(info, ensure_ascii=False)
    digest = hashlib.sha256(serialized.encode('utf-8')).hexdigest()
    return {'stores': {'info': serialized}, 'kind': 'pregame', 'fingerprint': digest}


def _auth_error_snapshot(game_id, fingerprint):
    err = _error_store(game_id=game_id)
    return {
        'stores': {key: err for key in _GAME_STORE_KEYS},
        'kind': 'official',
        'fingerprint': fingerprint,
    }


def background_game_snapshot(org, game_id, league, previous, fingerprint, prefetch=False):
    """Build one game off the request. A matching fingerprint skips the payload."""
    _BUILD_TIMINGS.active = True
    _BUILD_TIMINGS.bundle_ms = 0.0
    _BUILD_TIMINGS.bundle_recorded = False
    _BUILD_TIMINGS.build_ms = 0.0
    _BUILD_TIMINGS.build_recorded = False
    try:
        try:
            status = lookup_game_status(game_id, org)
        except SynergyAuthError:
            log_auth.exception('publisher status auth failed game=%s', game_id)
            return _auth_error_snapshot(game_id, fingerprint)
        except Exception:
            log_unexpected.exception('publisher status failed game=%s', game_id)
            return {'unchanged': True, 'kind': 'live', 'fingerprint': fingerprint}
        orig_status = status
        orig_info = None
        shared_info = None
        promoted_from_pregame = False
        if is_pre_tipoff_status(status):
            if prefetch:
                return {'unchanged': True, 'kind': 'pregame', 'fingerprint': fingerprint}
            try:
                shared_info = _info_dict(org, game_id)
                orig_info = dict(shared_info) if isinstance(shared_info, dict) else shared_info
                quarter_seconds = (cached_regulation_minutes(org, game_id) / 4.0) * 60.0
                if _pregame_summary_probe_allowed(status, shared_info, org):
                    started = probe_pregame_started(
                        org,
                        game_id,
                        quarter_seconds=quarter_seconds,
                        min_interval_seconds=PREGAME_CADENCE_SECONDS,
                    )
                else:
                    started = False
                if started:
                    promoted_from_pregame = True
                    status = 'IN_PROGRESS'
                    if isinstance(shared_info, dict):
                        shared_info = dict(shared_info)
                        shared_info['status'] = 'IN_PROGRESS'
                        shared_info['poll_active'] = _is_poll_active_info(shared_info)
                else:
                    t_pre = time.monotonic()
                    snap = _build_pregame_snapshot(org, game_id, status, shared_info)
                    build_ms = (time.monotonic() - t_pre) * 1000.0
                    log_build.info(
                        'game snapshot game=%s org=%s kind=%s status=%s digest_ms=0 bundle_ms=0 build_ms=%.0f',
                        game_id, org, 'pregame', status, build_ms,
                    )
                    return snap
            except SynergyAuthError:
                log_auth.exception('pregame auth failed game=%s', game_id)
                return _auth_error_snapshot(game_id, fingerprint)
            except Exception:
                log_unexpected.exception('pregame snapshot failed game=%s', game_id)
                return {'unchanged': True, 'kind': 'pregame', 'fingerprint': fingerprint}
        if is_live_play_status(status):
            if prefetch:
                return {'unchanged': True, 'kind': 'live', 'fingerprint': fingerprint}
            prev = previous or {}
            if shared_info is None:
                try:
                    shared_info = _info_dict(org, game_id)
                except SynergyAuthError:
                    log_auth.exception('live info auth failed game=%s', game_id)
                    return _auth_error_snapshot(game_id, fingerprint)
                except Exception as exc:
                    log_data.warning('live info lookup failed game=%s org=%s: %s', game_id, org, exc)
                    shared_info = None
            prev_info_parsed = safe_loads(prev.get('info'))
            prev_was_pregame = bool(prev_info_parsed.get('pregame'))
            prev_info = None if prev_was_pregame else prev.get('info')
            t_live = time.monotonic()
            values = (
                update_bs_store(1, game_id, league, prev.get('bs'), _status=status),
                update_pbp_store(1, game_id, league, prev.get('pbp'), _status=status),
                update_lineup_store(1, game_id, league, prev.get('lineup'), _status=status),
                update_matchup_store(1, game_id, league, prev.get('matchup'), _status=status, _info=shared_info),
                update_rotation_store(1, game_id, league, prev.get('rotation'), _status=status, _info=shared_info),
                update_match_info_store(1, game_id, league, prev_info, _info=shared_info),
            )
            stores = _merge_game_stores(previous, values)
            bundle_ms = float(getattr(_BUILD_TIMINGS, 'bundle_ms', 0.0) or 0.0)
            if promoted_from_pregame:
                pbp_status, _ = _pbp_frame(stores.get('pbp'))
                bs_mode = box_score_screen(stores.get('bs'))['mode']
                if pbp_status == 'empty' and bs_mode == 'empty':
                    try:
                        t_latch = time.monotonic()
                        latched = _build_pregame_snapshot(org, game_id, orig_status, orig_info)
                        latch_build_ms = (time.monotonic() - t_latch) * 1000.0
                        log_build.info(
                            'game snapshot game=%s org=%s kind=%s status=%s digest_ms=0 bundle_ms=%.0f build_ms=%.0f latched=1',
                            game_id, org, 'pregame', orig_status, bundle_ms, latch_build_ms,
                        )
                        return latched
                    except SynergyAuthError:
                        log_auth.exception('pregame auth failed game=%s', game_id)
                        return _auth_error_snapshot(game_id, fingerprint)
            build_ms = max(0.0, (time.monotonic() - t_live) * 1000.0 - bundle_ms)
            if promoted_from_pregame:
                log_build.info(
                    'pregame transition game=%s org=%s orig_status=%s status=%s trigger=summary_live',
                    game_id, org, orig_status, status,
                )
            elif prev_was_pregame:
                log_build.info(
                    'pregame transition game=%s org=%s orig_status=%s status=%s trigger=schedule_status',
                    game_id, org, prev_info_parsed.get('status') or '', status,
                )
            log_build.info(
                'game snapshot game=%s org=%s kind=%s status=%s digest_ms=0 bundle_ms=%.0f build_ms=%.0f',
                game_id, org, 'live', status, bundle_ms, build_ms,
            )
            return {'stores': stores, 'fingerprint': fingerprint, 'kind': 'live'}
        norm_status = normalize_status(status)
        prev_status = normalize_status(safe_loads((previous or {}).get('info')).get('status'))
        if norm_status == 'CONFIRMED' and previous is not None and prev_status == 'CONFIRMED' and not prefetch:
            log_build.info(
                'game snapshot game=%s org=%s kind=%s status=%s digest_ms=0 bundle_ms=0 build_ms=0 unchanged=1',
                game_id, org, 'official', status,
            )
            return {'unchanged': True, 'fingerprint': fingerprint, 'kind': 'official'}
        digest = None
        digest_ms = 0.0
        run_digest = False
        if is_finished_status(status) and not prefetch:
            from synergy_inbounder.publisher import note_warmup_game
            note_warmup_game(org, game_id, league)
            run_digest = (
                (norm_status == 'FINISHED' and previous is not None and prev_status == 'FINISHED')
                or (norm_status == 'CONFIRMED' and previous is not None and prev_status != 'CONFIRMED')
            )
            if run_digest:
                t_digest = time.monotonic()
                try:
                    digest = _official_digest(org, game_id, status)
                except Exception:
                    log_unexpected.exception('official fingerprint failed game=%s', game_id)
                    digest = None
                finally:
                    digest_ms = (time.monotonic() - t_digest) * 1000.0
                if digest is not None and fingerprint is not None and digest == fingerprint:
                    log_build.info(
                        'game snapshot game=%s org=%s kind=%s status=%s digest_ms=%.0f bundle_ms=0 build_ms=0 unchanged=1',
                        game_id, org, 'official', status, digest_ms,
                    )
                    return {'unchanged': True, 'fingerprint': digest, 'kind': 'official'}
                if digest is not None:
                    mark_stale(org, game_id)
                    forget_finished_report(game_id, org)
        # n=1 is not a page load, so this does not start the lineup warmup thread.
        t_fin = time.monotonic()
        values = publish_finished_snapshot(1, game_id, league, _status=status)
        stores = _merge_game_stores(previous, values)
        bundle_ms = float(getattr(_BUILD_TIMINGS, 'bundle_ms', 0.0) or 0.0)
        if getattr(_BUILD_TIMINGS, 'build_recorded', False):
            build_ms = float(getattr(_BUILD_TIMINGS, 'build_ms', 0.0) or 0.0)
        else:
            build_ms = max(0.0, (time.monotonic() - t_fin) * 1000.0 - bundle_ms)
        kind = _snapshot_kind(status, stores)
        log_build.info(
            'game snapshot game=%s org=%s kind=%s status=%s digest_ms=%.0f bundle_ms=%.0f build_ms=%.0f',
            game_id, org, kind, status, digest_ms, bundle_ms, build_ms,
        )
        out_fp = None if (norm_status == 'FINISHED' and not run_digest) else (
            digest if digest is not None else fingerprint
        )
        return {
            'stores': stores,
            'fingerprint': out_fp,
            'kind': kind,
        }
    finally:
        _BUILD_TIMINGS.active = False


_TAB_STORE_KEYS = {
    'tab-bs': ('bs',),
    'tab-rotation': ('rotation',),
    'tab-shot-chart': ('pbp',),
    'tab-pbp': ('pbp',),
    'tab-lineup': ('lineup',),
    'tab-matchups': ('matchup',),
    'tab-report': ('bs', 'lineup'),
}


def _store_hash(value):
    return hashlib.sha1(str(value).encode('utf-8')).hexdigest()[:16]


def _reader_interval(current, pending, pregame=False, n_intervals=0, reset=False):
    if pending:
        if reset or not n_intervals or current not in READER_WAIT_STEPS_MS:
            want = READER_WAIT_STEPS_MS[0]
        else:
            idx = READER_WAIT_STEPS_MS.index(current)
            want = READER_WAIT_STEPS_MS[min(idx + 1, len(READER_WAIT_STEPS_MS) - 1)]
    elif pregame:
        want = PREGAME_CADENCE_SECONDS * 1000
    else:
        want = LIVE_CADENCE_SECONDS * 1000
    if current == want:
        return no_update
    return want


@callback(
    Output('bs_store', 'data'),
    Output('pbp_store', 'data'),
    Output('lineup_store', 'data'),
    Output('matchup_store', 'data'),
    Output('rotation_store', 'data'),
    Output('match_info_store', 'data'),
    Output('interval-component', 'interval'),
    Output('game-drawer-hashes', 'data'),
    Input('interval-component', 'n_intervals'),
    Input('game_id', 'children'),
    Input('game_league', 'children'),
    Input('tabs', 'value'),
    State('game-drawer-hashes', 'data'),
    State('interval-component', 'interval'),
    prevent_initial_call=False,
)
def read_game_drawer(
    n,
    game_id,
    league,
    active_tab='tab-bs',
    drawer_hashes=None,
    interval=READER_WAIT_STEPS_MS[0],
):
    """Note the watch and copy only active-tab + info stores. Never calls Synergy."""
    hold = (no_update, no_update, no_update, no_update, no_update, no_update)
    if not game_id:
        set_poll_response_meta(
            route='game',
            has_live=0,
            snap_age_s=None,
            cadence_s=None,
            cooldown_s=0,
            delayed=0,
        )
        return hold + (no_update, no_update)
    triggered = _triggered_id()
    game_changed = triggered in ('game_id', 'game_league')
    tab_trigger = triggered == 'tabs'
    game_key = f'{league or ""}:{game_id or ""}'
    prev_hashes = dict(drawer_hashes) if isinstance(drawer_hashes, dict) else {}
    if game_changed or (prev_hashes.get('_game') and prev_hashes.get('_game') != game_key):
        hashes = {'_game': game_key}
    else:
        hashes = dict(prev_hashes)

    org = _organization(league)
    if org is None or not is_valid_fixture_id(game_id):
        set_poll_response_meta(
            route='game',
            has_live=0,
            snap_age_s=None,
            cadence_s=None,
            cooldown_s=0,
            delayed=0,
        )
        err = _error_store(game_id=game_id)
        err_hash = _store_hash(err)
        out = []
        for key in _GAME_STORE_KEYS:
            if hashes.get(key) == err_hash:
                out.append(no_update)
            else:
                out.append(err)
                hashes[key] = err_hash
                hashes['_game'] = game_key
        interval_out = no_update if tab_trigger else _reader_interval(
            interval, False, n_intervals=n, reset=game_changed,
        )
        hashes_out = hashes if hashes != prev_hashes else no_update
        return tuple(out) + (interval_out, hashes_out)

    note_game(org, game_id, league)
    snap = peek_game(org, game_id)
    pending = game_pending(org, game_id)
    snap_info = safe_loads((snap.get('stores') or {}).get('info')) if snap is not None else {}
    is_pregame = bool(snap is not None and (snap.get('kind') == 'pregame' or snap_info.get('pregame')))
    interval_out = no_update if tab_trigger else _reader_interval(
        interval, pending or snap is None, pregame=is_pregame, n_intervals=n, reset=game_changed,
    )
    if snap is None:
        set_poll_response_meta(
            route='game',
            has_live=0,
            snap_age_s=None,
            cadence_s=BUDGET.expected_cadence_seconds(org, game_id),
            cooldown_s=BUDGET.cooldown_remaining_seconds(org),
            delayed=0,
        )
        hashes_out = hashes if hashes != prev_hashes else no_update
        return hold + (interval_out, hashes_out)

    stores = snap.get('stores') or {}
    tab_key = active_tab or 'tab-bs'
    norm_status = normalize_status(snap_info.get('status')).upper()
    has_live = 1 if norm_status == 'IN_PROGRESS' else 0
    refresh = report_refresh_state(game_id, org)
    snap_ts = (
        refresh.get('fetched_at')
        if refresh.get('fetched_at') is not None
        else snap.get('updated_at')
    )
    snap_age_s = int(elapsed_since(snap_ts, now=wall_now())) if snap_ts is not None else None
    delayed = 1 if (
        refresh.get('delayed')
        or (tab_key == 'tab-bs' and refresh.get('stats_delayed'))
    ) else 0
    set_poll_response_meta(
        route='game',
        has_live=has_live,
        snap_age_s=snap_age_s,
        cadence_s=BUDGET.expected_cadence_seconds(org, game_id),
        cooldown_s=BUDGET.cooldown_remaining_seconds(org),
        delayed=delayed,
    )
    emit_keys = {'info'} | set(_TAB_STORE_KEYS.get(tab_key, ('bs',)))
    new_status = snap_info.get('status')
    prev_status = hashes.get('_status')
    status_changed = bool(new_status and prev_status is not None and new_status != prev_status)

    out = []
    for key in _GAME_STORE_KEYS:
        if key not in emit_keys:
            out.append(no_update)
            continue
        value = stores.get(key)
        if value is None:
            out.append(no_update)
            continue
        digest = _store_hash(value)
        force_rotation = (key == 'rotation' and tab_key == 'tab-rotation' and status_changed)
        if not force_rotation and hashes.get(key) == digest:
            out.append(no_update)
            continue
        out.append(value)
        hashes[key] = digest
        hashes['_game'] = game_key

    if new_status:
        hashes['_status'] = new_status
    hashes_out = hashes if hashes != prev_hashes else no_update
    return tuple(out) + (interval_out, hashes_out)


register_game_builder(background_game_snapshot)


@callback(
    Output('bs-skeleton', 'style'),
    Output('bs-matrix-body', 'style'),
    Output('bs-detail-body', 'style'),
    Output('bs-status', 'style'),
    Output('bs-status', 'children'),
    Output('bs-period-bar', 'style'),
    Output('bs-period-control', 'data'),
    Output('bs-last-update', 'children'),
    Output('bs-score-scroll', 'children'),
    Output('bs-fouls-scroll', 'children'),
    Output('bs-tout-scroll', 'children'),
    Output('bs-pace-scroll', 'children'),
    Output('bs-advanced-scroll', 'children'),
    Output('bs-key-scroll', 'children'),
    Output('bs-team-scroll', 'children'),
    Output('bs-player-title-0', 'children'),
    Output('bs-player-title-1', 'children'),
    Output('bs-player-block-0', 'style'),
    Output('bs-player-block-1', 'style'),
    Output('bs-player-grid-0', 'rowData'),
    Output('bs-player-grid-1', 'rowData'),
    Output('bs-player-grid-0', 'dashGridOptions'),
    Output('bs-player-grid-1', 'dashGridOptions'),
    Output('bs-player-grid-0', 'columnDefs'),
    Output('bs-player-grid-1', 'columnDefs'),
    Output('bs-player-columns', 'data'),
    Input('bs_store', 'data'),
    Input('bs-period', 'data'),
    Input('game_id', 'children'),
    Input('tabs', 'value'),
    State('match_info_store', 'data'),
    State('bs-player-columns', 'data'),
    State('game_league', 'children'),
    prevent_initial_call=True,
)
def sync_box_score(bs_store, period, game_id, active_tab, match_info, column_state, league='plg'):
    bs_meta = safe_loads(bs_store)
    if (
        active_tab != 'tab-bs'
        or bs_store is None
        or not isinstance(bs_meta, dict)
        or not bs_meta
        or bs_meta.get('_ui') in ('waiting', 'error')
    ):
        info = safe_loads(match_info)
    else:
        info = _paint_info(match_info, game_id, league)
    return box_score_sync_values(
        bs_store,
        period,
        game_id,
        active_tab,
        column_state,
        ctx.triggered_id,
        info,
    )


clientside_callback(
    """
    function(gameId) {
        if (window.splashboardResetBoxScoreScroll) {
            window.splashboardResetBoxScoreScroll();
        }
        return window.dash_clientside.no_update;
    }
    """,
    Output('bs-view-reset', 'data'),
    Input('game_id', 'children'),
)


@callback(
    Output('bs-period', 'data'),
    Output('bs-period-control', 'value'),
    Input('bs-period-control', 'value'),
    Input('game_id', 'children'),
    prevent_initial_call=True,
)
def update_bs_period(control_value, game_id):
    period = resolve_bs_period(ctx.triggered_id, control_value)
    return period, period


@callback(
    Output('pane-rotation', 'children'),
    Input('rotation_store', 'data'),
    Input('tabs', 'value'),
    State('match_info_store', 'data'),
    prevent_initial_call=True,
)
def update_pane_rotation(rotation_store, active_tab, match_info_store=None):
    if active_tab != 'tab-rotation':
        return no_update
    return render_rotation_children(rotation_store, match_info_store=match_info_store)


@callback(
    Output('shot-chart-period', 'data'),
    Output('shot-chart-period-bar', 'style'),
    Input('pbp_store', 'data'),
    Input('tabs', 'value'),
    prevent_initial_call=True,
)
def update_shot_chart_period_options(pbp_store, active_tab='tab-shot-chart'):
    if active_tab != 'tab-shot-chart':
        return no_update, no_update
    return shot_chart_period_state(pbp_store)


@callback(
    Output('shot-chart-player-away', 'data'),
    Output('shot-chart-player-home', 'data'),
    Input('pbp_store', 'data'),
    Input('tabs', 'value'),
    State('match_info_store', 'data'),
    State('game_id', 'children'),
    State('game_league', 'children'),
    prevent_initial_call=True,
)
def update_shot_chart_players(pbp_store, active_tab, match_info_store=None, game_id=None, league='plg'):
    if active_tab != 'tab-shot-chart':
        return no_update, no_update
    pbp_meta = safe_loads(pbp_store)
    if (
        pbp_store is None
        or (isinstance(pbp_meta, dict) and (not pbp_meta or pbp_meta.get('_ui') in ('waiting', 'error')))
        or _pbp_frame(pbp_store)[0] in ('waiting', 'empty', 'error')
    ):
        info = safe_loads(match_info_store)
    else:
        info = _paint_info(match_info_store, game_id, league)
    return shot_chart_player_state(pbp_store, info)


@callback(
    Output('shot-chart-period', 'value'),
    Output('shot-chart-player-away', 'value'),
    Output('shot-chart-player-home', 'value'),
    Input('game_id', 'children'),
    State('shot-chart-period', 'value'),
    State('shot-chart-player-away', 'value'),
    State('shot-chart-player-home', 'value'),
    prevent_initial_call=True,
)
def reset_shot_chart_filters(game_id, period, away_player, home_player):
    return resolve_shot_chart_filters(ctx.triggered_id, period, away_player, home_player)


@callback(
    Output('pane-shot-chart', 'children'),
    Output('pane-shot-chart', 'style'),
    Output('shot-chart-courts', 'style'),
    Output('shot-chart-name-away', 'children'),
    Output('shot-chart-name-home', 'children'),
    Output('shot-chart-court-away', 'children'),
    Output('shot-chart-court-home', 'children'),
    Input('pbp_store', 'data'),
    Input('shot-chart-period', 'value'),
    Input('shot-chart-player-away', 'value'),
    Input('shot-chart-player-home', 'value'),
    Input('tabs', 'value'),
    State('match_info_store', 'data'),
    State('game_id', 'children'),
    State('game_league', 'children'),
    prevent_initial_call=True,
)
def update_shot_chart(
    pbp_store, period, away_player, home_player, active_tab,
    match_info_store=None, game_id=None, league='plg',
):
    if active_tab != 'tab-shot-chart':
        return (no_update,) * 7
    pbp_meta = safe_loads(pbp_store)
    if (
        pbp_store is None
        or (isinstance(pbp_meta, dict) and (not pbp_meta or pbp_meta.get('_ui') in ('waiting', 'error')))
        or _pbp_frame(pbp_store)[0] in ('waiting', 'empty', 'error')
    ):
        info = safe_loads(match_info_store)
    else:
        info = _paint_info(match_info_store, game_id, league)
    return shot_chart_outputs(shot_chart_panel(
        pbp_store,
        info,
        period,
        away_player,
        home_player,
        fixture_id=game_id,
    ))


@callback(
    Output('rotation-graph', 'figure'),
    Output('rotation-graph', 'style'),
    Output('rotation-graph-paper', 'style'),
    Input('rotation_store', 'data'),
    Input('rotation_view_store', 'data'),
    Input('tabs', 'value'),
    State('match_info_store', 'data'),
    prevent_initial_call=True,
)
def update_rotation_graph(rotation_store, view_store, active_tab, match_info_store=None):
    if active_tab != 'tab-rotation':
        return no_update, no_update, no_update
    payload = safe_loads(rotation_store)
    hidden_paper = {'overflow': 'hidden', 'display': 'none'}
    if payload.get('_ui') == 'error' or not payload or not payload.get('teams'):
        return {}, {'width': '100%', 'height': '520px'}, hidden_paper
    view = _rotation_view(view_store)
    if (
        _triggered_id() == 'rotation_view_store'
        and view.get('follow_live', True)
        and not view.get('reattached')
        and is_live_play_status(safe_loads(match_info_store).get('status'))
    ):
        return no_update, no_update, no_update
    fig = _rotation_figure_from_view(payload, view, match_info_store)
    return (
        fig,
        {'width': '100%', 'height': f"{fig.layout.height or 520}px"},
        {'overflow': 'hidden'},
    )


@callback(
    Output('rotation_view_store', 'data'),
    Output('rotation-show-dnp', 'checked'),
    Input('rotation-show-dnp', 'checked'),
    Input({'type': 'rotation-run', 'index': ALL}, 'n_clicks'),
    Input('rotation-live', 'n_clicks'),
    Input('rotation-click-t', 'data'),
    Input('rotation_store', 'data'),
    Input('tabs', 'value'),
    Input('game_id', 'children'),
    State('rotation_view_store', 'data'),
    State('match_info_store', 'data'),
    prevent_initial_call=True,
)
def update_rotation_view(
    show_dnp,
    run_clicks,
    live_clicks,
    click_t,
    rotation_store,
    active_tab,
    game_id,
    view_store,
    match_info_store,
):
    triggered_id = _triggered_id()
    if active_tab != 'tab-rotation' and triggered_id != 'game_id':
        return no_update, no_update
    if triggered_id == 'rotation-live' and not live_clicks:
        return no_update, no_update
    result = apply_rotation_view_event(
        triggered_id,
        show_dnp,
        run_clicks,
        click_t,
        rotation_store,
        game_id,
        view_store,
        match_info_store,
    )
    if result is no_update:
        return no_update, no_update
    if triggered_id == 'game_id':
        return result, False
    return result, no_update


clientside_callback(
    """
    function(n) {
        if (!n) { return window.dash_clientside.no_update; }
        if (typeof window._rotationClickT !== 'number') {
            return window.dash_clientside.no_update;
        }
        return window._rotationClickT;
    }
    """,
    Output('rotation-click-t', 'data'),
    Input('rotation-click-fire', 'n_clicks'),
    prevent_initial_call=True,
)


@callback(
    Output('rotation-live', 'style'),
    Output('rotation-live', 'variant'),
    Input('rotation_store', 'data'),
    Input('rotation_view_store', 'data'),
    Input('tabs', 'value'),
    State('match_info_store', 'data'),
    prevent_initial_call=True,
)
def update_rotation_live_chip(
    _rotation_store,
    view_store,
    active_tab='tab-rotation',
    match_info_store=None,
):
    if active_tab != 'tab-rotation':
        return no_update, no_update
    live = is_live_play_status(safe_loads(match_info_store).get('status'))
    if not live:
        return {'display': 'none'}, 'light'
    follow = _rotation_view(view_store).get('follow_live', True)
    return {}, ('filled' if follow else 'light')


@callback(
    Output('rotation-last-update', 'children'),
    Input('rotation_store', 'data'),
    Input('tabs', 'value'),
    State('game_id', 'children'),
    State('game_league', 'children'),
    prevent_initial_call=True,
)
def update_rotation_last_update(rotation_store, active_tab, game_id=None, league='plg'):
    if active_tab != 'tab-rotation':
        return no_update
    return _last_update_span(game_id, _organization(league))


@callback(
    Output('lineup-last-update', 'children'),
    Input('lineup_store', 'data'),
    Input('tabs', 'value'),
    State('game_id', 'children'),
    State('game_league', 'children'),
    prevent_initial_call=True,
)
def update_lineup_last_update(lineup_store, active_tab, game_id=None, league='plg'):
    if active_tab != 'tab-lineup':
        return no_update
    return _last_update_span(game_id, _organization(league))


@callback(
    Output('matchup-team', 'data'),
    Output('matchup-team', 'value'),
    Input('matchup_store', 'data'),
    Input('tabs', 'value'),
    Input('game_id', 'children'),
    State('match_info_store', 'data'),
    State('matchup-team', 'value'),
    prevent_initial_call=True,
)
def sync_matchup_team(
    _matchup_store,
    active_tab='tab-matchups',
    _game_id=None,
    match_info_store=None,
    current=None,
):
    triggered = _triggered_id()
    if active_tab != 'tab-matchups' and triggered != 'game_id':
        return no_update, no_update
    info = safe_loads(match_info_store)
    away_id = info.get('away_team_id')
    home_id = info.get('home_team_id')
    away_id = None if away_id in (None, '') else str(away_id)
    home_id = None if home_id in (None, '') else str(home_id)
    if not away_id and not home_id:
        return no_update, no_update
    options = []
    if away_id:
        options.append({'label': info.get('away_team') or 'Away', 'value': away_id})
    if home_id:
        options.append({'label': info.get('home_team') or 'Home', 'value': home_id})
    return options, matchup_team_value(current, away_id, home_id, triggered)


@callback(
    Output('matchup-last-update', 'children'),
    Input('matchup_store', 'data'),
    Input('tabs', 'value'),
    State('game_id', 'children'),
    State('game_league', 'children'),
    prevent_initial_call=True,
)
def update_matchup_last_update(matchup_store, active_tab, game_id=None, league='plg'):
    if active_tab != 'tab-matchups':
        return no_update
    return _last_update_span(game_id, _organization(league))


@callback(
    Output('matchup-grid', 'rowData'),
    Output('matchup-status', 'children'),
    Output('matchup-grid-wrap', 'style'),
    Input('matchup_store', 'data'),
    Input('matchup-team', 'value'),
    Input('tabs', 'value'),
    State('match_info_store', 'data'),
    prevent_initial_call=True,
)
def update_matchup_rows(matchup_store, viewpoint, active_tab, match_info_store=None):
    if active_tab != 'tab-matchups':
        return no_update, no_update, no_update
    payload = safe_loads(matchup_store)
    hidden = {'display': 'none'}
    if not payload or payload.get('_ui') == 'waiting':
        return [], loading_skeleton('table'), hidden
    if payload.get('_ui') == 'error':
        return [], _error_view(payload), hidden
    pairs = payload.get('pairs')
    if not isinstance(pairs, list):
        return [], loading_skeleton('table'), hidden
    if not pairs:
        if _is_live_info(match_info_store):
            return [], empty_state(EMPTY_GAME_LIVE, EMPTY_GAME_LIVE_NEXT), hidden
        return [], empty_state(EMPTY_MATCHUPS, EMPTY_GAME_NEXT), hidden
    return matchup_grid_records(payload, viewpoint), [], {'display': 'block'}


@callback(
    Output('shot-chart-last-update', 'children'),
    Input('pbp_store', 'data'),
    Input('tabs', 'value'),
    State('game_id', 'children'),
    State('game_league', 'children'),
    prevent_initial_call=True,
)
def update_shot_chart_last_update(pbp_store, active_tab, game_id=None, league='plg'):
    if active_tab != 'tab-shot-chart':
        return no_update
    return _last_update_span(game_id, _organization(league))


@callback(
    Output('pane-pbp', 'children'),
    Input('pbp_store', 'data'),
    Input('tabs', 'value'),
    State('game_id', 'children'),
    State('game_league', 'children'),
    State('match_info_store', 'data'),
    prevent_initial_call=True,
)
def update_pane_pbp(pbp_store, active_tab, game_id=None, league='plg', match_info_store=None):
    if active_tab != 'tab-pbp':
        return no_update
    return render_pbp_children(pbp_store, game_id, _organization(league), match_info=match_info_store)


@callback(
    Output('pane-lineup', 'children'),
    Input('lineup_size_dropdown', 'value'),
    Input('tabs', 'value'),
    Input('lineup_store', 'data'),
    State('game_id', 'children'),
    State('lineup-show-opp', 'checked'),
    State('game_league', 'children'),
    State('match_info_store', 'data'),
    prevent_initial_call=True,
)
def update_pane_lineup(lineup_size='5', active_tab='tab-lineup', lineup_store=None, game_id=None, show_opp=False, league='plg', match_info=None):
    if active_tab != 'tab-lineup':
        return no_update
    try:
        size_int = int(lineup_size)
    except Exception as exc:
        log_data.debug('lineup size parse failed: %s', exc)
        size_int = 5
    show_opp = bool(show_opp)
    meta = safe_loads(lineup_store)
    if lineup_store is None or not isinstance(meta, dict) or meta.get('_ui') in ('waiting', 'error'):
        return render_lineup_children(lineup_store, size_int, show_opp=show_opp, match_info=safe_loads(match_info))
    info = _paint_info(match_info, game_id, league)
    lineup_dict = lineup_tables_for_size(lineup_store, size_int)
    if not lineup_dict and (not isinstance(meta, dict) or str(size_int) not in meta) and game_id:
        org = _organization(league)
        if org is None or not is_valid_fixture_id(game_id):
            return [_error_view({'_ui': 'error', 'message': ERROR_GAME})]
        try:
            report = _open_report(game_id, org)
            sized = report.get_all_lineup_stats_json_dict(sizes=(size_int,))
            custom_dict = sized.get(str(size_int)) if isinstance(sized, dict) else None
            if custom_dict:
                return render_lineup_children(
                    json.dumps({str(size_int): custom_dict}),
                    size_int,
                    show_opp=show_opp,
                    match_info=info,
                )
        except LiveBudgetWait:
            return [loading_skeleton('table')]
        except Exception:
            log_payload.exception('lineup size payload failed game=%s', game_id)
    return render_lineup_children(lineup_store, size_int, show_opp=show_opp, match_info=info)


@callback(
    Output('lineup-show-opp', 'checked'),
    Input('game_id', 'children'),
    prevent_initial_call=True,
)
def reset_lineup_show_opp(_game_id):
    return False


clientside_callback(
    """
    function(checked) {
        if (window.applyLineupShowOpp) {
            window.applyLineupShowOpp(!!checked);
        }
        return !!checked;
    }
    """,
    Output('lineup-show-opp-sync', 'data'),
    Input('lineup-show-opp', 'checked'),
    prevent_initial_call=True,
)


@callback(
    Output('pane-report', 'children'),
    Input('tabs', 'value'),
    Input('report-pane-ready', 'data'),
    State('bs_store', 'data'),
    State('lineup_store', 'data'),
    State('match_info_store', 'data'),
    State('game_id', 'children'),
    State('game_league', 'children'),
    prevent_initial_call=True,
)
def update_pane_report(
    active_tab,
    pane_ready='',
    bs_store=None,
    lineup_store=None,
    match_info_store=None,
    game_id=None,
    league='plg',
):
    if active_tab != 'tab-report' or not _report_allowed(match_info_store):
        return no_update
    if str(pane_ready or '') in ('1', 'true', 'True'):
        return no_update
    if (bs_store is None or lineup_store is None) and game_id:
        org = safe_loads(match_info_store).get('organization_id') or _organization(league)
        snap_stores = (peek_game(org, game_id) or {}).get('stores') or {}
        if bs_store is None:
            bs_store = snap_stores.get('bs')
        if lineup_store is None:
            lineup_store = snap_stores.get('lineup')
    try:
        return render_report_children(
            bs_store,
            lineup_store,
            match_info_store,
            game_id=game_id,
        )
    except Exception:
        log_payload.exception('report render failed')
        return [_error_view({'_ui': 'error', 'message': ERROR_GAME})]


@callback(
    Output('report-papers', 'children'),
    Output('report-page-list', 'children'),
    Input('report-page-cmd', 'data'),
    State('match_info_store', 'data'),
    prevent_initial_call=True,
)
def sync_report_page_shells(cmd, match_info_store):
    if not _report_allowed(match_info_store):
        return no_update, no_update
    return apply_page_cmd(cmd, safe_loads(match_info_store))


@callback(
    Output('report-dialog', 'opened'),
    Input('report-dialog-opened', 'data'),
    prevent_initial_call=True,
)
def sync_report_dialog(opened):
    return bool(opened)


clientside_callback(
    """
    function(active_tab) {
        const hide = {display: 'none'};
        const show = {display: 'block'};
        return [
            active_tab === 'tab-bs' ? show : hide,
            active_tab === 'tab-rotation' ? show : hide,
            active_tab === 'tab-shot-chart' ? show : hide,
            active_tab === 'tab-lineup' ? show : hide,
            active_tab === 'tab-matchups' ? show : hide,
            active_tab === 'tab-pbp' ? show : hide,
            active_tab === 'tab-report' ? show : hide
        ];
    }
    """,
    Output('wrap-bs', 'style'),
    Output('wrap-rotation', 'style'),
    Output('wrap-shot-chart', 'style'),
    Output('wrap-lineup', 'style'),
    Output('wrap-matchups', 'style'),
    Output('wrap-pbp', 'style'),
    Output('wrap-report', 'style'),
    Input('tabs', 'value'),
)

