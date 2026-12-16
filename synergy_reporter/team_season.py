# -*- coding: utf-8 -*-
"""Season team cards for one league, season, and game type.

Counting columns are sums divided by GP. Shot percentages and the efficiency
cards sum the inputs first, then use the same formulas as one Box Score half.
"""
import time

import pandas as pd

from domain.clocks import clock_to_seconds, minutes_to_mmss, parse_timestamp, sum_clocks as _sum_clocks
from domain.periods import (
    build_period_chips as period_chips_for_ids,
    chip_spec as _chip_spec,
    filter_periods as _filter_periods,
    is_overtime_period as _is_overtime,
    period_label,
    resolve_period_ids as _period_ids,
)
from domain.rates import (
    SPLIT_LEAVES as _SPLIT_LEAVES,
    TEAM_COUNT_FIELDS as _TEAM_COUNT_FIELDS,
    flag_split_counts as _flag_split_counts,
    num as _num,
    recompute_rates as _recompute_rates,
    shot_pct_display,
    sum_fields as _sum_fields,
)
from domain.schedule_filters import (
    choose_game_type,
    fixture_type_options,
    plain_fixture_type,
    selectable_season_options,
)
from inbound.cache.frame_store import (
    _bundles,
    _lock as _bundle_lock,
    clear_team_stats_cache,
)
from inbound.cache.wall_clock import elapsed_since, wall_now
from inbound.repository import (
    fetch_pbp as Communicator_pbp,
    fetch_season_periods as Communicator_periods,
    fetch_season_totals as Communicator_totals,
)
from synergy_inbounder.communicator import SynergyAuthError, _cache_hits
from synergy_inbounder.logs import auth as log_auth
from synergy_inbounder.logs import unexpected as log_unexpected
from synergy_inbounder.game_status import is_finished_status, normalize_status
from synergy_inbounder.http_wave import run_wave
from synergy_inbounder.live_budget import SHORT_CACHE_SECONDS
from synergy_inbounder.names import TEAM_TBD, display_name
from synergy_reporter.column_winners import winning_indexes
from synergy_inbounder.parser import Parser
from domain.shot_zones import fixture_shot_summary
from synergy_inbounder.possessions import annotate_possessions, possession_counts
from synergy_inbounder.runtime_cache import peek_finished_report, taipei_now_label
from synergy_inbounder.settings import (
    is_latest_season,
    organization_for_league,
    regulation_minutes,
    selectable_seasons,
)
from synergy_inbounder import frame_store
from synergy_reporter.latest_season_sync import (
    build_frame_indexes,
    ensure_latest_season_synced,
)
from synergy_reporter.post_game_report import PostGameReport
from synergy_reporter.schedule_menu import named_side_options
from ui_kit import ERROR_GAME

EMPTY_TEAM_STATS = 'No games in this view.'
EMPTY_TEAM_STATS_NEXT = 'Switch Game Type, Team, Opponent, Stadium, or Home/Away.'
TEAM_ALL = 'all'
TEAM_ALL_LABEL = 'All Teams'
OPPONENT_ALL = 'all'
OPPONENT_ALL_LABEL = 'vs All Teams'
STADIUM_ALL = 'all'
STADIUM_ALL_LABEL = 'All Stadiums'
SITE_ALL = 'all'
SITE_OPTIONS = (
    {'label': 'All', 'value': 'all'},
    {'label': 'Away', 'value': 'away'},
    {'label': 'Home', 'value': 'home'},
)
PACE_CARD_TITLE = 'Pace & Four Factors'
ADVANCED_CARD_TITLE = 'ADVANCED'
KEY_CARD_TITLE = 'Paint / 2nd Chance / Fastbreak / Off TO / Bench'

_LOWER_IS_BETTER = frozenset({'TO', 'PF', 'TO%'})
_UNCOLORED = frozenset({'Date', 'Team', 'Opp', 'GP', 'Min', '3P-R'})
_REGULATION_PERIODS = frozenset({'all', '1', '2', '3', '4', 'h1', 'h2'})

_TEAM_COLUMNS = (
    'Team', 'GP', 'Min',
    '2M', '2A', '2FG%', '3M', '3A', '3FG%',
    'FTM', 'FTA', 'FT%',
    'OR', 'DR', 'REB', 'AST', 'TO', 'ST', 'BS', 'PF', 'FD', 'PTS',
)
_KEY_COLUMNS = (
    'Team', 'GP',
    'PIPM', 'PIPA', 'PIP',
    'SCP2M', 'SCP2A', 'SCP3M', 'SCP3A', 'SCP',
    'FBP2M', 'FBP2A', 'FBP3M', 'FBP3A', 'FBP',
    'POT2M', 'POT2A', 'POT3M', 'POT3A', 'POT',
    'BP',
)
_PACE_COLUMNS = ('Team', 'GP', 'Pace', 'eFG%', 'TO%', 'ORB%', 'FT-R')
_ADVANCED_COLUMNS = ('Team', 'GP', 'PPP', 'AS/TO', 'AST%', '3P-R', 'TS%')
_LOG_TEAM_COLUMNS = ('Date', 'Team', 'Opp') + _TEAM_COLUMNS[2:]
_LOG_KEY_COLUMNS = ('Date', 'Team', 'Opp') + _KEY_COLUMNS[2:]
_LOG_PACE_COLUMNS = ('Date', 'Team', 'Opp') + _PACE_COLUMNS[2:]
_LOG_ADVANCED_COLUMNS = ('Date', 'Team', 'Opp') + _ADVANCED_COLUMNS[2:]
_KEY_API = (
    ('PIPM', 'pointsInThePaintMade'),
    ('PIPA', 'pointsInThePaintAttempted'),
    ('PIP', 'pointsInThePaint'),
    ('SCP', 'pointsSecondChance'),
    ('FBP', 'pointsFastBreak'),
    ('POT', 'pointsFromTurnover'),
    ('BP', 'pointsFromBench'),
)
_LEAF_KEYS = tuple(
    prefix + leaf
    for prefix in ('SCP', 'FBP', 'POT')
    for leaf in _SPLIT_LEAVES
)

def _records(frame):
    if frame is None or getattr(frame, 'empty', True):
        return []
    return frame.to_dict('records')


def _rows_of_type(records, game_type):
    """Fixtures of one game type, any status."""
    chosen = plain_fixture_type(game_type)
    if not chosen:
        return []
    rows = []
    for record in records or []:
        if not isinstance(record, dict):
            continue
        if plain_fixture_type(record.get('fixtureType')) == chosen:
            rows.append(record)
    return rows


def _finished_rows(records, game_type):
    rows = []
    for record in records:
        if not isinstance(record, dict):
            continue
        if not is_finished_status(record.get('status')):
            continue
        fixture_type = plain_fixture_type(record.get('fixtureType'))
        if not fixture_type or fixture_type != game_type:
            continue
        fixture_id = str(record.get('fixtureId') or '').strip()
        if not fixture_id:
            continue
        rows.append(record)
    return rows


def _subset(frame, fixture_id, entity_id, by_key=None):
    if by_key is not None:
        found = by_key.get((str(fixture_id), str(entity_id)))
        return found if found is not None else pd.DataFrame()
    if frame is None or len(frame) == 0 or 'fixtureId' not in frame.columns or 'entityId' not in frame.columns:
        return pd.DataFrame()
    fixtures = frame['fixtureId'].astype(str)
    entities = frame['entityId'].astype(str)
    return frame[(fixtures == str(fixture_id)) & (entities == str(entity_id))]


def _slice_rows(
    totals, periods, fixture_id, entity_id, period,
    totals_by_key=None, periods_by_key=None,
):
    if period in (None, '', 'all'):
        return _subset(totals, fixture_id, entity_id, by_key=totals_by_key)
    matched = _subset(periods, fixture_id, entity_id, by_key=periods_by_key)
    return _filter_periods(matched, _period_ids(period))


def _blank_sum(entity_id):
    row = {field: 0 for field in _TEAM_COUNT_FIELDS}
    row['entityId'] = entity_id
    row['minutes'] = 'PT0S'
    return row


def _combine(pieces, entity_id):
    if not pieces:
        row = _blank_sum(entity_id)
        _recompute_rates(row)
        return row
    block = pd.concat(pieces, ignore_index=True)
    row = _sum_fields(block, _TEAM_COUNT_FIELDS)
    row['minutes'] = _sum_clocks(block['minutes']) if 'minutes' in block.columns else 'PT0S'
    row['entityId'] = entity_id
    _recompute_rates(row)
    return row


def _column_sum(frame, name):
    if frame is None or len(frame) == 0 or name not in frame.columns:
        return 0.0
    return float(pd.to_numeric(frame[name], errors='coerce').fillna(0).sum())


def _estimate_poss(frame):
    """Box estimate from the slice rows, before rates rewrite FGA as 2A+3A."""
    if frame is not None and len(frame) and 'fieldGoalsAttempted' in frame.columns:
        fga = _column_sum(frame, 'fieldGoalsAttempted')
    else:
        fga = _column_sum(frame, 'pointsTwoAttempted') + _column_sum(frame, 'pointsThreeAttempted')
    return (
        fga
        + 0.4 * _column_sum(frame, 'freeThrowsAttempted')
        + _column_sum(frame, 'turnovers')
        - _column_sum(frame, 'reboundsOffensive')
    )


def _mean(total, games):
    if games <= 0:
        return ''
    return '{0:.1f}'.format(float(total) / float(games))


def _mean_minutes(clock, games):
    if games <= 0:
        return ''
    seconds = clock_to_seconds(clock)
    if seconds is None:
        seconds = 0
    return minutes_to_mmss(float(seconds) / float(games))


def _raw_name(id_table, entity_id):
    table = id_table or {}
    name = table.get(entity_id)
    if name is None:
        name = table.get(str(entity_id))
    if name is None:
        return ''
    return str(name)


def _entities(
    totals, periods, fixture_ids, period,
    totals_by_key=None, periods_by_key=None, entities_by_fixture=None,
):
    if entities_by_fixture is not None:
        found = []
        seen = set()
        for fid in fixture_ids:
            for entity in entities_by_fixture.get(str(fid), ()):
                if entity in seen:
                    continue
                if _is_overtime(period):
                    matched = _slice_rows(
                        totals, periods, fid, entity, period,
                        totals_by_key=totals_by_key, periods_by_key=periods_by_key,
                    )
                    if matched is None or len(matched) == 0:
                        continue
                else:
                    matched = _subset(totals, fid, entity, by_key=totals_by_key)
                    if matched is None or len(matched) == 0:
                        continue
                seen.add(entity)
                found.append(entity)
        return found
    source = periods if _is_overtime(period) else totals
    if source is None or len(source) == 0 or 'entityId' not in source.columns:
        return []
    wanted = set(fixture_ids)
    found = []
    seen = set()
    fixtures = source['fixtureId'].astype(str)
    for entity, fixture_id in zip(source['entityId'].tolist(), fixtures.tolist()):
        if fixture_id not in wanted or entity in seen:
            continue
        if _is_overtime(period):
            matched = _slice_rows(totals, periods, fixture_id, entity, period)
            if matched is None or len(matched) == 0:
                continue
        seen.add(entity)
        found.append(entity)
    return found


def _game_ids_for_team(
    entity_id, fixture_ids, totals, periods, period,
    totals_by_key=None, periods_by_key=None,
):
    played = []
    for fixture_id in fixture_ids:
        if _is_overtime(period):
            matched = _slice_rows(
                totals, periods, fixture_id, entity_id, period,
                totals_by_key=totals_by_key, periods_by_key=periods_by_key,
            )
        else:
            matched = _subset(totals, fixture_id, entity_id, by_key=totals_by_key)
        if matched is not None and len(matched):
            played.append(fixture_id)
    return played


def _lookup_entity(mapping, entity_id):
    if not isinstance(mapping, dict):
        return None
    if entity_id in mapping:
        return mapping[entity_id]
    text = str(entity_id)
    if text in mapping:
        return mapping[text]
    for key, value in mapping.items():
        if str(key) == text:
            return value
    return None


