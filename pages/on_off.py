# -*- coding: utf-8 -*-
"""Standalone On/Off & WOWY analysis page (/on-off)."""
import json

import dash
from dash import ALL, Input, Output, State, callback, clientside_callback, ctx, dcc, html, no_update
from dash.exceptions import PreventUpdate
import dash_mantine_components as dmc

from domain.on_off import (
    aggregate_wowy_combinations,
    next_on_off_sort,
    reconcile_wowy_selection,
    sort_roster_rows,
)
from domain.schedule_filters import LEAGUE_OPTIONS, LEAGUE_PLG, default_season_id, selectable_season_options
from synergy_inbounder.logs import unexpected as log_unexpected
from synergy_reporter.on_off import (
    EMPTY_LINEUPS,
    EMPTY_TEAM_STATS,
    EMPTY_WOWY_SELECT,
    ERROR_GAME,
    OPPONENT_ALL,
    SITE_ALL,
    STADIUM_ALL,
    WOWY_OPP_HINT,
    build_on_off_scope,
    get_scope_data,
)
from synergy_reporter.team_season import OPPONENT_ALL_LABEL, SITE_OPTIONS, STADIUM_ALL_LABEL
from ui.components import filter_cluster, last_update_line, sized_select, to_jsonable
from ui.tables.on_off_cards import render_roster_on_off_view, render_wowy_view
from ui_kit import empty_state, error_alert, filter_control, icon

dash.register_page(__name__, name='Splashboard TFB | On/Off', top_nav=True, path='/on-off')


