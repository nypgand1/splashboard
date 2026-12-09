# -*- coding: utf-8 -*-
"""Standalone On/Off & WOWY analysis page (/on-off)."""
import json

import dash
from dash import ALL, Input, Output, State, callback, clientside_callback, ctx, dcc, html, no_update
from dash.exceptions import PreventUpdate
import dash_mantine_components as dmc

from auth.guard import DENIAL_MESSAGE as _DENIAL, is_admin
from domain.on_off import (
    aggregate_wowy_combinations,
    next_on_off_sort,
    next_wowy_sort,
    sort_roster_rows,
    sort_wowy_rows,
)
from domain.schedule_filters import LEAGUE_OPTIONS, LEAGUE_PLG, default_season_id, selectable_season_options
from synergy_inbounder.logs import unexpected as log_unexpected
from synergy_inbounder.settings import is_latest_season, organization_for_league
from synergy_reporter.latest_season_sync import ensure_latest_season_synced
from synergy_reporter.on_off import (
    EMPTY_LINEUPS,
    EMPTY_TEAM_STATS,
    EMPTY_WOWY_SELECT,
    ERROR_GAME,
    OPPONENT_ALL,
    SITE_ALL,
    STADIUM_ALL,
    WOWY_OPP_HINT,
    compile_on_off_scope,
    empty_team_scope_store,
    error_scope_store,
    get_scope_data,
    on_off_chrome,
)
from synergy_reporter.team_season import OPPONENT_ALL_LABEL, SITE_OPTIONS, STADIUM_ALL_LABEL
from ui.components import filter_cluster, last_update_line, sized_select, to_jsonable
from ui.tables.on_off_cards import render_roster_on_off_view, render_wowy_view
from ui_kit import empty_state, error_alert, filter_control, icon, require_admin

dash.register_page(__name__, name='Splashboard TFB | On/Off', top_nav=True, path='/on-off')


def _skeleton_card(title_width, full_width=False):
    card_cls = 'braves-card-wrapper oo-wowy-card-full' if full_width else 'braves-card-wrapper'
    return dmc.Paper(
        dmc.Stack(
            [
                dmc.Skeleton(height=12, width=title_width, radius='sm'),
                dmc.Skeleton(height=28, radius='sm'),
                dmc.Skeleton(height=24, radius='sm'),
                dmc.Skeleton(height=24, radius='sm'),
                dmc.Skeleton(height=24, radius='sm'),
            ],
            gap='xs',
        ),
        withBorder=True,
        radius='md',
        p='sm',
        shadow='xs',
        className=card_cls,
    )


def on_off_skeleton():
    """Card-shaped loading skeleton for Roster On/Off pane."""
    return dmc.Stack([_skeleton_card(160) for _ in range(3)], gap='sm')


def wowy_skeleton():
    """5-card loading skeleton for WOWY pane (2x2 + full-width Basic)."""
    return dmc.SimpleGrid(
        [_skeleton_card(140) for _ in range(4)] + [_skeleton_card(140, full_width=True)],
        cols={'base': 1, 'lg': 2},
        spacing='12px',
        className='oo-wowy-grid',
    )


def _sync_warning_alert(message):
    text = str(message or '').strip()
    if not text:
        return None
    return dmc.Alert(text, color='yellow', variant='light', radius='md')


def _refresh_wrap_style(league, season_id):
    org_id = organization_for_league(league or LEAGUE_PLG)
    if org_id and season_id and is_latest_season(org_id, season_id):
        return {}
    return {'display': 'none'}


def _oo_tab_fingerprint(scope_store, tab, played_in=False, selected_values=None):
    if not isinstance(scope_store, dict):
        return ''
    meta = scope_store.get('meta') or {}
    key_str = '|'.join(str(x) for x in (scope_store.get('scope_key') or []))
    base = '{0}|{1}|{2}|{3}'.format(
        key_str,
        int(meta.get('data_version') or 0),
        int(scope_store.get('nonce') or 0),
        str(meta.get('status') or ''),
    )
    if tab == 'tab-roster':
        return '{0}|{1}'.format(base, '1' if played_in else '0')
    selected = [str(x) for x in (selected_values or ())]
    return '{0}|{1}'.format(base, ','.join(selected))