def _pbp_slice_stats(
    org_id, fixture_id, pbp, period_ids, fallback_entities=(), allow_confirmed=False,
):
    period_key = None if period_ids is None else tuple(sorted(int(pid) for pid in period_ids))
    summary = None
    pbp_id = id(pbp) if pbp is not None else None
    if org_id is not None and fixture_id:
        summary = frame_store.get_pbp_summary(
            org_id, fixture_id, pbp_id, allow_confirmed=allow_confirmed,
        )
        if isinstance(summary, dict):
            cached = (summary.get('by_period') or {}).get(period_key)
            if cached is not None:
                return cached
    if pbp is None or getattr(pbp, 'empty', True):
        return None
    poss = possession_counts(pbp, period_ids)
    entities = []
    if 'entityId' in getattr(pbp, 'columns', []):
        seen = set()
        for val in pbp['entityId'].tolist():
            if val is None or val == '':
                continue
            try:
                if pd.isna(val):
                    continue
            except TypeError:
                pass
            if val not in seen:
                seen.add(val)
                entities.append(val)
    for val in fallback_entities or ():
        if val not in entities:
            entities.append(val)
    leaves = _flag_split_counts(pbp, entities, period_ids)
    entry = {'poss': poss, 'leaves': leaves}
    if org_id is not None and fixture_id:
        by_period = dict((summary or {}).get('by_period') or {})
        by_period[period_key] = entry
        frame = frame_store.peek(org_id, fixture_id)
        is_confirmed = bool(frame is not None and normalize_status(frame.status) == 'CONFIRMED')
        frame_store.set_pbp_summary(
            org_id, fixture_id, pbp_id, {'by_period': by_period}, confirmed=is_confirmed,
        )
    return entry


def _possessions(
    entity_id, game_ids, totals, periods, pbp_by_fixture, period, org_id=None,
    totals_by_key=None, periods_by_key=None,
):
    total = 0.0
    period_ids = _period_ids(period)
    for fixture_id in game_ids:
        pbp = (pbp_by_fixture or {}).get(fixture_id)
        entry = _pbp_slice_stats(
            org_id, fixture_id, pbp, period_ids, (entity_id,), allow_confirmed=True,
        )
        if entry is None:
            matched = _slice_rows(
                totals, periods, fixture_id, entity_id, period,
                totals_by_key=totals_by_key, periods_by_key=periods_by_key,
            )
            if matched is not None and len(matched):
                total += _estimate_poss(matched)
            continue
        counts = entry.get('poss') if entry else {}
        total += float(_lookup_entity(counts, entity_id) or 0)
    return total


def _leaves(entity_id, game_ids, pbp_by_fixture, period, org_id=None):
    totals = {key: 0 for key in _LEAF_KEYS}
    period_ids = _period_ids(period)
    for fixture_id in game_ids:
        pbp = (pbp_by_fixture or {}).get(fixture_id)
        entry = _pbp_slice_stats(
            org_id, fixture_id, pbp, period_ids, (entity_id,), allow_confirmed=True,
        )
        if entry is None:
            continue
        splits = entry.get('leaves') if entry else {}
        bucket = _lookup_entity(splits, entity_id) or {}
        for key in _LEAF_KEYS:
            value = bucket.get(key, 0)
            try:
                totals[key] += 0 if value == '' else int(value)
            except (TypeError, ValueError):
                continue
    return totals


def _pbp_coverage(org_id, game_ids, pbp_by_fixture, period):
    """Count matched fixtures that have play-by-play (raw or warm CONFIRMED summary)."""
    seen = []
    seen_set = set()
    for fixture_id in game_ids or ():
        fid = str(fixture_id)
        if fid not in seen_set:
            seen_set.add(fid)
            seen.append(fid)
    period_ids = _period_ids(period)
    period_key = None if period_ids is None else tuple(sorted(int(pid) for pid in period_ids))
    ok = 0
    for fid in seen:
        pbp = (pbp_by_fixture or {}).get(fid)
        if pbp is not None and not getattr(pbp, 'empty', True):
            ok += 1
            continue
        if org_id is not None:
            summary = frame_store.get_pbp_summary(org_id, fid, allow_confirmed=True)
            if isinstance(summary, dict) and (summary.get('by_period') or {}).get(period_key) is not None:
                ok += 1
    matched = len(seen)
    return {'matched': matched, 'ok': ok, 'missing': max(0, matched - ok)}


def _pace_and_advanced(entity_id, summed, possessions, id_table, minutes):
    source = pd.DataFrame([summed])
    report = PostGameReport.__new__(PostGameReport)
    report.id_table = id_table or {}
    report.team_stats_df = source
    report.playbyplay_df = pd.DataFrame()
    report.regulation_minutes = minutes
    poss = {entity_id: possessions, str(entity_id): possessions}
    pace = report.get_team_advance_stats_df(
        source, share_mean=False, poss_by_entity=poss,
    ).iloc[0]
    advanced = report.get_team_advanced_df(source, poss_by_entity=poss).iloc[0]
    return pace, advanced


def _cell(text):
    return {
        'text': '' if text is None else str(text),
        'winner': False,
        'opp_best': False,
    }


def _parse_stat(text):
    raw = '' if text is None else str(text).strip()
    if not raw or raw.lower() in ('nan', 'none'):
        return None
    if raw.startswith('.') and raw[1:].replace('.', '', 1).isdigit():
        raw = '0' + raw
    if raw.endswith('%'):
        raw = raw[:-1].strip()
    try:
        return float(raw)
    except ValueError:
        return None


def next_team_sort(current, column):
    """Stat columns and Date cycle desc, asc, clear. TEAM and OPP cycle asc, desc, clear."""
    column = '' if column is None else str(column)
    if not column:
        return None
    direction = None
    if isinstance(current, dict) and current.get('column') == column:
        direction = current.get('direction')
    cycle = ('asc', 'desc', None) if column in ('Team', 'Opp') else ('desc', 'asc', None)
    if direction not in cycle:
        nxt = cycle[0]
    else:
        nxt = cycle[(cycle.index(direction) + 1) % len(cycle)]
    if nxt is None:
        return None
    return {'column': column, 'direction': nxt}


def _cell_text(row, column):
    if not isinstance(row, dict):
        return ''
    cell = row.get(column)
    if isinstance(cell, dict):
        text = cell.get('text')
    else:
        text = cell
    if text is None:
        return ''
    return str(text)


def _sort_number(text):
    raw = '' if text is None else str(text).strip()
    if ':' in raw:
        parts = raw.split(':')
        if len(parts) == 2:
            try:
                minutes = int(parts[0])
                seconds = int(parts[1])
            except ValueError:
                return None
            if minutes < 0 or seconds < 0:
                return None
            return minutes * 60 + seconds
    return _parse_stat(raw)


def _row_sort_ts(row):
    if isinstance(row, dict) and 'sort_ts' in row:
        return row.get('sort_ts')
    parsed = parse_timestamp(_cell_text(row, 'Date'))
    return float(parsed.value) if parsed is not None else None


def _pair_order(rows, column, direction):
    pinned = [
        index for index, row in enumerate(rows)
        if isinstance(row, dict) and row.get('summary')
    ]
    pinned_set = set(pinned)
    movable = [index for index in range(len(rows)) if index not in pinned_set]

    def team_key(index):
        text = _cell_text(rows[index], column)
        if direction == 'desc':
            return (tuple(-ord(ch) for ch in text), -index)
        return (text, index)

    def date_key(index):
        value = _row_sort_ts(rows[index])
        if value is None:
            return (1, 0.0, index)
        if direction == 'desc':
            return (0, -value, index)
        return (0, value, -index)

    def number_key(index):
        value = _sort_number(_cell_text(rows[index], column))
        if direction == 'desc':
            if value is None:
                return (1, 0, index)
            return (0, -value, index)
        if value is None:
            return (0, 0, index)
        return (1, value, index)

    if column in ('Team', 'Opp'):
        key_fn = team_key
    elif column == 'Date':
        key_fn = date_key
    else:
        key_fn = number_key
    movable.sort(key=key_fn)
    return pinned + movable


def order_team_cards(cards, sort):
    """Reorder every card by one team-row column. Opp stays under its team."""
    if not isinstance(cards, dict) or not isinstance(sort, dict):
        return cards
    column = sort.get('column')
    direction = sort.get('direction')
    if not column or direction not in ('asc', 'desc'):
        return cards
    source = None
    for name in ('team', 'key', 'pace', 'advanced'):
        card = cards.get(name)
        if isinstance(card, dict) and column in (card.get('columns') or []):
            source = card
            break
    if source is None:
        return cards
    rows = list(source.get('rows') or [])
    order = _pair_order(rows, column, direction)
    if order == list(range(len(rows))):
        return cards
    ordered = {}
    for name, card in cards.items():
        if not isinstance(card, dict):
            ordered[name] = card
            continue
        card_rows = list(card.get('rows') or [])
        opp_rows = list(card.get('opp_rows') or [])
        copied = dict(card)
        copied['rows'] = [card_rows[index] for index in order if index < len(card_rows)]
        copied['opp_rows'] = [opp_rows[index] for index in order if index < len(opp_rows)]
        ordered[name] = copied
    return ordered


def _paint_winners(rows, columns, flag='winner'):
    for column in columns:
        if column in _UNCOLORED:
            continue
        values = [_parse_stat(row[column]['text']) for row in rows]
        lower = column in _LOWER_IS_BETTER
        for index in winning_indexes(values, lower):
            rows[index][column][flag] = True


def _other_entities(frame, fixture_id, entity_id, entities_by_fixture=None):
    own = str(entity_id)
    if entities_by_fixture is not None:
        found = []
        seen = set()
        for entity in entities_by_fixture.get(str(fixture_id), ()):
            key = str(entity)
            if key == own or key in seen:
                continue
            seen.add(key)
            found.append(entity)
        return found
    columns = getattr(frame, 'columns', [])
    if frame is None or len(frame) == 0 or 'fixtureId' not in columns or 'entityId' not in columns:
        return []
    fixtures = frame['fixtureId'].astype(str)
    subset = frame.loc[fixtures == str(fixture_id)]
    found = []
    seen = set()
    for entity in subset['entityId'].tolist():
        key = str(entity)
        if key == own or key in seen:
            continue
        seen.add(key)
        found.append(entity)
    return found


def _opponent_inputs(
    entity_id, game_ids, totals, periods, pbp_by_fixture, period, org_id=None,
    totals_by_key=None, periods_by_key=None, entities_by_fixture=None,
):
    pieces = []
    possessions = 0.0
    leaves = {key: 0 for key in _LEAF_KEYS}
    source = totals if period in (None, '', 'all') else periods
    for fixture_id in game_ids:
        for other in _other_entities(
            source, fixture_id, entity_id, entities_by_fixture=entities_by_fixture,
        ):
            matched = _slice_rows(
                totals, periods, fixture_id, other, period,
                totals_by_key=totals_by_key, periods_by_key=periods_by_key,
            )
            if matched is None or len(matched) == 0:
                continue
            pieces.append(matched)
            possessions += _possessions(
                other, [fixture_id], totals, periods, pbp_by_fixture, period, org_id=org_id,
                totals_by_key=totals_by_key, periods_by_key=periods_by_key,
            )
            one = _leaves(other, [fixture_id], pbp_by_fixture, period, org_id=org_id)
            for key in _LEAF_KEYS:
                leaves[key] += one.get(key, 0)
    return _combine(pieces, entity_id), possessions, leaves


def _int_stat(value):
    return str(int(round(_num(value))))


