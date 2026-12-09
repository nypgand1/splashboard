# -*- coding: utf-8 -*-
"""Reporter orchestration for the standalone On/Off & WOWY tool."""
import time

from domain.ids import shirt_sort_key
from domain.lineups import add_buckets, sum_matchups
from domain.on_off import aggregate_roster_on_off
from inbound.cache import frame_store
from synergy_inbounder.communicator import SynergyAuthError
from synergy_inbounder.game_status import normalize_status
from synergy_inbounder.logs import auth as log_auth, data as log_data, unexpected as log_unexpected
from synergy_inbounder.names import display_name, person_full_name, person_name, shirt_text
from synergy_inbounder.settings import organization_for_league
from synergy_reporter import team_lineups
from synergy_reporter.team_lineups import EMPTY_LINEUPS, summary_for
from synergy_reporter.team_rotation import load_fixture_facts
from synergy_reporter.team_season import (
    EMPTY_TEAM_STATS,
    EMPTY_TEAM_STATS_NEXT,
    OPPONENT_ALL,
    SITE_ALL,
    STADIUM_ALL,
    TEAM_ALL,
    rotation_games,
    schedule_chrome,
)
from ui_kit import ERROR_GAME

DEFAULT_TEAM_NAMES = frozenset({'臺北富邦勇士', 'Taipei Fubon Braves'})
EMPTY_WOWY_SELECT = 'Select 2 to 4 players.'
WOWY_OPP_HINT = 'Select a single Opponent above to include opponent players.'


def named_team_options(team_options):
    """Strip the 'All Teams' sentinel from team dropdown options."""
    return [
        item for item in (team_options or [])
        if isinstance(item, dict) and item.get('value') not in (None, '', TEAM_ALL)
    ]


def resolve_default_team(team_options):
    """Pick Taipei Fubon Braves (Chinese or English) if present, else first named team."""
    named = named_team_options(team_options)
    if not named:
        return None
    for item in named:
        if str(item.get('label') or '').strip() in DEFAULT_TEAM_NAMES:
            return item['value']
    return named[0]['value']


def _option_label(options, value):
    for item in options or []:
        if isinstance(item, dict) and str(item.get('value')) == str(value):
            return str(item.get('label') or '')
    return ''


def _active_player_options(person_ids, side_prefix, team_id, id_table):
    shirts = frame_store.get_team_shirts(str(team_id))
    entries = []
    for pid in {str(p) for p in (person_ids or ()) if p not in (None, '')}:
        jersey = shirt_text(shirts.get(pid))
        name = person_name(id_table, pid)
        full = person_full_name(id_table, pid)
        label = f'#{jersey} {name}' if jersey else name
        entries.append({
            'value': f'{side_prefix}:{pid}',
            'label': label,
            'jersey': jersey,
            'player_name': name,
            'player_full': full,
        })
    entries.sort(
        key=lambda item: (
            shirt_sort_key(item['jersey']),
            item['jersey'],
            item['label'].lower(),
        ),
    )
    return entries


def error_scope_store(chrome=None, message=ERROR_GAME):
    return {
        'scope_key': None,
        'meta': {
            'status': 'error',
            'message': message,
            'next_step': '',
            'stamp': (chrome or {}).get('stamp') or 'Last Update: —',
            'data_version': int((chrome or {}).get('data_version') or 0),
            'sync_warning': str((chrome or {}).get('sync_warning') or ''),
            'games_matched': 0,
            'games_walked_ok': 0,
            'games_skipped': 0,
        },
        'players_own': [],
        'players_opp': [],
    }


def empty_team_scope_store(chrome_out):
    return {
        'scope_key': None,
        'meta': {
            'status': 'empty',
            'message': EMPTY_TEAM_STATS,
            'next_step': EMPTY_TEAM_STATS_NEXT,
            'stamp': (chrome_out or {}).get('stamp') or 'Last Update: —',
            'data_version': int((chrome_out or {}).get('data_version') or 0),
            'sync_warning': str((chrome_out or {}).get('sync_warning') or ''),
            'league': (chrome_out or {}).get('league'),
            'season_id': (chrome_out or {}).get('season_id'),
            'game_type': (chrome_out or {}).get('game_type'),
            'team': None,
            'team_name': '',
            'opponent': OPPONENT_ALL,
            'opponent_name': '',
            'stadium': STADIUM_ALL,
            'site': SITE_ALL,
            'games_matched': 0,
            'games_walked_ok': 0,
            'games_skipped': 0,
        },
        'players_own': [],
        'players_opp': [],
    }