def layout():
    if not is_admin():
        return dmc.Container(dmc.Text(_DENIAL), px='md', py='md')

    league = LEAGUE_PLG
    season_id = default_season_id(league)

    league_control = dmc.SegmentedControl(
        id='oo-league',
        data=LEAGUE_OPTIONS,
        value=league,
        radius='md',
        size='xs',
    )
    season_control = dmc.Select(
        id='oo-season',
        data=selectable_season_options(league),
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
        id='oo-game-type',
        data=[{'label': 'Regular', 'value': 'REGULAR'}],
        value='REGULAR',
        radius='md',
        size='xs',
    )
    team_control = sized_select(
        'oo-team',
        'oo-team-probes',
        '',
        [],
        None,
    )
    opponent_control = sized_select(
        'oo-opponent',
        'oo-opponent-probes',
        OPPONENT_ALL_LABEL,
        [{'label': OPPONENT_ALL_LABEL, 'value': OPPONENT_ALL}],
        OPPONENT_ALL,
    )
    stadium_control = sized_select(
        'oo-stadium',
        'oo-stadium-probes',
        STADIUM_ALL_LABEL,
        [{'label': STADIUM_ALL_LABEL, 'value': STADIUM_ALL}],
        STADIUM_ALL,
    )
    site_control = dmc.SegmentedControl(
        id='oo-site',
        data=list(SITE_OPTIONS),
        value=SITE_ALL,
        radius='md',
        size='xs',
    )

    shared_filters = dmc.Stack(
        [
            dmc.Group(
                [
                    html.Div(last_update_line('Last Update: —'), id='oo-stamp'),
                    html.Div(
                        dmc.Button(
                            'Refresh',
                            id='oo-admin-refresh',
                            size='xs',
                            variant='light',
                            radius='md',
                            leftSection=icon('tabler:refresh', width=14),
                        ),
                        id='oo-refresh-wrap',
                        style=_refresh_wrap_style(league, season_id),
                    ),
                ],
                gap='sm',
                align='center',
                wrap='wrap',
            ),
            html.Div(id='oo-sync-warning'),
            dmc.Box(
                [
                    filter_cluster('league', [
                        filter_control('', league_control, wrap_id='oo-league-wrap'),
                        filter_control('', season_control, wrap_id='oo-season-wrap'),
                    ]),
                    filter_cluster('type', [
                        filter_control(
                            '',
                            type_control,
                            wrap_id='oo-game-type-wrap',
                            visible=False,
                        ),
                    ]),
                ],
                id='oo-filter-pack',
                className='filter-pack filter-pack-scope',
            ),
            dmc.Box(
                [
                    filter_cluster(
                        'team',
                        [filter_control('', team_control)],
                        cluster_id='oo-team-cluster',
                        style={'display': 'none'},
                    ),
                    filter_cluster(
                        'opp',
                        [filter_control('', opponent_control)],
                        cluster_id='oo-opponent-cluster',
                        style={'display': 'none'},
                    ),
                ],
                id='oo-match-pack',
                className='filter-pack filter-pack-match',
            ),
            dmc.Box(
                [
                    filter_cluster(
                        'stadium',
                        [filter_control('', stadium_control)],
                        cluster_id='oo-stadium-cluster',
                        style={'display': 'none'},
                    ),
                    filter_cluster('site', [
                        filter_control('', site_control, wrap_id='oo-site-wrap'),
                    ]),
                ],
                id='oo-place-pack',
                className='filter-pack filter-pack-place',
            ),
        ],
        gap='md',
        mt='md',
        mb='md',
    )

    wowy_picker = dmc.Box(
        [
            dmc.Text('Players (2–4)', size='xs', fw=600, mb=4),
            dmc.Popover(
                [
                    dmc.PopoverTarget(
                        html.Div(
                            [
                                html.Div(
                                    html.Span('Select 2 to 4 players...', className='oo-wowy-placeholder'),
                                    id='oo-wowy-trigger-pills',
                                    className='oo-wowy-trigger-pills',
                                ),
                                html.Button(
                                    '×',
                                    id='oo-wowy-clear',
                                    type='button',
                                    className='oo-wowy-clear',
                                    style={'display': 'none'},
                                    **{'aria-label': 'Clear selected players'},
                                ),
                                html.Span(
                                    icon('tabler:chevron-down', width=14),
                                    className='oo-wowy-chevron',
                                    **{'aria-hidden': 'true'},
                                ),
                            ],
                            id='oo-wowy-trigger',
                            role='button',
                            tabIndex=0,
                            className='oo-wowy-trigger',
                        ),
                        boxWrapperProps={'style': {'width': '100%'}},
                    ),
                    dmc.PopoverDropdown(
                        dmc.CheckboxGroup(
                            id='oo-wowy-players',
                            value=[],
                            children=[],
                        ),
                        className='oo-wowy-popover-dropdown',
                    ),
                ],
                id='oo-wowy-popover',
                width='max-content',
                position='bottom-start',
                shadow='md',
                radius='md',
                withinPortal=True,
                keepMounted=True,
                middlewares={'flip': True, 'shift': True},
            ),
        ],
        id='oo-wowy-players-wrap',
        className='oo-wowy-picker-wrap',
    )

    initial_applied = {
        'league': league,
        'season': season_id,
        'game_type': 'REGULAR',
        'team': None,
        'opponent': OPPONENT_ALL,
        'stadium': STADIUM_ALL,
        'site': SITE_ALL,
        'nonce': 0,
        'ok': True,
    }

    return dmc.Stack(
        [
            dcc.Store(id='oo-filter-pack-sync'),
            dcc.Store(id='oo-sizer-sync'),
            dcc.Store(id='oo-wowy-sizer-sync'),
            dcc.Store(id='oo-intent', data=None, storage_type='memory'),
            dcc.Store(id='oo-chrome-candidate', data=None, storage_type='memory'),
            dcc.Store(id='oo-job', data=None, storage_type='memory'),
            dcc.Store(id='oo-scope-candidate', data=None, storage_type='memory'),
            dcc.Store(id='oo-scope-store', data=None, storage_type='memory'),
            dcc.Store(id='oo-sort', data=None, storage_type='memory'),
            dcc.Store(id='oo-wowy-sort', data=None, storage_type='memory'),
            dcc.Store(id='oo-applied', data=initial_applied, storage_type='memory'),
            dcc.Store(id='oo-opponent-width', data=[OPPONENT_ALL_LABEL]),
            dcc.Store(id='oo-refresh-seq', data=0, storage_type='memory'),
            dcc.Store(id='oo-tab-versions', data={}, storage_type='memory'),
            dcc.Store(id='oo-tab1-fetch', data=None, storage_type='memory'),
            dcc.Store(id='oo-tab2-fetch', data=None, storage_type='memory'),
            dmc.Tabs(
                [
                    dmc.TabsList([
                        dmc.TabsTab(
                            'Roster On/Off',
                            value='tab-roster',
                            leftSection=icon('tabler:arrows-left-right', width=14),
                        ),
                        dmc.TabsTab(
                            'WOWY',
                            value='tab-wowy',
                            leftSection=icon('tabler:layers-intersect', width=14),
                        ),
                    ]),
                    shared_filters,
                    dmc.TabsPanel(
                        dmc.Stack(
                            [
                                dmc.Group(
                                    [
                                        dmc.Switch(
                                            id='oo-played-in',
                                            label='Played-In Games Only',
                                            checked=False,
                                            size='sm',
                                            color='bravesBlue',
                                            ms='auto',
                                        ),
                                    ],
                                    justify='flex-end',
                                    align='center',
                                    w='100%',
                                ),
                                html.Div(on_off_skeleton(), id='oo-tab1-body'),
                            ],
                            gap='sm',
                        ),
                        value='tab-roster',
                    ),
                    dmc.TabsPanel(
                        dmc.Stack(
                            [
                                wowy_picker,
                                dmc.Text(
                                    WOWY_OPP_HINT,
                                    id='oo-wowy-hint',
                                    size='xs',
                                    c='dimmed',
                                ),
                                html.Div(wowy_skeleton(), id='oo-tab2-body'),
                            ],
                            gap='sm',
                        ),
                        value='tab-wowy',
                    ),
                ],
                id='oo-tabs',
                value='tab-roster',
                variant='default',
                keepMounted=True,
                className='braves-clean-tabs braves-clean-tabs-2',
                style={'margin': '0', 'padding': '0', 'borderBottom': 'none'},
            ),
        ],
        gap='md',
    )