def _build_four_card_rows(
    lead_cells, min_text, summed, leaves, pace, advanced, fmt_count,
    opp=False, sort_ts=None,
):
    def _lead():
        return {k: dict(v) for k, v in lead_cells.items()}

    team = _lead()
    team['Min'] = _cell('' if opp else min_text)
    team.update({
        '2M': _cell(fmt_count(summed.get('pointsTwoMade'))),
        '2A': _cell(fmt_count(summed.get('pointsTwoAttempted'))),
        '2FG%': _cell(shot_pct_display(summed.get('pointsTwoMade'), summed.get('pointsTwoAttempted'))),
        '3M': _cell(fmt_count(summed.get('pointsThreeMade'))),
        '3A': _cell(fmt_count(summed.get('pointsThreeAttempted'))),
        '3FG%': _cell(shot_pct_display(summed.get('pointsThreeMade'), summed.get('pointsThreeAttempted'))),
        'FTM': _cell(fmt_count(summed.get('freeThrowsMade'))),
        'FTA': _cell(fmt_count(summed.get('freeThrowsAttempted'))),
        'FT%': _cell(shot_pct_display(summed.get('freeThrowsMade'), summed.get('freeThrowsAttempted'))),
        'OR': _cell(fmt_count(summed.get('reboundsOffensive'))),
        'DR': _cell(fmt_count(summed.get('reboundsDefensive'))),
        'REB': _cell(fmt_count(summed.get('rebounds'))),
        'AST': _cell(fmt_count(summed.get('assists'))),
        'TO': _cell(fmt_count(summed.get('turnovers'))),
        'ST': _cell(fmt_count(summed.get('steals'))),
        'BS': _cell(fmt_count(summed.get('blocks'))),
        'PF': _cell(fmt_count(summed.get('foulsTotal'))),
        'FD': _cell(fmt_count(summed.get('foulsDrawn'))),
        'PTS': _cell(fmt_count(summed.get('points'))),
    })
    key = _lead()
    for column, field in _KEY_API:
        key[column] = _cell(fmt_count(summed.get(field)))
    for leaf in _LEAF_KEYS:
        key[leaf] = _cell(fmt_count(leaves.get(leaf, 0)))
    pace_row = _lead()
    pace_row.update({
        'Pace': _cell(pace.get('Pace')),
        'eFG%': _cell(pace.get('eFG%')),
        'TO%': _cell(pace.get('TO%')),
        'ORB%': _cell(pace.get('ORB%')),
        'FT-R': _cell(pace.get('FT-R')),
    })
    advanced_row = _lead()
    advanced_row.update({
        'PPP': _cell(advanced.get('PPP')),
        'AS/TO': _cell(advanced.get('AS/TO')),
        'AST%': _cell(advanced.get('AST%')),
        '3P-R': _cell(advanced.get('3P-R')),
        'TS%': _cell(advanced.get('TS%')),
    })
    for row in (team, key, pace_row, advanced_row):
        if opp:
            row['opp'] = True
        if sort_ts is not None:
            row['sort_ts'] = sort_ts
    return team, key, pace_row, advanced_row


def _stat_rows(label, games, summed, leaves, pace, advanced, opp=False, opp_label='Opp'):
    name = opp_label if opp else label
    lead_cells = {
        'Team': _cell(name),
        'GP': _cell('' if opp else str(games)),
    }
    return _build_four_card_rows(
        lead_cells,
        _mean_minutes(summed.get('minutes'), games),
        summed,
        leaves,
        pace,
        advanced,
        lambda value: _mean(value, games),
        opp=opp,
    )


def _game_log_stat_rows(
    date_text, date_href, team_label, opp_col_label, summed, leaves, pace, advanced,
    opp=False, sort_ts=None,
):
    if opp:
        lead_cells = {
            'Date': _cell(''),
            'Team': _cell('Opp'),
            'Opp': _cell(''),
        }
        min_text = ''
    else:
        lead_cells = {
            'Date': {'text': date_text, 'href': date_href, 'winner': False, 'opp_best': False},
            'Team': _cell(team_label),
            'Opp': _cell(opp_col_label),
        }
        min_text = minutes_to_mmss(clock_to_seconds(summed.get('minutes')) or 0)
    return _build_four_card_rows(
        lead_cells,
        min_text,
        summed,
        leaves,
        pace,
        advanced,
        _int_stat,
        opp=opp,
        sort_ts=sort_ts,
    )


def _entity_text(value):
    if value is None:
        return ''
    try:
        if pd.isna(value):
            return ''
    except TypeError:
        pass
    text = str(value).strip()
    if not text or text.lower() in ('nan', 'none'):
        return ''
    return text


def _menu(found, all_label):
    ordered = sorted(found.items(), key=lambda item: (item[1], item[0]))
    options = [{'label': all_label, 'value': 'all'}]
    options.extend(
        {'label': name, 'value': entity} for entity, name in ordered
    )
    return options, len(ordered) >= 2


def _club_namer(id_table):
    def name_of(record, side):
        key = 'teamIdHome' if side == 'home' else 'teamIdAway'
        entity = _entity_text(record.get(key))
        if not entity:
            return None
        name = display_name(id_table, entity)
        if not name or name == TEAM_TBD:
            return None
        return entity, name
    return name_of


def team_menu(records, id_table):
    """Named clubs on ``records``. The first option is All Teams."""
    return named_side_options(
        records, _club_namer(id_table), TEAM_ALL_LABEL, TEAM_ALL,
    )


def opponent_menu(records, id_table):
    """Named clubs on ``records``. The first option is vs All Teams."""
    return named_side_options(
        records, _club_namer(id_table), OPPONENT_ALL_LABEL, OPPONENT_ALL,
        prefix='vs ',
    )


def stadium_menu(records, id_table):
    """Venues on the finished games of one game type."""
    found = {}
    for record in records or []:
        if not isinstance(record, dict):
            continue
        venue = _entity_text(record.get('venueId'))
        if not venue or display_name(id_table, venue) == TEAM_TBD:
            continue
        found.setdefault(venue, display_name(id_table, venue))
    return _menu(found, STADIUM_ALL_LABEL)


def _coerce_menu(value, options, visible, default='all'):
    if not visible:
        return default
    text = _entity_text(value) or default
    if text == default:
        return default
    ids = {item['value'] for item in options if item['value'] != default}
    if text in ids:
        return text
    return default


def _coerce_site(value):
    text = _entity_text(value) or SITE_ALL
    if text in ('all', 'away', 'home'):
        return text
    return SITE_ALL


def menus_from_schedule(
    schedule, id_table, requested_type, team, opponent, stadium, site, reset=False,
):
    """Team, opponent, and stadium menus for one game type.

    Team and opponent use every named club on that type, including games that
    have not been played. Stadium stays on the finished games. ``reset`` puts
    the four filters back to All.
    """
    options = fixture_type_options(schedule)
    selected_type = choose_game_type(options, None if reset else requested_type)
    type_rows = _rows_of_type(schedule, selected_type) if selected_type else []
    finished = _finished_rows(schedule, selected_type) if selected_type else []
    team_options, team_visible = team_menu(type_rows, id_table)
    opponent_options, opponent_visible = opponent_menu(type_rows, id_table)
    stadium_options, stadium_visible = stadium_menu(finished, id_table)
    if reset:
        selected_team = TEAM_ALL
        selected_opponent = OPPONENT_ALL
        selected_stadium = STADIUM_ALL
        selected_site = SITE_ALL
    else:
        selected_team = _coerce_menu(team, team_options, team_visible, TEAM_ALL)
        selected_opponent = _coerce_menu(opponent, opponent_options, opponent_visible)
        if selected_team != TEAM_ALL and selected_team == selected_opponent:
            selected_opponent = OPPONENT_ALL
        selected_stadium = _coerce_menu(stadium, stadium_options, stadium_visible)
        selected_site = _coerce_site(site)
    shown_opponents = [
        item for item in opponent_options
        if item['value'] == OPPONENT_ALL or item['value'] != selected_team
    ]
    return {
        'game_types': options,
        'game_type': selected_type,
        'game_type_visible': len(options) > 1,
        'team': selected_team,
        'team_options': team_options,
        'team_visible': team_visible,
        'opponent': selected_opponent,
        'opponent_options': shown_opponents,
        'opponent_width_labels': [item['label'] for item in opponent_options],
        'opponent_visible': opponent_visible,
        'stadium': selected_stadium,
        'stadium_options': stadium_options,
        'stadium_visible': stadium_visible,
        'site': selected_site,
        'finished': finished,
    }


def _sides(record):
    if not isinstance(record, dict):
        return '', ''
    return _entity_text(record.get('teamIdHome')), _entity_text(record.get('teamIdAway'))


def _rows_for_chips(included, stadium, opponent):
    rows = []
    for record in included or []:
        if stadium != STADIUM_ALL and _entity_text(record.get('venueId')) != stadium:
            continue
        if opponent != OPPONENT_ALL:
            home, away = _sides(record)
            if opponent not in (home, away):
                continue
        rows.append(record)
    return rows


def _game_passes(record, entity_id, opponent, stadium, site):
    if not isinstance(record, dict):
        return False
    if stadium != STADIUM_ALL and _entity_text(record.get('venueId')) != stadium:
        return False
    home, away = _sides(record)
    own = str(entity_id)
    if opponent != OPPONENT_ALL:
        if own == opponent or own not in (home, away) or opponent not in (home, away):
            return False
    if site == 'home':
        return home == own
    if site == 'away':
        return away == own
    return True


def _other_side(record, entity_id):
    home, away = _sides(record)
    own = str(entity_id)
    if home == own:
        return away
    if away == own:
        return home
    return ''


def _mark_summary(rows):
    for row in rows:
        row['summary'] = True
    return rows


def _side_inputs(
    entity, game_ids, totals, periods, pbp_by_fixture, period, id_table, minutes,
    org_id=None, totals_by_key=None, periods_by_key=None, entities_by_fixture=None,
):
    pieces = []
    for fixture_id in game_ids:
        matched = _slice_rows(
            totals, periods, fixture_id, entity, period,
            totals_by_key=totals_by_key, periods_by_key=periods_by_key,
        )
        if matched is not None and len(matched):
            pieces.append(matched)
    summed = _combine(pieces, entity)
    possessions = _possessions(
        entity, game_ids, totals, periods, pbp_by_fixture, period, org_id=org_id,
        totals_by_key=totals_by_key, periods_by_key=periods_by_key,
    )
    leaves = _leaves(entity, game_ids, pbp_by_fixture, period, org_id=org_id)
    pace, advanced = _pace_and_advanced(entity, summed, possessions, id_table, minutes)
    opp_summed, opp_poss, opp_leaves = _opponent_inputs(
        entity, game_ids, totals, periods, pbp_by_fixture, period, org_id=org_id,
        totals_by_key=totals_by_key, periods_by_key=periods_by_key,
        entities_by_fixture=entities_by_fixture,
    )
    opp_pace, opp_advanced = _pace_and_advanced(
        entity, opp_summed, opp_poss, id_table, minutes,
    )
    return summed, leaves, pace, advanced, opp_summed, opp_leaves, opp_pace, opp_advanced


def _collect_side(
    entity, game_ids, label, opp_label, totals, periods, pbp_by_fixture,
    period, id_table, minutes, summary=False, org_id=None,
    totals_by_key=None, periods_by_key=None, entities_by_fixture=None,
):
    summed, leaves, pace, advanced, opp_summed, opp_leaves, opp_pace, opp_advanced = _side_inputs(
        entity, game_ids, totals, periods, pbp_by_fixture, period, id_table, minutes,
        org_id=org_id, totals_by_key=totals_by_key, periods_by_key=periods_by_key,
        entities_by_fixture=entities_by_fixture,
    )
    team, key, pace_row, advanced_row = _stat_rows(
        label, len(game_ids), summed, leaves, pace, advanced,
    )
    opp_team, opp_key, opp_pace_row, opp_advanced_row = _stat_rows(
        label, len(game_ids), opp_summed, opp_leaves, opp_pace, opp_advanced,
        opp=True, opp_label=opp_label,
    )
    if summary:
        _mark_summary((
            team, key, pace_row, advanced_row,
            opp_team, opp_key, opp_pace_row, opp_advanced_row,
        ))
    return (
        team, key, pace_row, advanced_row,
        opp_team, opp_key, opp_pace_row, opp_advanced_row,
    )


def _paint_pair(rows, opp_rows, columns):
    _paint_winners([row for row in rows if not row.get('summary')], columns)
    _paint_winners(
        [row for row in opp_rows if not row.get('summary')], columns, 'opp_best',
    )