def _error_result(chrome, message=ERROR_GAME):
    return {
        'chrome': chrome,
        'scope_store': error_scope_store(chrome, message=message),
    }


def on_off_chrome(
    league,
    season_id=None,
    game_type=None,
    team=None,
    opponent=OPPONENT_ALL,
    stadium=STADIUM_ALL,
    site=SITE_ALL,
    reset=False,
    honor_ttl=True,
):
    """Resolve On/Off schedule chrome and team selection with zero PBP fetches or walks."""
    req_team = TEAM_ALL if (reset or not team or team == TEAM_ALL) else team
    chrome = schedule_chrome(
        league,
        season_id=season_id,
        game_type=game_type,
        reset=reset,
        team=req_team,
        opponent=opponent or OPPONENT_ALL,
        stadium=stadium or STADIUM_ALL,
        site=site or SITE_ALL,
        pin=False,
        honor_ttl=honor_ttl,
    )
    if not chrome.get('ok'):
        chrome_out = dict(chrome)
        chrome_out['team_options'] = []
        chrome_out['team'] = None
        chrome_out['team_visible'] = False
        return {
            'ok': False,
            'chrome': chrome_out,
            'chosen_team': None,
            'scope_key': None,
            'stamp': chrome_out.get('stamp') or 'Last Update: —',
            'cached_scope_store': None,
            'message': chrome.get('message') or ERROR_GAME,
        }

    team_opts = named_team_options(chrome.get('team_options'))
    team_values = [item['value'] for item in team_opts]
    if not reset and team in team_values:
        chosen_team = team
    else:
        chosen_team = resolve_default_team(team_opts)

    if chosen_team is not None and str(chosen_team) != str(chrome.get('team')):
        # Re-coerce opponent/stadium menus against the resolved single team using the warm bundle.
        chrome = schedule_chrome(
            chrome['league'],
            season_id=chrome['season_id'],
            game_type=chrome['game_type'],
            reset=reset,
            team=chosen_team,
            opponent=OPPONENT_ALL if reset else (opponent or OPPONENT_ALL),
            stadium=STADIUM_ALL if reset else (stadium or STADIUM_ALL),
            site=SITE_ALL if reset else (site or SITE_ALL),
            pin=False,
            honor_ttl=False,
        )
        team_opts = named_team_options(chrome.get('team_options'))

    chrome_out = dict(chrome)
    chrome_out['team_options'] = team_opts
    chrome_out['team'] = chosen_team
    chrome_out['team_visible'] = len(team_opts) >= 2
    stamp = chrome_out.get('stamp') or 'Last Update: —'
    data_version = chrome_out.get('data_version')
    sync_warning = str(chrome_out.get('sync_warning') or '')

    if chosen_team is None:
        return {
            'ok': True,
            'chrome': chrome_out,
            'chosen_team': None,
            'scope_key': None,
            'stamp': stamp,
            'data_version': data_version,
            'sync_warning': sync_warning,
            'cached_scope_store': None,
            'message': '',
        }

    key = chrome_out['league']
    org_id = organization_for_league(key)
    scope_key = (
        str(org_id),
        str(chrome_out['season_id']),
        str(chrome_out['game_type'] or ''),
        str(chosen_team),
        str(chrome_out.get('opponent') or OPPONENT_ALL),
        str(chrome_out.get('stadium') or STADIUM_ALL),
        str(chrome_out.get('site') or SITE_ALL),
    )
    if data_version:
        cached = frame_store.get_on_off_scope(scope_key, expected_version=int(data_version))
    else:
        cached = frame_store.get_on_off_scope(scope_key, expected_stamp=stamp)
    cached_store = (
        dict(cached['scope_store'])
        if cached is not None and isinstance(cached.get('scope_store'), dict)
        else None
    )
    return {
        'ok': True,
        'chrome': chrome_out,
        'chosen_team': chosen_team,
        'scope_key': scope_key,
        'stamp': stamp,
        'data_version': data_version,
        'sync_warning': sync_warning,
        'cached_scope_store': cached_store,
        'message': '',
    }