_ROSTER_SKELETON_JSON = json.dumps(to_jsonable(on_off_skeleton()))
_WOWY_SKELETON_JSON = json.dumps(to_jsonable(wowy_skeleton()))


def _same_val(left, right):
    a = None if left is None else str(left)
    b = None if right is None else str(right)
    return a == b


def _triggered_id():
    try:
        return ctx.triggered_id if ctx.triggered else None
    except Exception:
        return None


def _triggered_list():
    try:
        return list(ctx.triggered or [])
    except Exception:
        return []


def _visibility(visible):
    return {} if visible else {'display': 'none'}


def _wowy_picker_groups(meta, players_own, players_opp):
    own_items = list(players_own or [])
    opp_items = list(players_opp or [])
    if not own_items and not opp_items:
        return []
    team_name = str((meta or {}).get('team_name') or 'Team')
    opp_name = str((meta or {}).get('opponent_name') or 'Opponent')
    if opp_items and opp_name == team_name:
        opp_name = f'{opp_name} (Opp)'

    def _group_col(heading, items):
        return dmc.Stack(
            [
                dmc.Text(heading, size='xs', fw=700, c='dimmed', className='oo-wowy-group-title'),
                *[
                    dmc.Checkbox(
                        id={'type': 'oo-wowy-cb', 'token': item['value']},
                        value=item['value'],
                        label=item['label'],
                        size='xs',
                    )
                    for item in items
                ],
            ],
            gap=6,
            className='oo-wowy-group-col',
        )

    groups = []
    if own_items:
        groups.append(_group_col(team_name, own_items))
    if opp_items:
        groups.append(_group_col(opp_name, opp_items))
    if len(groups) == 2:
        return dmc.SimpleGrid(
            groups,
            cols={'base': 1, 'sm': 2},
            spacing='sm',
            verticalSpacing='xs',
            className='oo-wowy-popover-grid',
        )
    return groups[0]


# 0. Admin-only manual refresh for latest seasons
@callback(
    Output('oo-refresh-seq', 'data'),
    Input('oo-admin-refresh', 'n_clicks'),
    State('oo-league', 'value'),
    State('oo-season', 'value'),
    State('oo-refresh-seq', 'data'),
    prevent_initial_call=True,
)
@require_admin()
def refresh_on_off_season(n_clicks, league, season_id, seq):
    if not n_clicks:
        raise PreventUpdate
    org_id = organization_for_league(league or LEAGUE_PLG)
    if not org_id or not season_id or not is_latest_season(org_id, season_id):
        raise PreventUpdate
    try:
        ensure_latest_season_synced(org_id, season_id, force=True)
    except Exception:
        log_unexpected.exception('on/off admin refresh failed %s %s', league, season_id)
    return int(seq or 0) + 1


# 1. Clientside intent capture + immediate skeleton paint
clientside_callback(
    """
    function(league, season, gameType, team, opponent, stadium, site, refreshSeq, prevIntent, applied) {
        var skip = window.dash_clientside.no_update;
        function same(a, b) {
            var left = a == null ? null : String(a);
            var right = b == null ? null : String(b);
            return left === right;
        }
        var cctx = window.dash_clientside.callback_context;
        var triggeredIds = [];
        if (cctx && Array.isArray(cctx.triggered)) {
            for (var t = 0; t < cctx.triggered.length; t += 1) {
                var pid = cctx.triggered[t] && cctx.triggered[t].prop_id;
                if (pid) {
                    triggeredIds.push(String(pid).split('.')[0]);
                }
            }
        }
        var isManualRefresh = triggeredIds.indexOf('oo-refresh-seq') !== -1;
        var currentById = {
            'oo-league': league,
            'oo-season': season,
            'oo-game-type': gameType,
            'oo-team': team,
            'oo-opponent': opponent,
            'oo-stadium': stadium,
            'oo-site': site
        };
        var pending = window.dash_clientside && window.dash_clientside._ooPendingSync;
        if (!isManualRefresh && pending && pending.targets && triggeredIds.length) {
            var allMatched = true;
            for (var p = 0; p < triggeredIds.length; p += 1) {
                var tid = triggeredIds[p];
                if (
                    !Object.prototype.hasOwnProperty.call(pending.targets, tid)
                    || !same(currentById[tid], pending.targets[tid])
                ) {
                    allMatched = false;
                    break;
                }
            }
            if (allMatched) {
                for (var q = 0; q < triggeredIds.length; q += 1) {
                    delete pending.targets[triggeredIds[q]];
                }
                if (!Object.keys(pending.targets).length) {
                    window.dash_clientside._ooPendingSync = null;
                }
                return [skip, skip, skip];
            }
            window.dash_clientside._ooPendingSync = null;
        }
        var prevNonce = prevIntent && typeof prevIntent.nonce === 'number' ? prevIntent.nonce : 0;
        var appliedNonce = applied && typeof applied.nonce === 'number' ? applied.nonce : -1;
        var memApplied = window.dash_clientside && window.dash_clientside._ooApplied;
        var memNonce = memApplied && typeof memApplied.nonce === 'number' ? memApplied.nonce : -1;
        var effectiveApplied = (memApplied && memNonce >= appliedNonce) ? memApplied : applied;
        var effNonce = effectiveApplied && typeof effectiveApplied.nonce === 'number' ? effectiveApplied.nonce : -1;
        var baseline = (effectiveApplied && effectiveApplied.ok !== false && effNonce >= prevNonce)
            ? effectiveApplied
            : prevIntent;
        if (
            !isManualRefresh
            && baseline
            && same(league, baseline.league)
            && same(season, baseline.season)
            && same(gameType, baseline.game_type)
            && same(team, baseline.team)
            && same(opponent, baseline.opponent)
            && same(stadium, baseline.stadium)
            && same(site, baseline.site)
        ) {
            return [skip, skip, skip];
        }
        var triggered = triggeredIds.length ? triggeredIds[0] : '';
        var nextIntent = {
            league: league,
            season: season,
            game_type: gameType,
            team: team,
            opponent: opponent,
            stadium: stadium,
            site: site,
            nonce: prevNonce + 1,
            triggered: triggered
        };
        return [nextIntent, __OO_ROSTER_SKELETON__, __OO_WOWY_SKELETON__];
    }
    """
    .replace('__OO_ROSTER_SKELETON__', _ROSTER_SKELETON_JSON)
    .replace('__OO_WOWY_SKELETON__', _WOWY_SKELETON_JSON),
    Output('oo-intent', 'data'),
    Output('oo-tab1-body', 'children', allow_duplicate=True),
    Output('oo-tab2-body', 'children', allow_duplicate=True),
    Input('oo-league', 'value'),
    Input('oo-season', 'value'),
    Input('oo-game-type', 'value'),
    Input('oo-team', 'value'),
    Input('oo-opponent', 'value'),
    Input('oo-stadium', 'value'),
    Input('oo-site', 'value'),
    Input('oo-refresh-seq', 'data'),
    State('oo-intent', 'data'),
    State('oo-applied', 'data'),
    prevent_initial_call=True,
)