def build_team_cards(
    fixtures, totals, periods, pbp_by_fixture, id_table, minutes, game_type, period,
    opponent=OPPONENT_ALL, stadium=STADIUM_ALL, site=SITE_ALL, team=TEAM_ALL, org_id=None,
    totals_by_key=None, periods_by_key=None, entities_by_fixture=None,
):
    """Pure card payload for fixtures and stats already in memory."""
    schedule = _records(fixtures) if not isinstance(fixtures, list) else list(fixtures)
    menus = menus_from_schedule(
        schedule, id_table, game_type, team, opponent, stadium, site,
    )
    options = menus['game_types']
    selected_type = menus['game_type']
    included = menus['finished']
    team_options = menus['team_options']
    team_visible = menus['team_visible']
    shown_opponents = menus['opponent_options']
    opponent_visible = menus['opponent_visible']
    stadium_options = menus['stadium_options']
    stadium_visible = menus['stadium_visible']
    selected_team = menus['team']
    selected_opponent = menus['opponent']
    selected_stadium = menus['stadium']
    selected_site = menus['site']
    width_labels = menus['opponent_width_labels']
    chip_rows = _rows_for_chips(included, selected_stadium, selected_opponent)
    if selected_team != TEAM_ALL:
        chip_rows = [row for row in chip_rows if selected_team in _sides(row)]
    fixture_ids = [str(row.get('fixtureId')) for row in chip_rows]
    by_fixture = {str(row.get('fixtureId')): row for row in chip_rows}
    # Menu labels are "vs {name}". The Opp cell keeps the bare name.
    opp_label = 'Opp'
    if selected_opponent != OPPONENT_ALL:
        bare = display_name(id_table, selected_opponent)
        if bare != TEAM_TBD:
            opp_label = bare
    period_rows = periods
    if period_rows is not None and len(period_rows) and 'fixtureId' in period_rows.columns:
        mask = period_rows['fixtureId'].astype(str).isin(fixture_ids)
        period_rows = period_rows.loc[mask]
    chips = period_chips_for_ids(
        period_rows['periodId'].tolist() if period_rows is not None and len(period_rows) and 'periodId' in period_rows.columns else []
    )
    chip_values = {item['value'] for item in chips}
    selected_period = period if period in chip_values else 'all'
    entities = _entities(
        totals, periods, fixture_ids, selected_period,
        totals_by_key=totals_by_key, periods_by_key=periods_by_key,
        entities_by_fixture=entities_by_fixture,
    )
    named = []
    for entity in entities:
        if display_name(id_table, entity) == TEAM_TBD:
            continue
        named.append(entity)
    named.sort(key=lambda entity: (_raw_name(id_table, entity), str(entity)))

    buckets = [[] for _ in range(8)]
    used_fixture_ids = []

    def _push(parts):
        for bucket, part in zip(buckets, parts):
            bucket.append(part)

    if selected_team == TEAM_ALL:
        for entity in named:
            if selected_opponent != OPPONENT_ALL and str(entity) == selected_opponent:
                continue
            game_ids = [
                fixture_id for fixture_id in _game_ids_for_team(
                    entity, fixture_ids, totals, periods, selected_period,
                    totals_by_key=totals_by_key, periods_by_key=periods_by_key,
                )
                if _game_passes(
                    by_fixture.get(str(fixture_id)), entity,
                    selected_opponent, selected_stadium, selected_site,
                )
            ]
            if not game_ids:
                continue
            used_fixture_ids.extend(game_ids)
            _push(_collect_side(
                entity, game_ids, display_name(id_table, entity), opp_label,
                totals, periods, pbp_by_fixture, selected_period, id_table, minutes,
                org_id=org_id, totals_by_key=totals_by_key, periods_by_key=periods_by_key,
                entities_by_fixture=entities_by_fixture,
            ))
    else:
        own_name = display_name(id_table, selected_team)
        played = [
            fixture_id for fixture_id in _game_ids_for_team(
                selected_team, fixture_ids, totals, periods, selected_period,
                totals_by_key=totals_by_key, periods_by_key=periods_by_key,
            )
            if _game_passes(
                by_fixture.get(str(fixture_id)), selected_team,
                selected_opponent, selected_stadium, selected_site,
            )
        ]
        used_fixture_ids.extend(played)
        groups = {}
        for fixture_id in played:
            other = _other_side(by_fixture.get(str(fixture_id)), selected_team)
            if not other or display_name(id_table, other) == TEAM_TBD:
                continue
            groups.setdefault(other, []).append(fixture_id)
        ordered = sorted(
            groups.items(),
            key=lambda item: (_raw_name(id_table, item[0]), str(item[0])),
        )
        if selected_opponent == OPPONENT_ALL and played:
            _push(_collect_side(
                selected_team, played, own_name, 'Opp',
                totals, periods, pbp_by_fixture, selected_period, id_table, minutes,
                summary=True, org_id=org_id, totals_by_key=totals_by_key,
                periods_by_key=periods_by_key, entities_by_fixture=entities_by_fixture,
            ))
        for other, game_ids in ordered:
            _push(_collect_side(
                selected_team, game_ids, own_name + ' vs', display_name(id_table, other),
                totals, periods, pbp_by_fixture, selected_period, id_table, minutes,
                org_id=org_id, totals_by_key=totals_by_key, periods_by_key=periods_by_key,
                entities_by_fixture=entities_by_fixture,
            ))
    (
        team_rows, key_rows, pace_rows, advanced_rows,
        opp_team_rows, opp_key_rows, opp_pace_rows, opp_advanced_rows,
    ) = buckets
    _paint_pair(team_rows, opp_team_rows, _TEAM_COLUMNS)
    _paint_pair(key_rows, opp_key_rows, _KEY_COLUMNS)
    _paint_pair(pace_rows, opp_pace_rows, _PACE_COLUMNS)
    _paint_pair(advanced_rows, opp_advanced_rows, _ADVANCED_COLUMNS)
    visible = bool(team_rows)
    coverage = _pbp_coverage(org_id, used_fixture_ids, pbp_by_fixture, selected_period) if visible else {'matched': 0, 'ok': 0, 'missing': 0}
    return {
        'game_types': options,
        'game_type': selected_type,
        'game_type_visible': len(options) > 1,
        'period': selected_period if visible else 'all',
        'period_chips': chips if visible else [],
        'period_visible': visible and bool(chips),
        'empty': not visible,
        'pbp_coverage': coverage,
        'team': selected_team,
        'team_options': team_options,
        'team_visible': team_visible,
        'show_opp_locked': selected_team != TEAM_ALL,
        'opponent': selected_opponent,
        'opponent_options': shown_opponents,
        'opponent_width_labels': width_labels,
        'opponent_visible': opponent_visible,
        'stadium': selected_stadium,
        'stadium_options': stadium_options,
        'stadium_visible': stadium_visible,
        'site': selected_site,
        'cards': None if not visible else {
            'pace': {
                'id': 'pace', 'title': PACE_CARD_TITLE, 'columns': list(_PACE_COLUMNS),
                'rows': pace_rows, 'opp_rows': opp_pace_rows,
            },
            'advanced': {
                'id': 'advanced', 'title': ADVANCED_CARD_TITLE, 'columns': list(_ADVANCED_COLUMNS),
                'rows': advanced_rows, 'opp_rows': opp_advanced_rows,
            },
            'key': {
                'id': 'key', 'title': KEY_CARD_TITLE, 'columns': list(_KEY_COLUMNS),
                'rows': key_rows, 'opp_rows': opp_key_rows,
            },
            'team': {
                'id': 'team', 'title': None, 'columns': list(_TEAM_COLUMNS),
                'rows': team_rows, 'opp_rows': opp_team_rows,
            },
        },
    }


def _log_date_text(value):
    parsed = parse_timestamp(value)
    if parsed is not None:
        return parsed.strftime('%Y-%m-%d')
    text = str(value or '').strip()
    if 'T' in text:
        return text.split('T', 1)[0]
    return text[:10] if len(text) >= 10 else text


def _log_opp_label(record, selected_team, opp_name):
    home, away = _sides(record)
    own = str(selected_team)
    if home == own:
        return 'vs ' + opp_name
    if away == own:
        return '@ ' + opp_name
    return opp_name


def build_team_game_logs(
    fixtures, totals, periods, pbp_by_fixture, id_table, minutes, game_type, period,
    opponent=OPPONENT_ALL, stadium=STADIUM_ALL, site=SITE_ALL, team=TEAM_ALL,
    league='plg', org_id=None,
    totals_by_key=None, periods_by_key=None, entities_by_fixture=None,
):
    """Single-game team log cards for one club after shared filters."""
    schedule = _records(fixtures) if not isinstance(fixtures, list) else list(fixtures)
    menus = menus_from_schedule(
        schedule, id_table, game_type, team, opponent, stadium, site,
    )
    selected_type = menus['game_type']
    included = menus['finished']
    selected_team = menus['team']
    selected_opponent = menus['opponent']
    selected_stadium = menus['stadium']
    selected_site = menus['site']
    if not selected_team or selected_team == TEAM_ALL:
        return {
            'select_team': True,
            'empty': False,
            'period': 'all',
            'period_chips': [],
            'period_visible': False,
            'cards': None,
        }
    chip_rows = [
        row for row in _rows_for_chips(included, selected_stadium, selected_opponent)
        if selected_team in _sides(row)
    ]
    fixture_ids = [str(row.get('fixtureId')) for row in chip_rows]
    by_fixture = {str(row.get('fixtureId')): row for row in chip_rows}
    pos_by_fixture = {str(row.get('fixtureId')): idx for idx, row in enumerate(chip_rows)}
    period_rows = periods
    if period_rows is not None and len(period_rows) and 'fixtureId' in period_rows.columns:
        mask = period_rows['fixtureId'].astype(str).isin(fixture_ids)
        period_rows = period_rows.loc[mask]
    chips = period_chips_for_ids(
        period_rows['periodId'].tolist()
        if period_rows is not None and len(period_rows) and 'periodId' in period_rows.columns
        else []
    )
    chip_values = {item['value'] for item in chips}
    selected_period = period if period in chip_values else 'all'
    played = [
        fixture_id for fixture_id in _game_ids_for_team(
            selected_team, fixture_ids, totals, periods, selected_period,
            totals_by_key=totals_by_key, periods_by_key=periods_by_key,
        )
        if _game_passes(
            by_fixture.get(str(fixture_id)), selected_team,
            selected_opponent, selected_stadium, selected_site,
        )
    ]
    entries = []
    for fixture_id in played:
        record = by_fixture.get(str(fixture_id))
        other = _other_side(record, selected_team)
        if not other or display_name(id_table, other) == TEAM_TBD:
            continue
        start = parse_timestamp((record or {}).get('startTimeLocal'))
        sort_ts = float(start.value) if start is not None else None
        entries.append((
            sort_ts is not None,
            sort_ts if sort_ts is not None else 0.0,
            pos_by_fixture.get(str(fixture_id), 0),
            fixture_id,
            record,
            other,
            sort_ts,
        ))
    entries.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)

    own_name = display_name(id_table, selected_team)
    league_slug = str(league or 'plg').strip().lower()
    buckets = [[] for _ in range(8)]
    for _has_ts, _ts_val, _pos, fixture_id, record, other, sort_ts in entries:
        opp_name = display_name(id_table, other)
        date_text = _log_date_text((record or {}).get('startTimeLocal'))
        date_href = '/game/{0}/{1}'.format(league_slug, fixture_id)
        opp_col_label = _log_opp_label(record, selected_team, opp_name)
        summed, leaves, pace, advanced, opp_summed, opp_leaves, opp_pace, opp_advanced = _side_inputs(
            selected_team, [fixture_id], totals, periods, pbp_by_fixture,
            selected_period, id_table, minutes, org_id=org_id,
            totals_by_key=totals_by_key, periods_by_key=periods_by_key,
            entities_by_fixture=entities_by_fixture,
        )
        team_part = _game_log_stat_rows(
            date_text, date_href, own_name, opp_col_label,
            summed, leaves, pace, advanced, sort_ts=sort_ts,
        )
        opp_part = _game_log_stat_rows(
            date_text, date_href, own_name, opp_col_label,
            opp_summed, opp_leaves, opp_pace, opp_advanced,
            opp=True, sort_ts=sort_ts,
        )
        for bucket, item in zip(buckets, team_part + opp_part):
            bucket.append(item)

    (
        team_rows, key_rows, pace_rows, advanced_rows,
        opp_team_rows, opp_key_rows, opp_pace_rows, opp_advanced_rows,
    ) = buckets
    _paint_pair(team_rows, opp_team_rows, _LOG_TEAM_COLUMNS)
    _paint_pair(key_rows, opp_key_rows, _LOG_KEY_COLUMNS)
    _paint_pair(pace_rows, opp_pace_rows, _LOG_PACE_COLUMNS)
    _paint_pair(advanced_rows, opp_advanced_rows, _LOG_ADVANCED_COLUMNS)
    visible = bool(team_rows)
    log_ids = [item[3] for item in entries]
    coverage = _pbp_coverage(org_id, log_ids, pbp_by_fixture, selected_period) if visible else {'matched': 0, 'ok': 0, 'missing': 0}
    return {
        'select_team': False,
        'empty': not visible,
        'period': selected_period if visible else 'all',
        'period_chips': chips if visible else [],
        'period_visible': visible and bool(chips),
        'pbp_coverage': coverage,
        'cards': None if not visible else {
            'pace': {
                'id': 'pace', 'title': PACE_CARD_TITLE, 'columns': list(_LOG_PACE_COLUMNS),
                'rows': pace_rows, 'opp_rows': opp_pace_rows,
            },
            'advanced': {
                'id': 'advanced', 'title': ADVANCED_CARD_TITLE, 'columns': list(_LOG_ADVANCED_COLUMNS),
                'rows': advanced_rows, 'opp_rows': opp_advanced_rows,
            },
            'key': {
                'id': 'key', 'title': KEY_CARD_TITLE, 'columns': list(_LOG_KEY_COLUMNS),
                'rows': key_rows, 'opp_rows': opp_key_rows,
            },
            'team': {
                'id': 'team', 'title': None, 'columns': list(_LOG_TEAM_COLUMNS),
                'rows': team_rows, 'opp_rows': opp_team_rows,
            },
        },
    }