def _compile_from_chrome(resolved, total_start):
    chrome_out = resolved['chrome']
    if not resolved.get('ok'):
        return _error_result(chrome_out, message=resolved.get('message') or ERROR_GAME)

    chosen_team = resolved.get('chosen_team')
    if chosen_team is None:
        return {'chrome': chrome_out, 'scope_store': empty_team_scope_store(chrome_out)}

    team_opts = chrome_out.get('team_options') or []
    key = chrome_out['league']
    org_id = organization_for_league(key)
    selected_season = chrome_out['season_id']
    chosen_type = chrome_out['game_type']
    chosen_opponent = chrome_out.get('opponent') or OPPONENT_ALL
    chosen_stadium = chrome_out.get('stadium') or STADIUM_ALL
    chosen_site = chrome_out.get('site') or SITE_ALL
    stamp = resolved['stamp']
    data_version = resolved.get('data_version')
    sync_warning = str(resolved.get('sync_warning') or chrome_out.get('sync_warning') or '')
    scope_key = resolved['scope_key']

    if data_version:
        cached = frame_store.get_on_off_scope(scope_key, expected_version=int(data_version))
    else:
        cached = frame_store.get_on_off_scope(scope_key, expected_stamp=stamp)
    if cached is not None and isinstance(cached.get('scope_store'), dict):
        return {'chrome': chrome_out, 'scope_store': dict(cached['scope_store'])}

    try:
        source = rotation_games(
            key,
            selected_season,
            chosen_type,
            chosen_opponent,
            chosen_stadium,
            chosen_site,
            chosen_team,
            allow_confirmed_summary=True,
        )
    except SynergyAuthError:
        log_auth.exception('on/off rotation_games auth failed %s %s', key, selected_season)
        return _error_result(chrome_out)
    except Exception:
        log_unexpected.exception('on/off rotation_games failed %s %s', key, selected_season)
        return _error_result(chrome_out)

    if not source.get('ok'):
        return _error_result(chrome_out)

    if source.get('data_version'):
        data_version = int(source['data_version'])
    if source.get('sync_warning'):
        sync_warning = str(source['sync_warning'])
    games = source.get('games') or []
    games_matched = len(games)
    reg_minutes = source.get('minutes')
    id_table = source.get('id_table') or {}
    pbp_ms = float(source.get('pbp_ms') or 0.0)
    pbp_cache_hits = int(source.get('cache_hits') or 0)
    team_name = _option_label(team_opts, chosen_team) or display_name(id_table, chosen_team)
    single_opponent = str(chosen_opponent) != OPPONENT_ALL
    opp_name = (
        _option_label(chrome_out.get('opponent_options'), chosen_opponent)
        or display_name(id_table, chosen_opponent)
        if single_opponent
        else ''
    )

    if games_matched == 0:
        empty_meta = {
            'status': 'empty',
            'message': EMPTY_TEAM_STATS,
            'next_step': EMPTY_TEAM_STATS_NEXT,
            'stamp': stamp,
            'data_version': int(data_version or 0),
            'sync_warning': sync_warning,
            'league': key,
            'org_id': org_id,
            'season_id': selected_season,
            'game_type': chosen_type,
            'team': str(chosen_team),
            'team_name': team_name,
            'opponent': str(chosen_opponent),
            'opponent_name': opp_name,
            'stadium': str(chosen_stadium),
            'site': str(chosen_site),
            'reg_minutes': reg_minutes,
            'games_matched': 0,
            'games_walked_ok': 0,
            'games_skipped': 0,
            'skipped_reasons': {'missing_pbp': 0, 'missing_starters': 0, 'walk_error': 0},
        }
        empty_store = {
            'scope_key': list(scope_key),
            'meta': empty_meta,
            'players_own': [],
            'players_opp': [],
        }
        frame_store.set_on_off_scope(
            scope_key,
            stamp,
            {
                'scope_store': empty_store,
                'roster_all': [],
                'roster_played_in': [],
                'fives_buckets': {},
                'pairs_buckets': None,
            },
            version=int(data_version) if data_version else None,
        )
        return {'chrome': chrome_out, 'scope_store': dict(empty_store)}

    facts_start = time.monotonic()
    try:
        load_fixture_facts(source, allow_confirmed_summary=True)
    except SynergyAuthError:
        log_auth.exception('on/off fixture facts auth failed %s %s', key, selected_season)
        return _error_result(chrome_out)
    except Exception:
        log_unexpected.exception('on/off fixture facts failed %s %s', key, selected_season)
        return _error_result(chrome_out)
    facts_ms = round((time.monotonic() - facts_start) * 1000.0, 1)

    walk_start = time.monotonic()
    summaries = []
    missing_pbp = 0
    missing_starters = 0
    walk_error = 0
    summary_cache_hits = 0
    sync_walks = 0
    for game in games:
        fixture_id = game.get('fixture_id')
        pbp = game.get('pbp')
        pbp_id = id(pbp) if pbp is not None else None
        confirmed = normalize_status(game.get('status')) == 'CONFIRMED'
        warm = frame_store.get_lineup_summary(
            org_id, fixture_id, pbp_id, allow_confirmed=confirmed,
        )
        if warm is not None:
            summary_cache_hits += 1
            summaries.append(warm)
            continue
        if pbp is None or getattr(pbp, 'empty', True):
            missing_pbp += 1
            continue
        built = summary_for(org_id, game)
        if built is None:
            if team_lineups._starters_for(org_id, game) is None:
                missing_starters += 1
            else:
                walk_error += 1
            continue
        sync_walks += 1
        summaries.append(built)
    walk_ms = round((time.monotonic() - walk_start) * 1000.0, 1)

    games_walked_ok = len(summaries)
    games_skipped = games_matched - games_walked_ok

    if games_walked_ok == 0:
        total_ms = round((time.monotonic() - total_start) * 1000.0, 1)
        log_data.warning(
            'on_off scope failed all games org=%s season=%s team=%s opp=%s '
            'matched=%d walked_ok=0 skipped=%d (missing_pbp=%d missing_starters=%d walk_error=%d) '
            'cache_hits=%d sync_walks=%d pbp_ms=%.1f facts_ms=%.1f walk_ms=%.1f total_ms=%.1f',
            org_id, selected_season, chosen_team, chosen_opponent,
            games_matched, games_skipped, missing_pbp, missing_starters, walk_error,
            summary_cache_hits, sync_walks, pbp_ms, facts_ms, walk_ms, total_ms,
        )
        return _error_result(chrome_out)

    agg_start = time.monotonic()
    per_game_fives = [summary.get('fives') or {} for summary in summaries]
    team_groups = [
        (summary.get('fives') or {}).get(str(chosen_team)) or {}
        for summary in summaries
    ]
    fives_buckets = add_buckets(team_groups)

    if single_opponent:
        all_pairs = [pair for summary in summaries for pair in (summary.get('pairs') or [])]
        pairs_buckets = sum_matchups(all_pairs, str(chosen_team))
    else:
        pairs_buckets = None

    own_active_ids = {
        str(pid)
        for bucket in fives_buckets.values()
        for pid in (bucket.get('ids') or ())
    }
    players_own = _active_player_options(own_active_ids, 'own', chosen_team, id_table)

    if single_opponent and pairs_buckets:
        opp_active_ids = {
            str(pid)
            for bucket in pairs_buckets
            for pid in (bucket.get('other') or ())
        }
        players_opp = _active_player_options(opp_active_ids, 'opp', chosen_opponent, id_table)
    else:
        players_opp = []

    own_shirts = frame_store.get_team_shirts(str(chosen_team))
    roster_all, roster_played_in = aggregate_roster_on_off(
        per_game_fives,
        str(chosen_team),
        reg_minutes,
        player_label_fn=lambda pid: {
            'jersey': shirt_text(own_shirts.get(str(pid))),
            'player_name': person_name(id_table, pid),
            'player_full': person_full_name(id_table, pid),
        },
    )
    agg_ms = round((time.monotonic() - agg_start) * 1000.0, 1)

    if not roster_all:
        status = 'empty'
        message = EMPTY_LINEUPS
        next_step = ''
    else:
        status = 'ok'
        message = ''
        next_step = ''

    meta = {
        'status': status,
        'message': message,
        'next_step': next_step,
        'stamp': stamp,
        'data_version': int(data_version or 0),
        'sync_warning': sync_warning,
        'league': key,
        'org_id': org_id,
        'season_id': selected_season,
        'game_type': chosen_type,
        'team': str(chosen_team),
        'team_name': team_name,
        'opponent': str(chosen_opponent),
        'opponent_name': opp_name,
        'stadium': str(chosen_stadium),
        'site': str(chosen_site),
        'reg_minutes': reg_minutes,
        'games_matched': games_matched,
        'games_walked_ok': games_walked_ok,
        'games_skipped': games_skipped,
        'skipped_reasons': {
            'missing_pbp': missing_pbp,
            'missing_starters': missing_starters,
            'walk_error': walk_error,
        },
    }
    scope_store = {
        'scope_key': list(scope_key),
        'meta': meta,
        'players_own': players_own,
        'players_opp': players_opp,
    }
    frame_store.set_on_off_scope(
        scope_key,
        stamp,
        {
            'scope_store': scope_store,
            'roster_all': roster_all,
            'roster_played_in': roster_played_in,
            'fives_buckets': fives_buckets,
            'pairs_buckets': pairs_buckets,
        },
        version=int(data_version) if data_version else None,
    )

    total_ms = round((time.monotonic() - total_start) * 1000.0, 1)
    had_cache_miss = sync_walks > 0 or pbp_cache_hits < games_matched
    if games_skipped > 0:
        log_data.warning(
            'on_off scope partial org=%s season=%s team=%s opp=%s '
            'matched=%d walked_ok=%d skipped=%d (missing_pbp=%d missing_starters=%d walk_error=%d) '
            'cache_hits=%d sync_walks=%d pbp_ms=%.1f facts_ms=%.1f walk_ms=%.1f agg_ms=%.1f total_ms=%.1f',
            org_id, selected_season, chosen_team, chosen_opponent,
            games_matched, games_walked_ok, games_skipped, missing_pbp, missing_starters, walk_error,
            summary_cache_hits, sync_walks, pbp_ms, facts_ms, walk_ms, agg_ms, total_ms,
        )
    elif total_ms > 500.0 or had_cache_miss:
        log_data.info(
            'on_off scope built org=%s season=%s team=%s opp=%s '
            'matched=%d walked_ok=%d skipped=0 cache_hits=%d sync_walks=%d '
            'pbp_ms=%.1f facts_ms=%.1f walk_ms=%.1f agg_ms=%.1f total_ms=%.1f',
            org_id, selected_season, chosen_team, chosen_opponent,
            games_matched, games_walked_ok, summary_cache_hits, sync_walks,
            pbp_ms, facts_ms, walk_ms, agg_ms, total_ms,
        )

    return {'chrome': chrome_out, 'scope_store': dict(scope_store)}