def _chrome_error_candidate(
    nonce, league, season, game_type, team, opponent, stadium, site, chrome=None, message=ERROR_GAME,
):
    return {
        'nonce': nonce,
        'applied': {
            'league': league or LEAGUE_PLG,
            'season': season,
            'game_type': game_type,
            'team': team,
            'opponent': opponent,
            'stadium': stadium,
            'site': site,
            'nonce': nonce,
            'ok': False,
        },
        'scope_candidate': {
            'nonce': nonce,
            'scope_store': error_scope_store(chrome, message=message),
        },
    }


def _resolve_tab_sort(
    scope_store, active_tab, expected_tab, reset_triggers, sort_type, reset_type, next_fn, current_sort, intent,
):
    """Shared nonce guard, hidden-tab sort reset, and header/reset sort resolution."""
    if scope_store is None:
        raise PreventUpdate
    expected_nonce = int(intent.get('nonce') or 0) if isinstance(intent, dict) else 0
    scope_nonce = int(scope_store.get('nonce') or 0)
    if scope_nonce != expected_nonce:
        raise PreventUpdate

    triggered = _triggered_list()
    trig_id = _triggered_id()
    if active_tab != expected_tab:
        if trig_id in reset_triggers:
            return False, None, None
        raise PreventUpdate

    if isinstance(trig_id, dict) and trig_id.get('type') == sort_type:
        if not triggered or not triggered[0].get('value'):
            raise PreventUpdate
        active_sort = next_fn(current_sort, trig_id.get('card'), trig_id.get('column'))
        return True, active_sort, active_sort
    if isinstance(trig_id, dict) and trig_id.get('type') == reset_type:
        if not triggered or not triggered[0].get('value'):
            raise PreventUpdate
        return True, None, None
    if trig_id in reset_triggers:
        return True, None, None
    return True, no_update, current_sort


def _denied_chrome_candidate(
    intent, league, season, game_type, team, opponent, stadium, site, applied,
):
    nonce = int(intent.get('nonce') or 0) if isinstance(intent, dict) else 0
    return _chrome_error_candidate(
        nonce, league, season, game_type, team, opponent, stadium, site,
        message=_DENIAL,
    )


def _denied_job_candidate(job, intent=None):
    job_nonce = int(job.get('nonce') or 0) if isinstance(job, dict) else 0
    return {'nonce': job_nonce, 'scope_store': error_scope_store(None, message=_DENIAL)}


def _denied_tab_output(*_args, **_kwargs):
    return no_update, error_alert(_DENIAL), no_update


# 2. Server Stage 1 (Chrome): schedule metadata only, zero PBP/lineup walks
@callback(
    Output('oo-chrome-candidate', 'data'),
    Input('oo-intent', 'data'),
    State('oo-league', 'value'),
    State('oo-season', 'value'),
    State('oo-game-type', 'value'),
    State('oo-team', 'value'),
    State('oo-opponent', 'value'),
    State('oo-stadium', 'value'),
    State('oo-site', 'value'),
    State('oo-applied', 'data'),
)
@require_admin(on_denied=_denied_chrome_candidate)
def apply_on_off_chrome(
    intent, league, season, game_type, team, opponent, stadium, site, applied,
):
    if isinstance(intent, dict):
        nonce = int(intent.get('nonce') or 0)
        in_league = intent.get('league')
        in_season = intent.get('season')
        in_type = intent.get('game_type')
        in_team = intent.get('team')
        in_opp = intent.get('opponent')
        in_stadium = intent.get('stadium')
        in_site = intent.get('site')
        triggered = intent.get('triggered') or ''
    else:
        nonce = 0
        in_league = league
        in_season = season
        in_type = game_type
        in_team = team
        in_opp = opponent
        in_stadium = stadium
        in_site = site
        triggered = ''

    has_applied = isinstance(applied, dict) and applied.get('team') is not None
    league_changed = triggered == 'oo-league' or (
        has_applied and not _same_val(in_league, applied.get('league'))
    )
    season_changed = triggered == 'oo-season' or (
        has_applied and not _same_val(in_season, applied.get('season'))
    )
    type_changed = triggered == 'oo-game-type' or (
        has_applied and not _same_val(in_type, applied.get('game_type'))
    )
    team_changed = triggered == 'oo-team' or (
        has_applied and not _same_val(in_team, applied.get('team'))
    )

    req_season = None if league_changed else in_season
    req_type = None if (league_changed or season_changed) else in_type
    reset = bool(league_changed or season_changed)
    req_team = None if reset else in_team
    req_opp = OPPONENT_ALL if (reset or type_changed or team_changed) else (in_opp or OPPONENT_ALL)
    req_stadium = STADIUM_ALL if (reset or type_changed) else (in_stadium or STADIUM_ALL)
    req_site = SITE_ALL if (reset or type_changed) else (in_site or SITE_ALL)

    try:
        resolved = on_off_chrome(
            in_league or LEAGUE_PLG,
            season_id=req_season,
            game_type=req_type,
            team=req_team,
            opponent=req_opp,
            stadium=req_stadium,
            site=req_site,
            reset=reset,
        )
    except Exception:
        log_unexpected.exception('on/off chrome callback failed')
        return _chrome_error_candidate(
            nonce, in_league, in_season, in_type, in_team, in_opp, in_stadium, in_site,
        )

    chrome = resolved['chrome']
    if not resolved.get('ok'):
        return _chrome_error_candidate(
            nonce, in_league, in_season, in_type, in_team, in_opp, in_stadium, in_site,
            chrome=chrome, message=resolved.get('message') or ERROR_GAME,
        )

    chosen_league = chrome.get('league') or in_league or LEAGUE_PLG
    chosen_season = chrome.get('season_id')
    chosen_type = chrome.get('game_type')
    chosen_team = chrome.get('team')
    chosen_opp = chrome.get('opponent') or OPPONENT_ALL
    chosen_stadium = chrome.get('stadium') or STADIUM_ALL
    chosen_site = chrome.get('site') or SITE_ALL

    candidate = {
        'nonce': nonce,
        'season_data': chrome.get('seasons') or [],
        'game_type_data': chrome.get('game_types') or [],
        'game_type_style': _visibility(chrome.get('game_type_visible')),
        'team_data': chrome.get('team_options') or [],
        'team_style': _visibility(chrome.get('team_visible')),
        'opponent_data': chrome.get('opponent_options') or [{'label': OPPONENT_ALL_LABEL, 'value': OPPONENT_ALL}],
        'opponent_style': _visibility(chrome.get('opponent_visible')),
        'opponent_width': chrome.get('opponent_width_labels') or [OPPONENT_ALL_LABEL],
        'stadium_data': chrome.get('stadium_options') or [{'label': STADIUM_ALL_LABEL, 'value': STADIUM_ALL}],
        'stadium_style': _visibility(chrome.get('stadium_visible')),
        'applied': {
            'league': chosen_league,
            'season': chosen_season,
            'game_type': chosen_type,
            'team': chosen_team,
            'opponent': chosen_opp,
            'stadium': chosen_stadium,
            'site': chosen_site,
            'nonce': nonce,
            'ok': True,
        },
    }
    if not _same_val(chosen_season, in_season):
        candidate['season_value'] = chosen_season
    if not _same_val(chosen_type, in_type):
        candidate['game_type_value'] = chosen_type
    if not _same_val(chosen_team, in_team):
        candidate['team_value'] = chosen_team
    if not _same_val(chosen_opp, in_opp):
        candidate['opponent_value'] = chosen_opp
    if not _same_val(chosen_stadium, in_stadium):
        candidate['stadium_value'] = chosen_stadium
    if not _same_val(chosen_site, in_site):
        candidate['site_value'] = chosen_site

    if chosen_team is None:
        candidate['scope_candidate'] = {
            'nonce': nonce,
            'scope_store': empty_team_scope_store(chrome),
        }
        return candidate

    cached_store = resolved.get('cached_scope_store')
    if isinstance(cached_store, dict):
        candidate['scope_candidate'] = {
            'nonce': nonce,
            'scope_store': dict(cached_store),
        }
        return candidate

    candidate['job'] = {
        'league': chosen_league,
        'season_id': chosen_season,
        'game_type': chosen_type,
        'team': chosen_team,
        'opponent': chosen_opp,
        'stadium': chosen_stadium,
        'site': chosen_site,
        'nonce': nonce,
    }
    return candidate