def _normalize_items(items, with_period):
    records = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        stats = item.get('statistics') if isinstance(item.get('statistics'), dict) else {}
        row = dict(stats)
        for key, value in item.items():
            if key == 'statistics':
                continue
            row.setdefault(key, value)
        row['fixtureId'] = item.get('fixtureId') or row.get('fixtureId')
        row['entityId'] = item.get('entityId') or row.get('entityId')
        if with_period:
            row['periodId'] = item.get('periodId') if item.get('periodId') is not None else row.get('periodId')
        records.append(row)
    return pd.DataFrame(records)


def _split_into_frames(org_id, schedule, totals, periods):
    status = {}
    for record in schedule:
        fixture_id = str(record.get('fixtureId') or '').strip()
        if fixture_id:
            status[fixture_id] = record.get('status')
    if totals is not None and len(totals) and 'fixtureId' in totals.columns:
        for fixture_id, group in totals.groupby(totals['fixtureId'].astype(str)):
            frame_store.store(
                org_id, fixture_id, status=status.get(str(fixture_id)),
                team_df=group, touch=('team_df',),
            )
    if periods is not None and len(periods) and 'fixtureId' in periods.columns:
        for fixture_id, group in periods.groupby(periods['fixtureId'].astype(str)):
            frame_store.store(
                org_id, fixture_id, status=status.get(str(fixture_id)),
                periods_df=group, touch=('periods_df',),
            )


def _remember_report_pbp(org_id, row):
    fixture_id = str(row.get('fixtureId'))
    frame = frame_store.peek(org_id, fixture_id)
    if frame_store.piece_fresh(frame, 'playbyplay_df'):
        return False
    report = peek_finished_report(fixture_id, org_id)
    pbp = getattr(report, 'playbyplay_df', None) if report is not None else None
    if pbp is None:
        return False
    frame_store.store(
        org_id, fixture_id, status=row.get('status'),
        playbyplay_df=pbp, touch=('playbyplay_df',),
    )
    return True


def _warm_confirmed_summaries(org_id, row, frame):
    """Populate compact CONFIRMED summaries before raw playbyplay_df can evict."""
    if frame is None or getattr(frame, 'empty', True):
        return
    fixture_id = str((row or {}).get('fixtureId') or '').strip()
    if not fixture_id:
        return
    pbp_id = id(frame)
    try:
        annotated = annotate_possessions(frame)
        entities = []
        if 'entityId' in getattr(annotated, 'columns', []):
            seen = set()
            for val in annotated['entityId'].tolist():
                if val is None or val == '':
                    continue
                try:
                    if pd.isna(val):
                        continue
                except TypeError:
                    pass
                if val not in seen:
                    seen.add(val)
                    entities.append(val)
        present_periods = set()
        if 'periodId' in getattr(annotated, 'columns', []):
            for raw_pid in annotated['periodId'].tolist():
                try:
                    if raw_pid is None or pd.isna(raw_pid):
                        continue
                    present_periods.add(int(raw_pid))
                except (TypeError, ValueError):
                    continue
        slice_keys = [None]
        for pid in sorted(present_periods):
            slice_keys.append((pid,))
        if 1 in present_periods and 2 in present_periods:
            slice_keys.append((1, 2))
        if 3 in present_periods and 4 in present_periods:
            slice_keys.append((3, 4))
        by_period = {}
        for pkey in slice_keys:
            by_period[pkey] = {
                'poss': possession_counts(annotated, pkey),
                'leaves': _flag_split_counts(annotated, entities, pkey),
            }
        frame_store.set_pbp_summary(
            org_id, fixture_id, pbp_id, {'by_period': by_period}, confirmed=True,
        )
    except Exception:
        pass
    try:
        shot_summary = fixture_shot_summary(frame, fixture_id=fixture_id)
        frame_store.set_shot_summary(
            org_id, fixture_id, pbp_id, shot_summary, confirmed=True,
        )
    except Exception:
        pass
    home = _entity_text((row or {}).get('teamIdHome'))
    away = _entity_text((row or {}).get('teamIdAway'))
    if not home or not away:
        return
    try:
        from synergy_reporter.rotation import team_on_court_seconds
        from synergy_reporter.team_lineups import _walk_game as _walk_lineup_game
        from synergy_reporter.team_rotation import _walk_payload, infer_opening_five

        seeded = {}
        for team_id in (home, away):
            opening = infer_opening_five(frame, team_id)
            if opening:
                seeded[team_id] = opening
        if len(seeded) == 2:
            payload = _walk_payload(frame, seeded, home, away)
            if team_on_court_seconds(payload, home) > 0 or team_on_court_seconds(payload, away) > 0:
                frame_store.set_rotation_summary(
                    org_id, fixture_id, pbp_id,
                    {'payload': payload, 'starters': seeded, 'official_tried': False},
                    confirmed=True,
                )
                frame_store.set_fixture_starters(org_id, fixture_id, seeded)
            built = _walk_lineup_game(
                {'fixture_id': fixture_id, 'home': home, 'away': away, 'pbp': frame},
                seeded,
            )
            if built is not None:
                frame_store.set_lineup_summary(
                    org_id, fixture_id, pbp_id, built, confirmed=True,
                )
    except Exception:
        pass


def _download_pbp(org_id, row, preserve_existing=False):
    fixture_id = str(row.get('fixtureId'))
    status = row.get('status')

    def _build():
        try:
            payload = Communicator_pbp(org_id, fixture_id, status)
            frame = Parser._pbp_df_from_json(payload)
            frame_store.store(
                org_id, fixture_id, status=status,
                playbyplay_df=frame, touch=('playbyplay_df',),
            )
            if normalize_status(status) == 'CONFIRMED':
                _warm_confirmed_summaries(org_id, row, frame)
        except SynergyAuthError:
            raise
        except Exception:
            log_unexpected.exception('team stats play-by-play failed fixture=%s', fixture_id)
            if preserve_existing:
                existing = frame_store.peek(org_id, fixture_id)
                if existing is not None and existing.playbyplay_df is not None:
                    return
            frame_store.store(
                org_id, fixture_id, status=status,
                pbp_failed=True, touch=('playbyplay_df',),
            )
    frame_store.singleflight((org_id, fixture_id, 'pbp'), _build)


def _has_confirmed_summary(org_id, fixture_id, summary_kind):
    if summary_kind == 'pbp':
        return frame_store.get_pbp_summary(org_id, fixture_id, allow_confirmed=True) is not None
    if summary_kind == 'shot':
        return frame_store.get_shot_summary(org_id, fixture_id, allow_confirmed=True) is not None
    if summary_kind == 'rotation':
        return frame_store.get_rotation_summary(org_id, fixture_id, allow_confirmed=True) is not None
    return frame_store.get_lineup_summary(org_id, fixture_id, allow_confirmed=True) is not None


def _pbp_pending(org_id, rows, allow_confirmed_summary=False, summary_kind='lineup'):
    """Rows whose play-by-play is not already in memory.

    Fresh frame-store pieces are skipped. A finished report that already holds
    the frame is copied in and skipped, so that copy is not a Synergy download.
    When ``allow_confirmed_summary`` is True, finalized games that already have
    the requested warm ``CONFIRMED`` summary are skipped as well.
    """
    pending = []
    for row in rows or []:
        fixture_id = str(row.get('fixtureId') or '').strip()
        if not fixture_id:
            continue
        if (
            allow_confirmed_summary
            and normalize_status(row.get('status')) == 'CONFIRMED'
            and _has_confirmed_summary(org_id, fixture_id, summary_kind)
        ):
            continue
        frame = frame_store.peek(org_id, fixture_id)
        if frame_store.piece_fresh(frame, 'playbyplay_df'):
            continue
        if _remember_report_pbp(org_id, row):
            continue
        pending.append(row)
    return pending


def _pbp_missing(org_id, rows, summary_kind='pbp'):
    """Rows whose play-by-play is absent from memory (ignoring FINISHED TTL)."""
    missing = []
    for row in rows or []:
        fixture_id = str(row.get('fixtureId') or '').strip()
        if not fixture_id:
            continue
        if (
            normalize_status(row.get('status')) == 'CONFIRMED'
            and _has_confirmed_summary(org_id, fixture_id, summary_kind)
        ):
            continue
        frame = frame_store.peek(org_id, fixture_id)
        if frame is not None and (frame.playbyplay_df is not None or frame.pbp_failed):
            continue
        if _remember_report_pbp(org_id, row):
            continue
        missing.append(row)
    return missing


def _ensure_pbp(org_id, rows, allow_confirmed_summary=False, summary_kind='lineup'):
    pending = _pbp_pending(
        org_id, rows,
        allow_confirmed_summary=allow_confirmed_summary,
        summary_kind=summary_kind,
    )
    if not pending:
        return 0
    chunk_size = max(1, int(frame_store.RAW_PBP_LRU_LIMIT))
    if len(pending) > chunk_size and summary_kind in ('rotation', 'lineup'):
        for start in range(0, len(pending), chunk_size):
            chunk = pending[start:start + chunk_size]
            run_wave([lambda row=row: _download_pbp(org_id, row) for row in chunk])
            _warm_chunk_summaries(org_id, chunk, summary_kind)
    else:
        run_wave([lambda row=row: _download_pbp(org_id, row) for row in pending])
    return len(pending)