def on_off_skeleton():
    """Card-shaped loading skeleton for On/Off panes."""
    return dmc.Stack(
        [
            dmc.Paper(
                dmc.Stack(
                    [
                        dmc.Skeleton(height=12, width=160, radius='sm'),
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
                className='braves-card-wrapper',
            )
            for _ in range(3)
        ],
        gap='sm',
    )


def layout():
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
            html.Div(last_update_line('Last Update: —'), id='oo-stamp'),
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

    return dmc.Stack(
        [
            dcc.Store(id='oo-filter-pack-sync'),
            dcc.Store(id='oo-sizer-sync'),
            dcc.Store(id='oo-scope-store', data=None, storage_type='memory'),
            dcc.Store(id='oo-sort', data=None, storage_type='memory'),
            dcc.Store(id='oo-applied', data=None, storage_type='memory'),
            dcc.Store(id='oo-opponent-width', data=[OPPONENT_ALL_LABEL]),
            dmc.Tabs(
                [
                    dmc.TabsList([
                        dmc.TabsTab(
                            'Roster On/Off',
                            value='tab-roster',
                            leftSection=icon('tabler:arrows-left-right', width=14),
                        ),
                        dmc.TabsTab(
                            'Combinations (WOWY)',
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
                                dmc.MultiSelect(
                                    id='oo-wowy-players',
                                    label='Players (2–4)',
                                    placeholder='Select 2 to 4 players...',
                                    data=[],
                                    value=[],
                                    maxValues=4,
                                    searchable=True,
                                    clearable=True,
                                    size='sm',
                                    radius='md',
                                    comboboxProps={'withinPortal': True},
                                ),
                                dmc.Text(
                                    WOWY_OPP_HINT,
                                    id='oo-wowy-hint',
                                    size='xs',
                                    c='dimmed',
                                ),
                                html.Div(on_off_skeleton(), id='oo-tab2-body'),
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


_SKELETON_JSON = json.dumps(to_jsonable(on_off_skeleton()))

# 1. Clientside skeleton trigger with oo-applied echo guard
clientside_callback(
    """
    function(league, season, gameType, team, opponent, stadium, site, applied) {
        var skip = window.dash_clientside.no_update;
        function same(a, b) {
            var left = a == null ? null : String(a);
            var right = b == null ? null : String(b);
            return left === right;
        }
        if (
            applied
            && same(league, applied.league)
            && same(season, applied.season)
            && same(gameType, applied.game_type)
            && same(team, applied.team)
            && same(opponent, applied.opponent)
            && same(stadium, applied.stadium)
            && same(site, applied.site)
        ) {
            return [skip, skip];
        }
        return [__OO_SKELETON__, __OO_SKELETON__];
    }
    """.replace('__OO_SKELETON__', _SKELETON_JSON),
    Output('oo-tab1-body', 'children', allow_duplicate=True),
    Output('oo-tab2-body', 'children', allow_duplicate=True),
    Input('oo-league', 'value'),
    Input('oo-season', 'value'),
    Input('oo-game-type', 'value'),
    Input('oo-team', 'value'),
    Input('oo-opponent', 'value'),
    Input('oo-stadium', 'value'),
    Input('oo-site', 'value'),
    State('oo-applied', 'data'),
    prevent_initial_call=True,
)


def _same_val(left, right):
    a = None if left is None else str(left)
    b = None if right is None else str(right)
    return a == b


def _applied_matches(applied, league, season, game_type, team, opponent, stadium, site):
    if not isinstance(applied, dict):
        return False
    return (
        _same_val(league, applied.get('league'))
        and _same_val(season, applied.get('season'))
        and _same_val(game_type, applied.get('game_type'))
        and _same_val(team, applied.get('team'))
        and _same_val(opponent, applied.get('opponent'))
        and _same_val(stadium, applied.get('stadium'))
        and _same_val(site, applied.get('site'))
    )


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


def _wowy_picker_data(meta, players_own, players_opp):
    if players_opp:
        return [
            {'group': (meta or {}).get('team_name') or 'Team', 'items': list(players_own or [])},
            {'group': (meta or {}).get('opponent_name') or 'Opponent', 'items': list(players_opp or [])},
        ]
    return list(players_own or [])


# 2. Scope loader callback
@callback(
    Output('oo-season', 'data'),
    Output('oo-season', 'value'),
    Output('oo-game-type', 'data'),
    Output('oo-game-type', 'value'),
    Output('oo-game-type-wrap', 'style'),
    Output('oo-team', 'data'),
    Output('oo-team', 'value'),
    Output('oo-team-cluster', 'style'),
    Output('oo-opponent', 'data'),
    Output('oo-opponent', 'value'),
    Output('oo-opponent-cluster', 'style'),
    Output('oo-opponent-width', 'data'),
    Output('oo-stadium', 'data'),
    Output('oo-stadium', 'value'),
    Output('oo-stadium-cluster', 'style'),
    Output('oo-site', 'value'),
    Output('oo-stamp', 'children'),
    Output('oo-applied', 'data'),
    Output('oo-scope-store', 'data'),
    Output('oo-sort', 'data'),
    Output('oo-wowy-players', 'data'),
    Output('oo-wowy-players', 'value'),
    Output('oo-wowy-hint', 'style'),
    Input('oo-league', 'value'),
    Input('oo-season', 'value'),
    Input('oo-game-type', 'value'),
    Input('oo-team', 'value'),
    Input('oo-opponent', 'value'),
    Input('oo-stadium', 'value'),
    Input('oo-site', 'value'),
    State('oo-applied', 'data'),
    State('oo-wowy-players', 'value'),
)
def load_on_off_scope(
    league, season, game_type, team, opponent, stadium, site,
    applied, current_wowy,
):
    if _applied_matches(applied, league, season, game_type, team, opponent, stadium, site):
        raise PreventUpdate

    triggered = _triggered_id()
    league_changed = triggered == 'oo-league' or (
        isinstance(applied, dict) and not _same_val(league, applied.get('league'))
    )
    season_changed = triggered == 'oo-season' or (
        isinstance(applied, dict) and not _same_val(season, applied.get('season'))
    )
    type_changed = triggered == 'oo-game-type' or (
        isinstance(applied, dict) and not _same_val(game_type, applied.get('game_type'))
    )
    team_changed = triggered == 'oo-team' or (
        isinstance(applied, dict) and not _same_val(team, applied.get('team'))
    )

    req_season = None if league_changed else season
    req_type = None if (league_changed or season_changed) else game_type
    reset = bool(league_changed or season_changed)
    req_team = None if reset else team
    req_opp = OPPONENT_ALL if (reset or type_changed or team_changed) else (opponent or OPPONENT_ALL)
    req_stadium = STADIUM_ALL if (reset or type_changed) else (stadium or STADIUM_ALL)
    req_site = SITE_ALL if (reset or type_changed) else (site or SITE_ALL)

    try:
        result = build_on_off_scope(
            league or LEAGUE_PLG,
            season_id=req_season,
            game_type=req_type,
            team=req_team,
            opponent=req_opp,
            stadium=req_stadium,
            site=req_site,
            reset=reset,
        )
    except Exception:
        log_unexpected.exception('on/off scope callback failed')
        err_store = {
            'scope_key': None,
            'meta': {'status': 'error', 'message': ERROR_GAME, 'next_step': ''},
            'players_own': [],
            'players_opp': [],
        }
        next_applied = {
            'league': league or LEAGUE_PLG,
            'season': req_season,
            'game_type': req_type,
            'team': req_team,
            'opponent': req_opp,
            'stadium': req_stadium,
            'site': req_site,
        }
        return (
            no_update, no_update, no_update, no_update, no_update,
            no_update, no_update, no_update, no_update, no_update,
            no_update, no_update, no_update, no_update, no_update,
            no_update, last_update_line('Last Update: —'), next_applied,
            err_store, None, [], [], {},
        )

    chrome = result['chrome']
    scope_store = result['scope_store']
    meta = scope_store.get('meta') or {}
    players_own = scope_store.get('players_own') or []
    players_opp = scope_store.get('players_opp') or []

    chosen_league = chrome.get('league') or league or LEAGUE_PLG
    chosen_season = chrome.get('season_id')
    chosen_type = chrome.get('game_type')
    chosen_team = chrome.get('team')
    chosen_opp = chrome.get('opponent') or OPPONENT_ALL
    chosen_stadium = chrome.get('stadium') or STADIUM_ALL
    chosen_site = chrome.get('site') or SITE_ALL
    single_opponent = str(chosen_opp) != OPPONENT_ALL

    next_applied = {
        'league': chosen_league,
        'season': chosen_season,
        'game_type': chosen_type,
        'team': chosen_team,
        'opponent': chosen_opp,
        'stadium': chosen_stadium,
        'site': chosen_site,
    }

    if league_changed or season_changed or type_changed or team_changed or not isinstance(applied, dict):
        next_wowy = []
    else:
        valid_own_ids = [item['value'].split(':', 1)[1] for item in players_own if ':' in item.get('value', '')]
        valid_opp_ids = [item['value'].split(':', 1)[1] for item in players_opp if ':' in item.get('value', '')]
        next_wowy = reconcile_wowy_selection(current_wowy, valid_own_ids, valid_opp_ids, single_opponent)

    wowy_data = _wowy_picker_data(meta, players_own, players_opp)
    hint_style = {'display': 'none'} if single_opponent else {}
    stamp_node = last_update_line(chrome.get('stamp') or 'Last Update: —')

    return (
        chrome.get('seasons') or [],
        chosen_season,
        chrome.get('game_types') or [],
        chosen_type,
        _visibility(chrome.get('game_type_visible')),
        chrome.get('team_options') or [],
        chosen_team,
        _visibility(chrome.get('team_visible')),
        chrome.get('opponent_options') or [{'label': OPPONENT_ALL_LABEL, 'value': OPPONENT_ALL}],
        chosen_opp,
        _visibility(chrome.get('opponent_visible')),
        chrome.get('opponent_width_labels') or [OPPONENT_ALL_LABEL],
        chrome.get('stadium_options') or [{'label': STADIUM_ALL_LABEL, 'value': STADIUM_ALL}],
        chosen_stadium,
        _visibility(chrome.get('stadium_visible')),
        chosen_site,
        stamp_node,
        next_applied,
        scope_store,
        None,
        wowy_data,
        next_wowy,
        hint_style,
    )


# 3. Tab 1 Roster On/Off render & synced sort callback
@callback(
    Output('oo-sort', 'data', allow_duplicate=True),
    Output('oo-tab1-body', 'children'),
    Input('oo-scope-store', 'data'),
    Input('oo-played-in', 'checked'),
    Input('oo-tabs', 'value'),
    Input({'type': 'oo-sort-th', 'card': ALL, 'column': ALL}, 'n_clicks'),
    Input({'type': 'oo-sort-reset', 'index': ALL}, 'n_clicks'),
    State('oo-sort', 'data'),
    prevent_initial_call=True,
)
def render_tab1_roster(scope_store, played_in, active_tab, _sort_clicks, _reset_clicks, current_sort):
    if scope_store is None or active_tab != 'tab-roster':
        raise PreventUpdate

    triggered = _triggered_list()
    trig_id = _triggered_id()
    sort_out = no_update
    active_sort = current_sort

    if isinstance(trig_id, dict) and trig_id.get('type') == 'oo-sort-th':
        if not triggered[0].get('value'):
            raise PreventUpdate
        active_sort = next_on_off_sort(current_sort, trig_id.get('card'), trig_id.get('column'))
        sort_out = active_sort
    elif isinstance(trig_id, dict) and trig_id.get('type') == 'oo-sort-reset':
        if not triggered[0].get('value'):
            raise PreventUpdate
        active_sort = None
        sort_out = None
    elif trig_id == 'oo-scope-store':
        active_sort = None

    meta = scope_store.get('meta') or {}
    status = meta.get('status')
    if status == 'error':
        return sort_out, error_alert(meta.get('message') or ERROR_GAME)
    if status == 'empty':
        return sort_out, empty_state(meta.get('message') or EMPTY_TEAM_STATS, meta.get('next_step') or '')

    data = get_scope_data(scope_store)
    if data is None:
        return sort_out, error_alert(ERROR_GAME)

    rows = data.get('roster_played_in') if played_in else data.get('roster_all')
    if not rows:
        return sort_out, empty_state(EMPTY_LINEUPS, '')

    ordered = sort_roster_rows(rows, active_sort)
    return sort_out, render_roster_on_off_view(meta, ordered, active_sort)


# 4. Tab 2 Combinations (WOWY) callback
@callback(
    Output('oo-tab2-body', 'children'),
    Input('oo-scope-store', 'data'),
    Input('oo-wowy-players', 'value'),
    Input('oo-tabs', 'value'),
    prevent_initial_call=True,
)
def render_tab2_wowy(scope_store, selected_values, active_tab):
    if scope_store is None or active_tab != 'tab-wowy':
        raise PreventUpdate

    meta = scope_store.get('meta') or {}
    status = meta.get('status')
    if status == 'error':
        return error_alert(meta.get('message') or ERROR_GAME)
    if status == 'empty':
        return empty_state(meta.get('message') or EMPTY_TEAM_STATS, meta.get('next_step') or '')

    selected = list(selected_values or [])
    if len(selected) < 2 or len(selected) > 4:
        return empty_state(EMPTY_WOWY_SELECT, '')

    players_own = scope_store.get('players_own') or []
    players_opp = scope_store.get('players_opp') or []
    valid_own_ids = [item['value'].split(':', 1)[1] for item in players_own if ':' in item.get('value', '')]
    valid_opp_ids = [item['value'].split(':', 1)[1] for item in players_opp if ':' in item.get('value', '')]
    label_map = {
        item['value']: item['label']
        for item in (players_own + players_opp)
        if isinstance(item, dict) and item.get('value')
    }

    has_opp = any(isinstance(tok, str) and tok.startswith('opp:') for tok in selected)
    source_kind = 'pairs' if has_opp else 'fives'

    data = get_scope_data(scope_store)
    if data is None:
        return error_alert(ERROR_GAME)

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
        return empty_state(EMPTY_WOWY_SELECT, '')

    return render_wowy_view(meta, selected, wowy_rows, source_kind=source_kind)


# 5. Clientside select-width probe sync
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

# 6. Clientside filter-pack wrap sync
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