# 3. Clientside Stage 1 commit (nonce-gated forwarder; normalized filter values use set_props to keep graph acyclic)
clientside_callback(
    """
    function(candidate, intent) {
        var skip = window.dash_clientside.no_update;
        var keys = [
            'season_data',
            'game_type_data', 'game_type_style',
            'team_data', 'team_style',
            'opponent_data', 'opponent_style', 'opponent_width',
            'stadium_data', 'stadium_style',
            'applied', 'job', 'scope_candidate'
        ];
        var expectedNonce = (intent && typeof intent.nonce === 'number') ? intent.nonce : 0;
        if (!candidate || candidate.nonce !== expectedNonce) {
            return keys.map(function () { return skip; });
        }
        if (Object.prototype.hasOwnProperty.call(candidate, 'applied') && candidate.applied) {
            window.dash_clientside._ooApplied = candidate.applied;
        }
        var valueUpdates = [];
        var valueMap = [
            ['season_value', 'oo-season'],
            ['game_type_value', 'oo-game-type'],
            ['team_value', 'oo-team'],
            ['opponent_value', 'oo-opponent'],
            ['stadium_value', 'oo-stadium'],
            ['site_value', 'oo-site']
        ];
        for (var i = 0; i < valueMap.length; i += 1) {
            var k = valueMap[i][0];
            if (Object.prototype.hasOwnProperty.call(candidate, k)) {
                valueUpdates.push([valueMap[i][1], candidate[k]]);
            }
        }
        if (valueUpdates.length && typeof window.dash_clientside.set_props === 'function') {
            var commitNonce = candidate.nonce;
            var targets = {};
            for (var m = 0; m < valueUpdates.length; m += 1) {
                targets[valueUpdates[m][0]] = valueUpdates[m][1];
            }
            window.dash_clientside._ooPendingSync = {nonce: commitNonce, targets: targets};
            window.setTimeout(function () {
                var cur = window.dash_clientside && window.dash_clientside._ooApplied;
                if (cur && typeof cur.nonce === 'number' && cur.nonce !== commitNonce) {
                    return;
                }
                for (var j = 0; j < valueUpdates.length; j += 1) {
                    window.dash_clientside.set_props(valueUpdates[j][0], {value: valueUpdates[j][1]});
                }
            }, 0);
        }
        return keys.map(function (k) {
            return Object.prototype.hasOwnProperty.call(candidate, k) ? candidate[k] : skip;
        });
    }
    """,
    Output('oo-season', 'data'),
    Output('oo-game-type', 'data'),
    Output('oo-game-type-wrap', 'style'),
    Output('oo-team', 'data'),
    Output('oo-team-cluster', 'style'),
    Output('oo-opponent', 'data'),
    Output('oo-opponent-cluster', 'style'),
    Output('oo-opponent-width', 'data'),
    Output('oo-stadium', 'data'),
    Output('oo-stadium-cluster', 'style'),
    Output('oo-applied', 'data'),
    Output('oo-job', 'data'),
    Output('oo-scope-candidate', 'data', allow_duplicate=True),
    Input('oo-chrome-candidate', 'data'),
    State('oo-intent', 'data'),
    prevent_initial_call=True,
)


# 4. Server Stage 2 (Scope): PBP downloads, lineup walks, and aggregation
@callback(
    Output('oo-scope-candidate', 'data', allow_duplicate=True),
    Input('oo-job', 'data'),
    State('oo-intent', 'data'),
    prevent_initial_call=True,
)
@require_admin(on_denied=_denied_job_candidate)
def run_on_off_job(job, intent=None):
    if not isinstance(job, dict):
        raise PreventUpdate
    expected_nonce = int(intent.get('nonce') or 0) if isinstance(intent, dict) else 0
    job_nonce = int(job.get('nonce') or 0)
    if job_nonce != expected_nonce:
        raise PreventUpdate
    try:
        result = compile_on_off_scope(
            job.get('league') or LEAGUE_PLG,
            season_id=job.get('season_id'),
            game_type=job.get('game_type'),
            team=job.get('team'),
            opponent=job.get('opponent') or OPPONENT_ALL,
            stadium=job.get('stadium') or STADIUM_ALL,
            site=job.get('site') or SITE_ALL,
        )
        scope_store = dict(result['scope_store'])
    except Exception:
        log_unexpected.exception('on/off scope job failed')
        scope_store = error_scope_store(None, message=ERROR_GAME)
    return {'nonce': job_nonce, 'scope_store': scope_store}