def type_needs_download(league, season_id, game_type):
    """True when showing this game type still has to call Synergy.

    No organization or no season bundle means the click must hit the API.
    A blank type has nothing to download. Pending rows are the same set
    ``_ensure_pbp`` would fetch.
    """
    org_id = organization_for_league(league)
    if org_id is None or not season_id:
        return True
    if is_latest_season(org_id, season_id):
        if frame_store.get_latest_snapshot(org_id, season_id) is not None:
            return False
    with _bundle_lock:
        bundle = _bundles.get((org_id, season_id))
    if not bundle:
        return True
    chosen = plain_fixture_type(game_type)
    if not chosen:
        return False
    return bool(_pbp_pending(
        org_id, _finished_rows(bundle.get('schedule') or [], chosen),
        allow_confirmed_summary=True, summary_kind='pbp',
    ))


def _pbp_map(org_id, rows):
    found = {}
    for row in rows:
        fixture_id = str(row.get('fixtureId'))
        frame = frame_store.peek(org_id, fixture_id)
        if frame is None or frame.pbp_failed or frame.playbyplay_df is None:
            found[fixture_id] = None
        else:
            found[fixture_id] = frame.playbyplay_df
    return found


def _bundle_complete(bundle):
    if not isinstance(bundle, dict):
        return False
    return all(
        bundle.get(key) is not None
        for key in ('schedule', 'totals', 'periods', 'id_table')
    )


def _pin_schedule(org_id, season_id, schedule):
    finished_ids = [
        str(row.get('fixtureId'))
        for row in schedule or []
        if is_finished_status(row.get('status')) and row.get('fixtureId')
    ]
    frame_store.pin_season(org_id, season_id, finished_ids)


def _attach_frame_indexes(entry):
    if not isinstance(entry, dict):
        return
    if entry.get('totals') is not None or entry.get('periods') is not None:
        if 'totals_by_key' not in entry or 'periods_by_key' not in entry:
            t_idx, p_idx, e_idx = build_frame_indexes(
                entry.get('totals'), entry.get('periods'),
            )
            entry['totals_by_key'] = t_idx
            entry['periods_by_key'] = p_idx
            entry['entities_by_fixture'] = e_idx


def _store_bundle(org_id, season_id, entry, pin=True):
    _attach_frame_indexes(entry)
    if pin:
        frame_store.store_season_bundle(org_id, season_id, entry)
        return
    key = (org_id, season_id)
    with _bundle_lock:
        prev = _bundles.get(key)
        if 'data_version' not in entry:
            prev_ver = int(prev.get('data_version') or 0) if isinstance(prev, dict) else 0
            entry['data_version'] = prev_ver + 1
        _bundles[key] = entry
        if hasattr(_bundles, 'move_to_end'):
            _bundles.move_to_end(key)
            while len(_bundles) > frame_store.SEASON_BUNDLE_LRU_LIMIT:
                _bundles.popitem(last=False)


def _load_schedule(org_id, season_id, reuse=True, pin=True, honor_ttl=False):
    """Fixture list and id table. Does not download totals or play-by-play.

    A fresh partial list is reused. A complete bundle is reused until a scope
    refresh asks for ``reuse=False`` or ``honor_ttl=True`` after
    ``SHORT_CACHE_SECONDS``. That refresh keeps totals already stored so the
    card paint can replace them without a second fixture-list call.
    """
    key = (org_id, season_id)
    now = wall_now()
    with _bundle_lock:
        current = _bundles.get(key)
    has_list = (
        isinstance(current, dict)
        and current.get('schedule') is not None
        and current.get('id_table') is not None
    )
    fresh = has_list and elapsed_since(current.get('fetched_at', 0), now=now) < SHORT_CACHE_SECONDS
    if reuse and has_list and (fresh or (not honor_ttl and _bundle_complete(current))):
        return current
    box = []
    token = _cache_hits.set(box)
    try:
        season_df, id_table = run_wave([
            lambda: Parser.parse_season_game_list_df(org_id, season_id),
            lambda: Parser.parse_id_tables(org_id),
        ])
    finally:
        _cache_hits.reset(token)
    schedule = _records(season_df)
    network = any(not hit for hit in box)
    previous_stamp = current.get('stamp') if isinstance(current, dict) else None
    stamp = previous_stamp if previous_stamp and not network else taipei_now_label()
    entry = {
        'schedule': schedule,
        'id_table': id_table or {},
        'stamp': stamp,
        'fetched_at': wall_now(),
    }
    if isinstance(current, dict):
        if current.get('totals') is not None:
            entry['totals'] = current['totals']
        if current.get('periods') is not None:
            entry['periods'] = current['periods']
        if 'totals_by_key' in current:
            entry['totals_by_key'] = current['totals_by_key']
        if 'periods_by_key' in current:
            entry['periods_by_key'] = current['periods_by_key']
        if 'entities_by_fixture' in current:
            entry['entities_by_fixture'] = current['entities_by_fixture']
    _store_bundle(org_id, season_id, entry, pin=pin)
    return entry


def _needs_cards(org_id, bundle, game_type, season_id=None):
    """True when the four cards still need totals or this type's play-by-play."""
    if season_id and is_latest_season(org_id, season_id):
        if frame_store.get_latest_snapshot(org_id, season_id) is not None:
            return False
    if not _bundle_complete(bundle):
        return True
    chosen = plain_fixture_type(game_type)
    if not chosen:
        return False
    return bool(_pbp_pending(
        org_id, _finished_rows(bundle.get('schedule') or [], chosen),
        allow_confirmed_summary=True, summary_kind='pbp',
    ))


def _load_bundle(org_id, season_id, reason, force=False):
    key = (org_id, season_id)
    now = wall_now()
    with _bundle_lock:
        current = _bundles.get(key)
    if not force and _bundle_complete(current) and reason in ('chip', 'type', 'slice'):
        return current
    if (
        not force
        and _bundle_complete(current)
        and reason == 'scope'
        and elapsed_since(current.get('fetched_at', 0), now=now) < SHORT_CACHE_SECONDS
    ):
        return current
    if force or (_bundle_complete(current) and reason == 'scope'):
        schedule_entry = _load_schedule(org_id, season_id, reuse=False)
    else:
        schedule_entry = _load_schedule(org_id, season_id, reuse=True)
    box = []
    token = _cache_hits.set(box)
    try:
        total_rows, period_rows = run_wave([
            lambda: Communicator_totals(org_id, season_id),
            lambda: Communicator_periods(org_id, season_id),
        ])
    finally:
        _cache_hits.reset(token)
    schedule = schedule_entry.get('schedule') or []
    totals = _normalize_items(total_rows, with_period=False)
    periods = _normalize_items(period_rows, with_period=True)
    _split_into_frames(org_id, schedule, totals, periods)
    network = any(not hit for hit in box)
    stamp = schedule_entry.get('stamp') if not network else taipei_now_label()
    entry = {
        'schedule': schedule,
        'totals': totals,
        'periods': periods,
        'id_table': schedule_entry.get('id_table') or {},
        'stamp': stamp,
        'fetched_at': wall_now(),
    }
    _store_bundle(org_id, season_id, entry)
    return entry


def _error_payload(league, season_id, seasons):
    return {
        'ok': False,
        'empty': False,
        'message': ERROR_GAME,
        'next_step': '',
        'stamp': 'Last Update: —',
        'data_version': 0,
        'sync_warning': '',
        'league': league,
        'season_id': season_id,
        'seasons': seasons,
        'game_type': None,
        'game_types': [],
        'game_type_visible': False,
        'period': 'all',
        'period_chips': [],
        'period_visible': False,
        'team': TEAM_ALL,
        'team_options': [{'label': TEAM_ALL_LABEL, 'value': TEAM_ALL}],
        'team_visible': False,
        'show_opp_locked': False,
        'opponent': OPPONENT_ALL,
        'opponent_options': [{'label': OPPONENT_ALL_LABEL, 'value': OPPONENT_ALL}],
        'opponent_width_labels': [OPPONENT_ALL_LABEL],
        'opponent_visible': False,
        'stadium': STADIUM_ALL,
        'stadium_options': [{'label': STADIUM_ALL_LABEL, 'value': STADIUM_ALL}],
        'stadium_visible': False,
        'site': SITE_ALL,
        'cards': None,
    }


def _chrome_error(league, season_id, seasons):
    payload = _error_payload(league, season_id, seasons)
    payload['needs_cards'] = False
    return payload


def schedule_chrome(
    league, season_id=None, game_type=None, reset=False,
    team=TEAM_ALL, opponent=OPPONENT_ALL, stadium=STADIUM_ALL, site=SITE_ALL,
    pin=True, honor_ttl=False,
):
    """Menus from the fixture list. Play-by-play stays on the card paint."""
    key = str(league or '').strip().upper()
    seasons = [
        {'label': label, 'value': value}
        for label, value in selectable_seasons(key)
    ]
    org_id = organization_for_league(key)
    if org_id is None or not seasons:
        return _chrome_error(key or None, season_id, seasons)
    selected_season = (
        season_id if any(item['value'] == season_id for item in seasons)
        else seasons[0]['value']
    )
    if regulation_minutes(selected_season) is None:
        return _chrome_error(key, selected_season, seasons)
    try:
        if is_latest_season(org_id, selected_season):
            snap = ensure_latest_season_synced(org_id, selected_season)
            bundle = snap.bundle
            data_version = int(snap.data_version)
            sync_warning = str(snap.sync_warning or '')
        else:
            bundle = _load_schedule(
                org_id, selected_season, reuse=True, pin=pin, honor_ttl=honor_ttl,
            )
            data_version = int(bundle.get('data_version') or 0)
            sync_warning = ''
        menus = menus_from_schedule(
            bundle.get('schedule') or [],
            bundle.get('id_table') or {},
            game_type,
            team, opponent, stadium, site,
            reset=reset,
        )
    except SynergyAuthError:
        log_auth.exception('team stats schedule auth failed %s %s', key, selected_season)
        return _chrome_error(key, selected_season, seasons)
    except Exception:
        log_unexpected.exception('team stats schedule failed %s %s', key, selected_season)
        return _chrome_error(key, selected_season, seasons)
    chosen = menus['game_type']
    return {
        'ok': True,
        'needs_cards': _needs_cards(org_id, bundle, chosen, season_id=selected_season),
        'empty': True,
        'message': '',
        'next_step': '',
        'stamp': bundle.get('stamp'),
        'data_version': data_version,
        'sync_warning': sync_warning,
        'league': key,
        'season_id': selected_season,
        'seasons': seasons,
        'game_type': chosen,
        'game_types': menus['game_types'],
        'game_type_visible': menus['game_type_visible'],
        'period': 'all',
        'period_chips': [{'label': 'All', 'value': 'all'}],
        'period_visible': False,
        'team': menus['team'],
        'team_options': menus['team_options'],
        'team_visible': menus['team_visible'],
        'show_opp_locked': menus['team'] != TEAM_ALL,
        'opponent': menus['opponent'],
        'opponent_options': menus['opponent_options'],
        'opponent_width_labels': menus['opponent_width_labels'],
        'opponent_visible': menus['opponent_visible'],
        'stadium': menus['stadium'],
        'stadium_options': menus['stadium_options'],
        'stadium_visible': menus['stadium_visible'],
        'site': menus['site'],
        'cards': None,
    }