def compile_on_off_scope(
    league,
    season_id,
    game_type,
    team,
    opponent=OPPONENT_ALL,
    stadium=STADIUM_ALL,
    site=SITE_ALL,
):
    """Compile one On/Off + WOWY scope from validated scalar filter keys only."""
    total_start = time.monotonic()
    resolved = on_off_chrome(
        league,
        season_id=season_id,
        game_type=game_type,
        team=team,
        opponent=opponent,
        stadium=stadium,
        site=site,
        reset=False,
        honor_ttl=False,
    )
    return _compile_from_chrome(resolved, total_start)


def build_on_off_scope(
    league,
    season_id=None,
    game_type=None,
    team=None,
    opponent=OPPONENT_ALL,
    stadium=STADIUM_ALL,
    site=SITE_ALL,
    reset=False,
):
    """Compile one On/Off + WOWY scope, cache full aggregates in frame_store, return ~2KB store."""
    total_start = time.monotonic()
    resolved = on_off_chrome(
        league,
        season_id=season_id,
        game_type=game_type,
        team=team,
        opponent=opponent,
        stadium=stadium,
        site=site,
        reset=reset,
        honor_ttl=True,
    )
    return _compile_from_chrome(resolved, total_start)


def get_scope_data(scope_store):
    """Read compiled On/Off aggregates from frame_store LRU, rebuilding on eviction."""
    if not isinstance(scope_store, dict):
        return None
    raw_key = scope_store.get('scope_key')
    meta = scope_store.get('meta') or {}
    if not raw_key:
        return None
    scope_key = tuple(raw_key)
    data_version = meta.get('data_version')
    if data_version:
        cached = frame_store.get_on_off_scope(scope_key, expected_version=int(data_version))
    else:
        cached = frame_store.get_on_off_scope(scope_key, expected_stamp=meta.get('stamp'))
    if cached is not None:
        return cached
    if not meta.get('league') or not meta.get('team'):
        return None
    rebuilt = build_on_off_scope(
        meta['league'],
        season_id=meta.get('season_id'),
        game_type=meta.get('game_type'),
        team=meta.get('team'),
        opponent=meta.get('opponent') or OPPONENT_ALL,
        stadium=meta.get('stadium') or STADIUM_ALL,
        site=meta.get('site') or SITE_ALL,
    )
    new_key = (rebuilt.get('scope_store') or {}).get('scope_key')
    if not new_key:
        return None
    return frame_store.get_on_off_scope(tuple(new_key))