# 5. Clientside Stage 2 commit: nonce gate + atomic oo-wowy-players.value reconciliation
clientside_callback(
    """
    function(candidate, intent, prevScope, currentWowy) {
        var skip = window.dash_clientside.no_update;
        var expectedNonce = (intent && typeof intent.nonce === 'number') ? intent.nonce : 0;
        if (!candidate || !candidate.scope_store || candidate.nonce !== expectedNonce) {
            return [skip, skip];
        }
        var nextStore = Object.assign({}, candidate.scope_store, {nonce: candidate.nonce});
        var prevMeta = (prevScope && prevScope.meta) ? prevScope.meta : null;
        var nextMeta = nextStore.meta || {};
        function same(a, b) {
            return (a == null ? null : String(a)) === (b == null ? null : String(b));
        }
        var clearWowy = (
            !prevMeta
            || !same(prevMeta.league, nextMeta.league)
            || !same(prevMeta.season_id, nextMeta.season_id)
            || !same(prevMeta.game_type, nextMeta.game_type)
            || !same(prevMeta.team, nextMeta.team)
        );
        var currentList = Array.isArray(currentWowy) ? currentWowy : [];
        var nextWowy;
        if (clearWowy || nextMeta.status !== 'ok') {
            nextWowy = [];
        } else {
            var singleOpp = nextMeta.opponent != null && String(nextMeta.opponent) !== '__OPPONENT_ALL__';
            var validOwn = {};
            var validOpp = {};
            (nextStore.players_own || []).forEach(function (it) {
                if (it && it.value) { validOwn[String(it.value)] = true; }
            });
            if (singleOpp) {
                (nextStore.players_opp || []).forEach(function (it) {
                    if (it && it.value) { validOpp[String(it.value)] = true; }
                });
            }
            nextWowy = [];
            var seen = {};
            for (var i = 0; i < currentList.length && nextWowy.length < 4; i += 1) {
                var tok = String(currentList[i] || '');
                if (seen[tok]) { continue; }
                if (validOwn[tok] || validOpp[tok]) {
                    seen[tok] = true;
                    nextWowy.push(tok);
                }
            }
        }
        var wowyChanged = nextWowy.length !== currentList.length;
        if (!wowyChanged) {
            for (var j = 0; j < nextWowy.length; j += 1) {
                if (nextWowy[j] !== currentList[j]) {
                    wowyChanged = true;
                    break;
                }
            }
        }
        return [nextStore, wowyChanged ? nextWowy : skip];
    }
    """.replace('__OPPONENT_ALL__', OPPONENT_ALL),
    Output('oo-scope-store', 'data'),
    Output('oo-wowy-players', 'value', allow_duplicate=True),
    Input('oo-scope-candidate', 'data'),
    State('oo-intent', 'data'),
    State('oo-scope-store', 'data'),
    State('oo-wowy-players', 'value'),
    prevent_initial_call=True,
)


# 6. Server scope chrome sync: sole owner of oo-stamp, oo-sync-warning, oo-refresh-wrap, oo-wowy-hint, checkbox group children, popover disabled
@callback(
    Output('oo-stamp', 'children'),
    Output('oo-sync-warning', 'children'),
    Output('oo-refresh-wrap', 'style'),
    Output('oo-wowy-hint', 'style'),
    Output('oo-wowy-players', 'children'),
    Output('oo-wowy-popover', 'disabled'),
    Input('oo-scope-store', 'data'),
    prevent_initial_call=True,
)
@require_admin()
def sync_scope_chrome(scope_store):
    if not isinstance(scope_store, dict):
        raise PreventUpdate
    meta = scope_store.get('meta') or {}
    players_own = scope_store.get('players_own') or []
    players_opp = scope_store.get('players_opp') or []
    single_opponent = bool(meta.get('opponent') and str(meta.get('opponent')) != OPPONENT_ALL)
    stamp_node = last_update_line(meta.get('stamp') or 'Last Update: —')
    warning_node = _sync_warning_alert(meta.get('sync_warning'))
    refresh_style = _refresh_wrap_style(meta.get('league'), meta.get('season_id'))
    hint_style = {'display': 'none'} if single_opponent else {}
    groups = _wowy_picker_groups(meta, players_own, players_opp)
    disabled = len(players_own) == 0
    return stamp_node, warning_node, refresh_style, hint_style, groups, disabled


# 7. Clientside React-native checkbox disabled state at 4 selections
clientside_callback(
    """
    function(selected, _children, cbIds) {
        var ids = Array.isArray(cbIds) ? cbIds : [];
        var picked = {};
        var list = Array.isArray(selected) ? selected : [];
        for (var i = 0; i < list.length; i += 1) {
            picked[String(list[i])] = true;
        }
        var atLimit = list.length >= 4;
        return ids.map(function (item) {
            var tok = item && item.token ? String(item.token) : '';
            return atLimit && !picked[tok];
        });
    }
    """,
    Output({'type': 'oo-wowy-cb', 'token': ALL}, 'disabled'),
    Input('oo-wowy-players', 'value'),
    Input('oo-wowy-players', 'children'),
    State({'type': 'oo-wowy-cb', 'token': ALL}, 'id'),
    prevent_initial_call=True,
)