def team_stats_payload(
    league, season_id=None, game_type=None, period='all', reason='scope',
    opponent=OPPONENT_ALL, stadium=STADIUM_ALL, site=SITE_ALL, team=TEAM_ALL,
):
    """Load one season view and return the four Box Score team cards.

    ``reason`` is ``scope`` (entry, league, or season), ``type`` (game type),
    ``chip`` (period), or ``slice`` (opponent, stadium, or site). A chip or
    slice does not refetch and does not move Last Update.
    """
    key = str(league or '').strip().upper()
    seasons = [
        {'label': label, 'value': value}
        for label, value in selectable_seasons(key)
    ]
    org_id = organization_for_league(key)
    if org_id is None or not seasons:
        return _error_payload(key or None, season_id, seasons)
    selected_season = season_id if any(item['value'] == season_id for item in seasons) else seasons[0]['value']
    minutes = regulation_minutes(selected_season)
    if minutes is None:
        return _error_payload(key, selected_season, seasons)
    view_reason = reason if reason in ('scope', 'type', 'chip', 'slice') else 'scope'
    if view_reason == 'scope':
        opponent = OPPONENT_ALL
        stadium = STADIUM_ALL
        site = SITE_ALL
        team = TEAM_ALL
    latest = is_latest_season(org_id, selected_season)
    try:
        if latest:
            snap = ensure_latest_season_synced(org_id, selected_season)
            bundle = snap.bundle
            data_version = int(snap.data_version)
            sync_warning = str(snap.sync_warning or '')
            schedule = bundle['schedule']
            options = fixture_type_options(schedule)
            selected_type = choose_game_type(options, None if view_reason == 'scope' else game_type)
            pbp_by_fixture = {}
            totals_by_key = snap.totals_by_key
            periods_by_key = snap.periods_by_key
            entities_by_fixture = snap.entities_by_fixture
        else:
            with _bundle_lock:
                had_bundle = (org_id, selected_season) in _bundles
            bundle = _load_bundle(org_id, selected_season, view_reason)
            data_version = int(bundle.get('data_version') or 0)
            sync_warning = ''
            schedule = bundle['schedule']
            options = fixture_type_options(schedule)
            selected_type = choose_game_type(options, None if view_reason == 'scope' else game_type)
            included = _finished_rows(schedule, selected_type) if selected_type else []
            if view_reason not in ('chip', 'slice') or not had_bundle:
                box = []
                token = _cache_hits.set(box)
                try:
                    _ensure_pbp(
                        org_id, included,
                        allow_confirmed_summary=True, summary_kind='pbp',
                    )
                finally:
                    _cache_hits.reset(token)
                if any(not hit for hit in box):
                    bundle['stamp'] = taipei_now_label()
            else:
                missing = _pbp_missing(org_id, included, summary_kind='pbp')
                if missing:
                    run_wave([lambda row=row: _download_pbp(org_id, row) for row in missing])
            pbp_by_fixture = _pbp_map(org_id, included)
            totals_by_key = bundle.get('totals_by_key')
            periods_by_key = bundle.get('periods_by_key')
            entities_by_fixture = bundle.get('entities_by_fixture')
        built = build_team_cards(
            schedule,
            bundle['totals'],
            bundle['periods'],
            pbp_by_fixture,
            bundle['id_table'],
            minutes,
            selected_type,
            'all' if view_reason in ('scope', 'type') else period,
            opponent=opponent,
            stadium=stadium,
            site=site,
            team=team,
            org_id=org_id,
            totals_by_key=totals_by_key,
            periods_by_key=periods_by_key,
            entities_by_fixture=entities_by_fixture,
        )
    except SynergyAuthError:
        log_auth.exception('team stats load auth failed %s %s', key, selected_season)
        return _error_payload(key, selected_season, seasons)
    except Exception:
        log_unexpected.exception('team stats load failed %s %s', key, selected_season)
        return _error_payload(key, selected_season, seasons)
    payload = {
        'ok': True,
        'message': EMPTY_TEAM_STATS if built['empty'] else '',
        'next_step': EMPTY_TEAM_STATS_NEXT if built['empty'] else '',
        'stamp': bundle['stamp'],
        'data_version': data_version,
        'sync_warning': sync_warning,
        'league': key,
        'season_id': selected_season,
        'seasons': seasons,
        'game_type': built['game_type'],
        'game_types': built['game_types'],
        'game_type_visible': built['game_type_visible'],
        'period': built['period'],
        'period_chips': built['period_chips'],
        'period_visible': built['period_visible'],
        'team': built['team'],
        'team_options': built['team_options'],
        'team_visible': built['team_visible'],
        'show_opp_locked': built['show_opp_locked'],
        'opponent': built['opponent'],
        'opponent_options': built['opponent_options'],
        'opponent_width_labels': built['opponent_width_labels'],
        'opponent_visible': built['opponent_visible'],
        'stadium': built['stadium'],
        'stadium_options': built['stadium_options'],
        'stadium_visible': built['stadium_visible'],
        'site': built['site'],
        'empty': built['empty'],
        'pbp_coverage': built.get('pbp_coverage') or {'matched': 0, 'ok': 0, 'missing': 0},
        'cards': built['cards'],
        'card_order': ['pace', 'advanced', 'key', 'team'],
    }
    if view_reason not in ('chip', 'slice') and not latest:
        from synergy_inbounder.publisher import note_prefetch_season
        note_prefetch_season(org_id, selected_season, league=key, game_type=built['game_type'], defer_seconds=2.0)
    return payload


def team_game_logs_payload(
    league, season_id=None, game_type=None, period='all',
    opponent=OPPONENT_ALL, stadium=STADIUM_ALL, site=SITE_ALL, team=TEAM_ALL,
):
    """Single-game team log cards for one club, reusing the warm season bundle."""
    key = str(league or '').strip().upper()
    org_id = organization_for_league(key)
    minutes = regulation_minutes(season_id) if season_id else None
    if org_id is None or minutes is None or not season_id:
        return {'ok': False, 'message': ERROR_GAME, 'select_team': False, 'empty': False, 'cards': None}
    if not team or team == TEAM_ALL:
        return {'ok': True, 'select_team': True, 'empty': False, 'cards': None}
    latest = is_latest_season(org_id, season_id)
    try:
        if latest:
            snap = ensure_latest_season_synced(org_id, season_id)
            bundle = snap.bundle
            data_version = int(snap.data_version)
            sync_warning = str(snap.sync_warning or '')
            totals_by_key = snap.totals_by_key
            periods_by_key = snap.periods_by_key
            entities_by_fixture = snap.entities_by_fixture
        else:
            bundle = _load_bundle(org_id, season_id, 'slice')
            data_version = int(bundle.get('data_version') or 0)
            sync_warning = ''
            totals_by_key = bundle.get('totals_by_key')
            periods_by_key = bundle.get('periods_by_key')
            entities_by_fixture = bundle.get('entities_by_fixture')
        schedule = bundle.get('schedule') or []
        selected_type = choose_game_type(fixture_type_options(schedule), game_type)
        included = _finished_rows(schedule, selected_type) if selected_type else []
        menus = menus_from_schedule(
            schedule, bundle.get('id_table') or {}, selected_type,
            team, opponent, stadium, site,
        )
        chosen_team = menus['team']
        if not chosen_team or chosen_team == TEAM_ALL:
            return {'ok': True, 'select_team': True, 'empty': False, 'cards': None}
        chosen_opponent = menus['opponent']
        chosen_stadium = menus['stadium']
        chosen_site = menus['site']
        rows = [
            record for record in included
            if chosen_team in _sides(record)
            and _game_passes(record, chosen_team, chosen_opponent, chosen_stadium, chosen_site)
        ]
        if latest:
            pbp_by_fixture = {}
        else:
            _ensure_pbp(org_id, rows, allow_confirmed_summary=True, summary_kind='pbp')
            pbp_by_fixture = _pbp_map(org_id, rows)
        built = build_team_game_logs(
            schedule,
            bundle['totals'],
            bundle['periods'],
            pbp_by_fixture,
            bundle.get('id_table') or {},
            minutes,
            selected_type,
            period or 'all',
            opponent=chosen_opponent,
            stadium=chosen_stadium,
            site=chosen_site,
            team=chosen_team,
            league=key,
            org_id=org_id,
            totals_by_key=totals_by_key,
            periods_by_key=periods_by_key,
            entities_by_fixture=entities_by_fixture,
        )
    except SynergyAuthError:
        log_auth.exception('team game logs auth failed %s %s', key, season_id)
        return {'ok': False, 'message': ERROR_GAME, 'select_team': False, 'empty': False, 'cards': None}
    except Exception:
        log_unexpected.exception('team game logs load failed %s %s', key, season_id)
        return {'ok': False, 'message': ERROR_GAME, 'select_team': False, 'empty': False, 'cards': None}
    if built.get('select_team'):
        return {'ok': True, 'select_team': True, 'empty': False, 'cards': None}
    return {
        'ok': True,
        'select_team': False,
        'empty': built['empty'],
        'data_version': data_version,
        'sync_warning': sync_warning,
        'pbp_coverage': built.get('pbp_coverage') or {'matched': 0, 'ok': 0, 'missing': 0},
        'message': EMPTY_TEAM_STATS if built['empty'] else '',
        'next_step': EMPTY_TEAM_STATS_NEXT if built['empty'] else '',
        'cards': built['cards'],
    }


def _warm_chunk_summaries(org_id, chunk_rows, summary_kind):
    """Build rotation/lineup summaries for a chunk before the next chunk evicts raw PBP."""
    need = []
    for record in chunk_rows:
        if normalize_status(record.get('status')) != 'CONFIRMED':
            continue
        fid = str(record.get('fixtureId') or '').strip()
        if not fid or _has_confirmed_summary(org_id, fid, summary_kind):
            continue
        frame = frame_store.peek(org_id, fid)
        if frame is None or frame.pbp_failed or frame.playbyplay_df is None:
            continue
        need.append({
            'fixture_id': fid,
            'status': record.get('status'),
            'home': _entity_text(record.get('teamIdHome')),
            'away': _entity_text(record.get('teamIdAway')),
            'pbp': frame.playbyplay_df,
        })
    if not need:
        return
    from synergy_reporter.team_lineups import summary_for as lineup_summary_for
    from synergy_reporter.team_rotation import _ensure_summary as ensure_rotation_summary, load_fixture_facts

    load_fixture_facts({'org_id': org_id, 'games': need}, allow_confirmed_summary=True)
    for game in need:
        home = game.get('home')
        away = game.get('away')
        if summary_kind == 'rotation':
            if home:
                ensure_rotation_summary(org_id, game, home)
            elif away:
                ensure_rotation_summary(org_id, game, away)
        elif summary_kind == 'lineup':
            lineup_summary_for(org_id, game)


def rotation_games(
    league, season_id, game_type, opponent, stadium, site, team,
    allow_confirmed_summary=False, summary_kind='lineup',
):
    """Finished games for one team after the shared filters.

    Reads the season schedule without fetching unused totals or periods.
    Calls ``pin_season`` only when raw play-by-play frames are downloaded.
    """
    key = str(league or '').strip().upper()
    org_id = organization_for_league(key)
    minutes = regulation_minutes(season_id) if season_id else None
    empty = {
        'ok': True,
        'select_team': True,
        'empty': False,
        'games': [],
        'minutes': minutes,
        'id_table': {},
        'org_id': org_id,
        'team': TEAM_ALL,
        'opponent': OPPONENT_ALL,
        'cache_hits': 0,
        'pbp_ms': 0.0,
    }
    if org_id is None or minutes is None or not season_id:
        empty['ok'] = False
        return empty
    if not team or team == TEAM_ALL:
        return empty
    latest = is_latest_season(org_id, season_id)
    try:
        if latest:
            snap = ensure_latest_season_synced(org_id, season_id)
            bundle = snap.bundle
            data_version = int(snap.data_version)
            sync_warning = str(snap.sync_warning or '')
        else:
            bundle = _load_schedule(org_id, season_id, reuse=True, pin=False)
            data_version = int(bundle.get('data_version') or 0)
            sync_warning = ''
        schedule = bundle.get('schedule') or []
        selected_type = choose_game_type(fixture_type_options(schedule), game_type)
        included = _finished_rows(schedule, selected_type) if selected_type else []
        menu, visible = opponent_menu(
            _rows_of_type(schedule, selected_type), bundle.get('id_table'),
        )
        chosen_opponent = _coerce_menu(opponent, menu, visible)
        if str(chosen_opponent) == str(team):
            chosen_opponent = OPPONENT_ALL
        chosen_stadium = _entity_text(stadium) or STADIUM_ALL
        chosen_site = _coerce_site(site)
        rows = []
        for record in included:
            if str(team) not in _sides(record):
                continue
            if not _game_passes(record, team, chosen_opponent, chosen_stadium, chosen_site):
                continue
            rows.append(record)
        pbp_start = time.monotonic()
        if latest:
            downloaded = 0
            pbp = {}
        else:
            if allow_confirmed_summary:
                downloaded = _ensure_pbp(
                    org_id, rows,
                    allow_confirmed_summary=True,
                    summary_kind=summary_kind,
                )
            else:
                downloaded = _ensure_pbp(org_id, rows)
            if downloaded:
                _pin_schedule(org_id, season_id, schedule)
            pbp = _pbp_map(org_id, rows)
        pbp_ms = round((time.monotonic() - pbp_start) * 1000.0, 1)
        games = []
        for record in rows:
            fixture_id = str(record.get('fixtureId'))
            pbp_df = pbp.get(fixture_id)
            confirmed = normalize_status(record.get('status')) == 'CONFIRMED'
            shot_summary = frame_store.get_shot_summary(
                org_id, fixture_id,
                id(pbp_df) if pbp_df is not None else None,
                allow_confirmed=confirmed,
            )
            games.append({
                'fixture_id': fixture_id,
                'status': record.get('status'),
                'home': _entity_text(record.get('teamIdHome')),
                'away': _entity_text(record.get('teamIdAway')),
                'pbp': pbp_df,
                'shot_summary': shot_summary,
            })
    except SynergyAuthError:
        log_auth.exception('team rotation load auth failed %s %s', key, season_id)
        empty['ok'] = False
        return empty
    except Exception:
        log_unexpected.exception('team rotation load failed %s %s', key, season_id)
        empty['ok'] = False
        return empty
    return {
        'ok': True,
        'select_team': False,
        'empty': not games,
        'games': games,
        'minutes': minutes,
        'id_table': bundle.get('id_table') or {},
        'org_id': org_id,
        'team': str(team),
        'opponent': chosen_opponent,
        'stamp': bundle.get('stamp'),
        'data_version': data_version,
        'sync_warning': sync_warning,
        'cache_hits': max(0, len(rows) - int(downloaded or 0)),
        'pbp_ms': pbp_ms,
    }