# 8. Clientside WOWY trigger pills, clear visibility, max-4 clamping, and immediate card skeleton
clientside_callback(
    """
    function(selectedValues, scopeStore, activeTab) {
        var skip = window.dash_clientside.no_update;
        var raw = Array.isArray(selectedValues) ? selectedValues : [];
        var clamped = raw.slice(0, 4);
        if (raw.length > 4 && window.dash_clientside && typeof window.dash_clientside.set_props === 'function') {
            window.setTimeout(function () {
                window.dash_clientside.set_props('oo-wowy-players', {value: clamped});
            }, 0);
        }

        if (window.dash_clientside && window.dash_clientside.wowy_picker) {
            window.dash_clientside.wowy_picker._selected = clamped.slice();
        }

        var store = scopeStore && typeof scopeStore === 'object' ? scopeStore : {};
        var own = Array.isArray(store.players_own) ? store.players_own : [];
        var opp = Array.isArray(store.players_opp) ? store.players_opp : [];
        var labelMap = {};
        own.concat(opp).forEach(function (item) {
            if (item && item.value) {
                labelMap[String(item.value)] = String(item.label || item.value);
            }
        });

        var hasLoaded = Boolean(store.meta && store.meta.status);
        var hasOkScope = Boolean(store.meta && store.meta.status === 'ok');
        var noPlayers = hasLoaded && own.length === 0;
        var triggerCls = noPlayers ? 'oo-wowy-trigger is-disabled' : 'oo-wowy-trigger';

        var pillsChildren;
        if (!clamped.length) {
            pillsChildren = {
                namespace: 'dash_html_components',
                type: 'Span',
                props: {
                    className: 'oo-wowy-placeholder',
                    children: noPlayers ? 'No players available' : 'Select 2 to 4 players...'
                }
            };
        } else {
            pillsChildren = clamped.map(function (tok) {
                var key = String(tok);
                var label = labelMap[key] || key;
                return {
                    namespace: 'dash_html_components',
                    type: 'Span',
                    props: {
                        className: 'oo-wowy-pill',
                        children: [
                            label,
                            {
                                namespace: 'dash_html_components',
                                type: 'Button',
                                props: {
                                    type: 'button',
                                    className: 'oo-wowy-pill-remove',
                                    'data-token': key,
                                    'aria-label': 'Remove ' + label,
                                    children: '×'
                                }
                            }
                        ]
                    }
                };
            });
        }

        var playersTriggered = false;
        var cctx = window.dash_clientside.callback_context;
        if (cctx && Array.isArray(cctx.triggered)) {
            for (var t = 0; t < cctx.triggered.length; t += 1) {
                var pid = String((cctx.triggered[t] && cctx.triggered[t].prop_id) || '');
                if (pid.indexOf('oo-wowy-players.') === 0) {
                    playersTriggered = true;
                    break;
                }
            }
        }
        var tab2Out = (
            playersTriggered
            && activeTab === 'tab-wowy'
            && hasOkScope
            && clamped.length >= 2
            && clamped.length <= 4
        ) ? __OO_WOWY_SKELETON__ : skip;

        var clearStyle = {display: clamped.length ? 'inline-flex' : 'none'};
        return [pillsChildren, clearStyle, triggerCls, tab2Out];
    }
    """.replace('__OO_WOWY_SKELETON__', _WOWY_SKELETON_JSON),
    Output('oo-wowy-trigger-pills', 'children'),
    Output('oo-wowy-clear', 'style'),
    Output('oo-wowy-trigger', 'className'),
    Output('oo-tab2-body', 'children', allow_duplicate=True),
    Input('oo-wowy-players', 'value'),
    Input('oo-scope-store', 'data'),
    State('oo-tabs', 'value'),
    prevent_initial_call=True,
)


# 8b. Clientside dirty-tab router: revisit an unchanged tab in <50ms with 0 HTTP calls
clientside_callback(
    """
    function(activeTab, scopeStore, playedIn, selectedValues, tabVersions) {
        var skip = window.dash_clientside.no_update;
        if (!scopeStore || !scopeStore.meta) {
            return [skip, skip];
        }
        var meta = scopeStore.meta || {};
        var keyStr = Array.isArray(scopeStore.scope_key) ? scopeStore.scope_key.join('|') : '';
        var base = keyStr + '|' + String(meta.data_version || 0) + '|' + String(scopeStore.nonce || 0) + '|' + String(meta.status || '');
        var versions = (tabVersions && typeof tabVersions === 'object') ? tabVersions : {};
        if (activeTab === 'tab-roster') {
            var fp1 = base + '|' + (playedIn ? '1' : '0');
            if (versions['tab-roster'] === fp1) {
                return [skip, skip];
            }
            return [{fp: fp1, nonce: Date.now()}, skip];
        }
        if (activeTab === 'tab-wowy') {
            var sel = Array.isArray(selectedValues) ? selectedValues.join(',') : '';
            var fp2 = base + '|' + sel;
            if (versions['tab-wowy'] === fp2) {
                return [skip, skip];
            }
            return [skip, {fp: fp2, nonce: Date.now()}];
        }
        return [skip, skip];
    }
    """,
    Output('oo-tab1-fetch', 'data'),
    Output('oo-tab2-fetch', 'data'),
    Input('oo-tabs', 'value'),
    State('oo-scope-store', 'data'),
    State('oo-played-in', 'checked'),
    State('oo-wowy-players', 'value'),
    State('oo-tab-versions', 'data'),
    prevent_initial_call=True,
)


# 9. Tab 1 Roster On/Off render & synced sort callback (sole owner of oo-sort)
@callback(
    Output('oo-sort', 'data'),
    Output('oo-tab1-body', 'children', allow_duplicate=True),
    Output('oo-tab-versions', 'data', allow_duplicate=True),
    Input('oo-scope-store', 'data'),
    Input('oo-played-in', 'checked'),
    Input('oo-tab1-fetch', 'data'),
    Input({'type': 'oo-sort-th', 'card': ALL, 'column': ALL}, 'n_clicks'),
    Input({'type': 'oo-sort-reset', 'index': ALL}, 'n_clicks'),
    State('oo-tabs', 'value'),
    State('oo-sort', 'data'),
    State('oo-intent', 'data'),
    State('oo-tab-versions', 'data'),
    prevent_initial_call=True,
)
@require_admin(on_denied=_denied_tab_output)
def render_tab1_roster(
    scope_store, played_in, _tab_fetch, _sort_clicks, _reset_clicks,
    active_tab='tab-roster', current_sort=None, intent=None, tab_versions=None,
):
    is_active, sort_out, active_sort = _resolve_tab_sort(
        scope_store, active_tab, 'tab-roster', ('oo-scope-store',),
        'oo-sort-th', 'oo-sort-reset', next_on_off_sort, current_sort, intent,
    )
    if not is_active:
        return sort_out, no_update, no_update

    meta = scope_store.get('meta') or {}
    status = meta.get('status')
    if status == 'error':
        return sort_out, error_alert(meta.get('message') or ERROR_GAME), no_update
    next_versions = dict(tab_versions or {})
    next_versions['tab-roster'] = _oo_tab_fingerprint(
        scope_store, 'tab-roster', played_in=played_in,
    )
    if status == 'empty':
        return (
            sort_out,
            empty_state(meta.get('message') or EMPTY_TEAM_STATS, meta.get('next_step') or ''),
            next_versions,
        )

    data = get_scope_data(scope_store)
    if data is None:
        return sort_out, error_alert(ERROR_GAME), no_update

    rows = data.get('roster_played_in') if played_in else data.get('roster_all')
    if not rows:
        return sort_out, empty_state(EMPTY_LINEUPS, ''), next_versions

    ordered = sort_roster_rows(rows, active_sort)
    return sort_out, render_roster_on_off_view(meta, ordered, active_sort), next_versions