def watched_fixture_batch(schedule, cursor, batch=4):
    """All not-yet-confirmed finished games, then ``batch`` confirmed games.

    The confirmed cursor walks the confirmed list and wraps. Fewer than
    ``batch`` confirmed games are all included once.
    """
    finished = []
    confirmed = []
    for row in schedule or []:
        if not isinstance(row, dict):
            continue
        fixture_id = str(row.get('fixtureId') or '').strip()
        if not fixture_id:
            continue
        status = normalize_status(row.get('status'))
        if status == 'FINISHED':
            finished.append(row)
        elif status == 'CONFIRMED':
            confirmed.append(row)
    chosen = []
    new_cursor = int(cursor or 0)
    if confirmed:
        count = min(int(batch), len(confirmed))
        start = new_cursor % len(confirmed)
        for offset in range(count):
            chosen.append(confirmed[(start + offset) % len(confirmed)])
        new_cursor = (start + count) % len(confirmed)
    return finished + chosen, new_cursor


def _df_signature(frame):
    import hashlib
    if frame is None:
        return 'none'
    try:
        hashed = pd.util.hash_pandas_object(frame, index=False)
        return hashlib.sha256(hashed.values.tobytes()).hexdigest()
    except Exception:
        return 'shape:{0}'.format(getattr(frame, 'shape', None))


def season_content_fingerprint(org_id, bundle):
    """Hash schedule status plus the frames a watched cycle can change."""
    import hashlib
    bundle = bundle or {}
    rows = []
    for record in bundle.get('schedule') or []:
        if not isinstance(record, dict):
            continue
        fixture_id = str(record.get('fixtureId') or '').strip()
        if fixture_id:
            rows.append((fixture_id, normalize_status(record.get('status'))))
    rows.sort()
    parts = [repr(rows), _df_signature(bundle.get('totals')), _df_signature(bundle.get('periods'))]
    for fixture_id, status in rows:
        if status not in ('FINISHED', 'CONFIRMED'):
            continue
        frame = frame_store.peek(org_id, fixture_id)
        pbp = None if frame is None else frame.playbyplay_df
        if pbp is not None:
            parts.append(fixture_id + ':' + _df_signature(pbp))
        elif status == 'CONFIRMED':
            summary = frame_store.get_pbp_summary(org_id, fixture_id, allow_confirmed=True)
            parts.append(fixture_id + ':summary:' + repr(summary))
        else:
            parts.append(fixture_id + ':none')
    return hashlib.sha256('\n'.join(parts).encode('utf-8')).hexdigest()


def refresh_watched_pbp(org_id, row):
    """Refetch one official play-by-play while preserving valid frames on error.

    Unconfirmed ``FINISHED`` fixtures bypass the HTTP cache via
    ``force_body_refresh`` so watched cycles pick up ``FINISHED -> CONFIRMED``
    corrections every ~2 minutes. Settled ``CONFIRMED`` fixtures honor their
    existing 2-hour HTTP TTL (``LONG_CACHE_SECONDS``) instead of burning
    origin quota on every watched cycle.
    """
    fixture_id = str((row or {}).get('fixtureId') or '').strip()
    if not fixture_id:
        return
    if normalize_status((row or {}).get('status')) == 'CONFIRMED':
        _download_pbp(org_id, row, preserve_existing=True)
        return
    from synergy_inbounder.communicator import force_body_refresh
    from synergy_inbounder.live_budget import SHORT_CACHE_SECONDS
    with force_body_refresh(SHORT_CACHE_SECONDS):
        _download_pbp(org_id, row, preserve_existing=True)


def _watched_payload(view, season_id):
    view = view or {}
    return team_stats_payload(
        view.get('league'),
        season_id,
        view.get('game_type'),
        view.get('period') or 'all',
        'chip',
        view.get('opponent') or OPPONENT_ALL,
        view.get('stadium') or STADIUM_ALL,
        view.get('site') or SITE_ALL,
        view.get('team') or TEAM_ALL,
    )


def _finish_watched_season(org_id, season_id, view, state, now):
    from synergy_inbounder.publisher import OFFICIAL_REFRESH_SECONDS
    with _bundle_lock:
        bundle = _bundles.get((org_id, season_id))
    fingerprint = season_content_fingerprint(org_id, bundle)
    painted = state.get('painted')
    payload = None
    if fingerprint != painted:
        try:
            payload = _watched_payload(view, season_id)
            painted = fingerprint
        except Exception:
            log_unexpected.exception(
                'watched season payload failed org=%s season=%s', org_id, season_id,
            )
    started = state.get('started') or now
    return {
        'phase': 'idle',
        'cursor': state.get('cursor') or 0,
        'painted': painted,
        'next_due': max(started + OFFICIAL_REFRESH_SECONDS, now),
        'rows': [],
        'index': 0,
    }, payload


def advance_watched_season(org_id, season_id, view, state, now):
    """One Q6 C step: season head, then one game, then the chip payload."""
    state = dict(state or {})
    if state.get('phase') != 'games':
        bundle = _load_bundle(org_id, season_id, 'scope', force=True)
        rows, cursor = watched_fixture_batch(
            bundle.get('schedule') or [],
            state.get('cursor') or 0,
        )
        started = {
            'phase': 'games',
            'rows': rows,
            'index': 0,
            'cursor': cursor,
            'started': now,
            'painted': state.get('painted'),
            'next_due': state.get('next_due'),
        }
        if not rows:
            return _finish_watched_season(org_id, season_id, view, started, now)
        return started, None
    rows = state.get('rows') or []
    index = int(state.get('index') or 0)
    if index < len(rows):
        refresh_watched_pbp(org_id, rows[index])
        state['index'] = index + 1
        if state['index'] < len(rows):
            return state, None
    return _finish_watched_season(org_id, season_id, view, state, now)


def _ordered_finished_for_prefetch(schedule, preferred_type=None):
    """Finished rows for P3 warmup: preferred_type first (latest start first), then other types."""
    from domain.clocks import parse_timestamp as _parse_start_time
    options = fixture_type_options(schedule)
    chosen = choose_game_type(options, preferred_type)
    primary = []
    secondary = []
    for pos, row in enumerate(schedule or []):
        if not isinstance(row, dict) or not is_finished_status(row.get('status')):
            continue
        fid = str(row.get('fixtureId') or '').strip()
        if not fid:
            continue
        ftype = plain_fixture_type(row.get('fixtureType'))
        if not ftype:
            continue
        start = _parse_start_time(row.get('startTimeLocal'))
        key = (start is not None, start if start is not None else 0, pos)
        if ftype == chosen:
            primary.append((key, row))
        else:
            secondary.append((key, row))
    primary.sort(key=lambda item: item[0], reverse=True)
    secondary.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in primary] + [item[1] for item in secondary]


def advance_prefetch_season(org_id, season_id, state):
    """One P3 incremental step: bundle -> pbp (batch 4) -> facts & rotation/lineup summaries (batch 4)."""
    from synergy_inbounder.publisher import PREFETCH_FACTS_BATCH, PREFETCH_PBP_BATCH
    from synergy_reporter.team_lineups import summary_for as lineup_summary_for
    from synergy_reporter.team_rotation import _ensure_summary as ensure_rotation_summary, load_fixture_facts

    state = dict(state or {})
    phase = state.get('phase') or 'bundle'
    with _bundle_lock:
        bundle = _bundles.get((org_id, season_id))
    if phase == 'bundle' or not _bundle_complete(bundle):
        bundle = _load_bundle(org_id, season_id, 'type', force=False)
        state['phase'] = 'pbp'
        return state
    schedule = bundle.get('schedule') or []
    ordered = _ordered_finished_for_prefetch(schedule, state.get('game_type'))
    if phase == 'pbp':
        pending_pbp = _pbp_pending(
            org_id, ordered, allow_confirmed_summary=True, summary_kind='pbp',
        )
        if pending_pbp:
            batch = pending_pbp[:PREFETCH_PBP_BATCH]
            run_wave([lambda row=row: _download_pbp(org_id, row) for row in batch])
            if len(pending_pbp) > len(batch):
                state['phase'] = 'pbp'
            else:
                state['phase'] = 'facts'
            return state
        state['phase'] = 'facts'
    pending_facts = []
    for row in ordered:
        fid = str(row.get('fixtureId') or '').strip()
        frame = frame_store.peek(org_id, fid)
        confirmed = normalize_status(row.get('status')) == 'CONFIRMED'
        pbp = None if frame is None or frame.pbp_failed else frame.playbyplay_df
        pbp_id = id(pbp) if pbp is not None else None
        pbp_ready = frame_store.get_pbp_summary(
            org_id, fid, pbp_id, allow_confirmed=confirmed,
        ) is not None
        if pbp is None and not pbp_ready:
            continue
        home = _entity_text(row.get('teamIdHome'))
        away = _entity_text(row.get('teamIdAway'))
        fact_ready = frame_store.is_fact_attempted(org_id, fid)
        rot_ready = frame_store.get_rotation_summary(
            org_id, fid, pbp_id, allow_confirmed=confirmed,
        ) is not None
        lin_ready = frame_store.get_lineup_summary(
            org_id, fid, pbp_id, allow_confirmed=confirmed,
        ) is not None
        if not (fact_ready and rot_ready and lin_ready and pbp_ready):
            pending_facts.append({
                'fixture_id': fid,
                'status': row.get('status'),
                'home': home,
                'away': away,
                'pbp': pbp,
            })
    if not pending_facts:
        state['phase'] = 'done'
        return state
    batch_games = pending_facts[:PREFETCH_FACTS_BATCH]
    load_fixture_facts({'org_id': org_id, 'games': batch_games})
    for game in batch_games:
        _pbp_slice_stats(org_id, game.get('fixture_id'), game.get('pbp'), None)
        home = game.get('home')
        away = game.get('away')
        if home:
            ensure_rotation_summary(org_id, game, home)
        elif away:
            ensure_rotation_summary(org_id, game, away)
        lineup_summary_for(org_id, game)
    state['phase'] = 'facts' if len(pending_facts) > len(batch_games) else 'done'
    return state


def _register_watched_season():
    from synergy_inbounder.publisher import (
        register_prefetch_season_step,
        register_season_step,
    )
    register_season_step(advance_watched_season)
    register_prefetch_season_step(advance_prefetch_season)


_register_watched_season()