# 10. Tab 2 WOWY render & synced sort callback (sole owner of oo-wowy-sort)
@callback(
    Output('oo-wowy-sort', 'data'),
    Output('oo-tab2-body', 'children', allow_duplicate=True),
    Output('oo-tab-versions', 'data', allow_duplicate=True),
    Input('oo-scope-store', 'data'),
    Input('oo-wowy-players', 'value'),
    Input('oo-tab2-fetch', 'data'),
    Input({'type': 'oo-wowy-sort-th', 'card': ALL, 'column': ALL}, 'n_clicks'),
    Input({'type': 'oo-wowy-sort-reset', 'index': ALL}, 'n_clicks'),
    State('oo-tabs', 'value'),
    State('oo-wowy-sort', 'data'),
    State('oo-intent', 'data'),
    State('oo-tab-versions', 'data'),
    prevent_initial_call=True,
)
@require_admin(on_denied=_denied_tab_output)
def render_tab2_wowy(
    scope_store, selected_values, _tab_fetch=None,
    _sort_clicks=None, _reset_clicks=None,
    active_tab='tab-wowy', current_sort=None, intent=None, tab_versions=None,
):
    is_active, sort_out, active_sort = _resolve_tab_sort(
        scope_store, active_tab, 'tab-wowy', ('oo-scope-store', 'oo-wowy-players'),
        'oo-wowy-sort-th', 'oo-wowy-sort-reset', next_wowy_sort, current_sort, intent,
    )
    if not is_active:
        return sort_out, no_update, no_update

    meta = scope_store.get('meta') or {}
    status = meta.get('status')
    if status == 'error':
        return sort_out, error_alert(meta.get('message') or ERROR_GAME), no_update
    next_versions = dict(tab_versions or {})
    next_versions['tab-wowy'] = _oo_tab_fingerprint(
        scope_store, 'tab-wowy', selected_values=selected_values,
    )
    if status == 'empty':
        return (
            sort_out,
            empty_state(meta.get('message') or EMPTY_TEAM_STATS, meta.get('next_step') or ''),
            next_versions,
        )

    selected = list(selected_values or [])
    if len(selected) < 2 or len(selected) > 4:
        return sort_out, empty_state(EMPTY_WOWY_SELECT, ''), next_versions

    players_own = scope_store.get('players_own') or []
    players_opp = scope_store.get('players_opp') or []
    valid_own_ids = [item['value'].split(':', 1)[1] for item in players_own if ':' in item.get('value', '')]
    valid_opp_ids = [item['value'].split(':', 1)[1] for item in players_opp if ':' in item.get('value', '')]
    label_map = {
        item['value']: {
            'label': item.get('label') or item['value'],
            'jersey': item.get('jersey') or '',
            'player_name': item.get('player_name') or item.get('label') or item['value'],
            'player_full': item.get('player_full') or item.get('player_name') or item.get('label') or item['value'],
        }
        for item in (players_own + players_opp)
        if isinstance(item, dict) and item.get('value')
    }

    has_opp = any(isinstance(tok, str) and tok.startswith('opp:') for tok in selected)
    source_kind = 'pairs' if has_opp else 'fives'

    data = get_scope_data(scope_store)
    if data is None:
        return sort_out, error_alert(ERROR_GAME), no_update

    buckets = data.get('pairs_buckets') if source_kind == 'pairs' else data.get('fives_buckets')
    wowy_rows = aggregate_wowy_combinations(
        buckets,
        selected,
        valid_own_ids,
        valid_opp_ids,
        meta.get('reg_minutes'),
        source_kind=source_kind,
        label_map=label_map,
    )
    if not wowy_rows:
        return sort_out, empty_state(EMPTY_WOWY_SELECT, ''), next_versions

    ordered = sort_wowy_rows(wowy_rows, active_sort)
    return (
        sort_out,
        render_wowy_view(meta, selected, ordered, source_kind=source_kind, sort_state=active_sort),
        next_versions,
    )


# 11. Clientside select-width probe sync
clientside_callback(
    """
    function(teamOptions, opponentWidthLabels, stadiumOptions) {
        if (window.dash_clientside && window.dash_clientside.filter_pack) {
            window.dash_clientside.filter_pack.fillProbes(
                teamOptions, opponentWidthLabels, stadiumOptions, 'oo', ''
            );
        }
        return null;
    }
    """,
    Output('oo-sizer-sync', 'data'),
    Input('oo-team', 'data'),
    Input('oo-opponent-width', 'data'),
    Input('oo-stadium', 'data'),
)

# 12. Clientside WOWY picker & dropdown width sizer
clientside_callback(
    """
    function(scopeStore, _children) {
        if (window.dash_clientside && window.dash_clientside.wowy_picker) {
            window.dash_clientside.wowy_picker.sizeWowyPicker(scopeStore);
        }
        return null;
    }
    """,
    Output('oo-wowy-sizer-sync', 'data'),
    Input('oo-scope-store', 'data'),
    Input('oo-wowy-players', 'children'),
)

# 13. Clientside filter-pack wrap sync
clientside_callback(
    """
    function(_gameTypes, _teams, _opponents, _stadiums, _body) {
        if (window.dash_clientside && window.dash_clientside.filter_pack) {
            window.dash_clientside.filter_pack.sync();
        }
        return null;
    }
    """,
    Output('oo-filter-pack-sync', 'data'),
    Input('oo-game-type', 'data'),
    Input('oo-team', 'data'),
    Input('oo-opponent', 'data'),
    Input('oo-stadium', 'data'),
    Input('oo-tab1-body', 'children'),
)
