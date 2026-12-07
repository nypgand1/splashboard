# -*- coding: utf-8 -*-
"""Season rotation: per-minute on-court rate and mean score margin."""
import pandas as pd

from domain.ids import (
    shirt_label as _shirt_label,
    shirt_sort_key as _shirt_sort_key,
)
from domain.periods import period_label
from inbound.cache.frame_store import (
    _FACTS,
    _FACT_ATTEMPTS,
    _SHIRTS,
    _SHIRT_SOURCE,
    _STARTERS,
    _SUMMARIES,
    absorb_fixture_facts,
    clear_rotation_cache,
    get_fixture_facts,
    get_fixture_starters,
    get_rotation_summary,
    get_team_shirts,
    is_fact_attempted,
    remember_team_shirts,
    set_fixture_starters,
    set_rotation_summary,
    snapshot_all_shirts,
    store_shirt as _store_shirt,
)
from inbound.repository import (
    fetch_fixture_player_rows as default_fetch_player_rows,
    fetch_fixture_roster as default_fetch_roster,
    fetch_fixture_starters as default_fetch_starters,
)
from synergy_inbounder.http_wave import run_wave
from synergy_inbounder.names import person_name
from synergy_inbounder.parser import Parser
from synergy_reporter.rotation import (
    build_rotation_payload,
    margin_tick_span,
    team_on_court_seconds,
    walk_lineup,
)
from synergy_reporter.team_season import OPPONENT_ALL
from ui.charts.rotation_fig import (
    BAND_MAX,
    BAND_MIN,
    FIGURE_CHROME,
    FIGURE_MARGIN,
    LABEL_COLOR,
    MARGIN_BUDGET,
    MARGIN_MIN,
    MIN_FIGURE_HEIGHT,
    OPPONENT_COLOR,
    OPPONENT_FILL,
    PERIOD_RULE,
    ROW_PX,
    SEAM,
    SELECTED_COLOR,
    SELECTED_FILL,
    TITLE_COLOR,
    ZERO_LINE,
    _band_layout,
    _name_axis,
    _period_axis,
    _segments,
    _step_runs,
    build_team_rotation_figure,
)

ROTATION_EMPTY = 'No rotation chart for this view.'
ROTATION_SELECT = 'Select a team.'
ROTATION_SELECT_NEXT = 'Choose one team.'


def infer_opening_five(frame, team_id):
    """Players who are on the floor before their first substitution in.

    Returns five person ids, or None when the opening group is not five.
    """
    if frame is None or getattr(frame, 'empty', True):
        return None
    team = str(team_id)
    opened = []
    seen = set()
    came_in = set()
    for row in frame.itertuples(index=False):
        entity = getattr(row, 'entityId', None)
        if entity is None or str(entity) != team:
            continue
        person = getattr(row, 'personId', None)
        if person is None or (isinstance(person, float) and pd.isna(person)):
            continue
        key = str(person)
        event = str(getattr(row, 'eventType', '') or '')
        subtype = str(getattr(row, 'subType', '') or '')
        if event == 'substitution' and subtype == 'in':
            came_in.add(key)
            continue
        if key in came_in or key in seen:
            continue
        seen.add(key)
        opened.append(person)
        if len(opened) > 5:
            return None
    if len(opened) == 5:
        return opened
    return None


def _starters_from_player_stats(payload):
    return Parser.starter_dict_from_rows((payload or {}).get('data'))


def _on_court(frame, starters, home, away, selected):
    walked = walk_lineup(frame, starters)
    payload = build_rotation_payload(
        walked, starters or {}, {}, home, away, marks=False,
    )
    return walked, team_on_court_seconds(payload, selected)


def _remember_shirts(team_id, roster):
    remember_team_shirts(team_id, roster)


def prepare_game(org_id, game, fetch_starters=None, fetch_roster=None, selected_id=None):
    """Lineup columns for one game."""
    source = game.get('pbp')
    home = game.get('home')
    away = game.get('away')
    if source is None or getattr(source, 'empty', True) or not home or not away:
        return None
    selected = selected_id or home
    fixture_id = str(game.get('fixture_id'))
    cached = get_fixture_starters(org_id, fixture_id)
    starters = None
    frame = None
    if cached:
        frame, seconds = _on_court(source, cached, home, away, selected)
        if seconds > 0:
            starters = cached
    if starters is None:
        seeded = {}
        for team in (home, away):
            opening = infer_opening_five(source, team)
            if opening:
                seeded[team] = opening
        frame, seconds = _on_court(source, seeded, home, away, selected)
        if seconds > 0:
            starters = seeded
        else:
            if fetch_starters is None:
                return None
            try:
                official = fetch_starters(org_id, fixture_id, game.get('status')) or {}
            except Exception:
                return None
            frame, seconds = _on_court(source, official, home, away, selected)
            if seconds <= 0:
                return None
            starters = official
        set_fixture_starters(org_id, fixture_id, starters)
    if fetch_roster is not None:
        for team in (home, away):
            if get_team_shirts(team):
                continue
            try:
                roster = fetch_roster(org_id, fixture_id, game.get('status'))
            except Exception:
                continue
            _remember_shirts(team, roster or [])
    return {
        'home': home,
        'away': away,
        'frame': frame,
        'starters': starters,
    }


def _period_id(period):
    try:
        return int(period.get('id'))
    except (TypeError, ValueError):
        return period.get('id')


def _columns(minutes, ot_lengths):
    quarter = max(1, int(minutes) // 4)
    columns = []
    for period_id in (1, 2, 3, 4):
        for minute in range(quarter):
            columns.append({'period': period_id, 'minute': minute})
    for period_id, length in ot_lengths:
        for minute in range(length):
            columns.append({'period': period_id, 'minute': minute})
    return columns


def _clock_label(period_id, minute, lengths):
    length = (lengths or {}).get(period_id) or 1
    start = length - minute
    end = start - 1
    return '{0} {1:02d}:00–{2:02d}:00'.format(period_label(period_id), start, end)


def _overlap(start, end, left, right):
    return max(0.0, min(end, right) - max(start, left))


def _margin_at(points, moment):
    value = 0.0
    for point in points:
        if point['t'] <= moment + 1e-6:
            value = point['margin']
        else:
            break
    return value


def _roster_rows(starters, shirts):
    rows = []
    for team_id, people in (starters or {}).items():
        for person_id in people or []:
            rows.append({
                'personId': person_id,
                'entityId': team_id,
                'starter': True,
                'shirtNumber': (shirts or {}).get(str(team_id), {}).get(str(person_id)),
            })
    for team_id, people in (shirts or {}).items():
        known = {str(row['personId']) for row in rows if str(row['entityId']) == str(team_id)}
        for person_id, shirt in people.items():
            if str(person_id) in known:
                continue
            rows.append({
                'personId': person_id,
                'entityId': team_id,
                'starter': False,
                'shirtNumber': shirt,
            })
    return rows


def _player_sort_key(row):
    """Higher on-court rate in an earlier minute ranks above."""
    rates = tuple(
        -(0.0 if rate is None else float(rate)) for rate in (row.get('rates') or [])
    )
    return (rates, _shirt_sort_key(row.get('shirt')), row.get('label') or '')


def aggregate_games(games, selected_id, opponent_id, minutes, id_table, shirts=None):
    """Per-minute rates. ``games`` are prepared frames with lineup columns."""
    selected = str(selected_id)
    opponent = None if not opponent_id or opponent_id == OPPONENT_ALL else str(opponent_id)
    payloads = []
    ot_lengths = {}
    for game in games or []:
        home = game.get('home')
        away = game.get('away')
        if not home or not away:
            continue
        if selected not in (str(home), str(away)):
            continue
        summary = game.get('summary') or {}
        if summary.get('payload'):
            payload = _labeled(summary['payload'], id_table, shirts)
        elif game.get('frame') is not None:
            payload = build_rotation_payload(
                game.get('frame'), game.get('starters') or {}, id_table, home, away,
                _roster_rows(game.get('starters'), shirts),
            )
        else:
            continue
        if not payload.get('periods'):
            continue
        if team_on_court_seconds(payload, selected) <= 0:
            continue
        payloads.append((game, payload))
        for period in payload['periods']:
            period_id = _period_id(period)
            if period_id in (1, 2, 3, 4) or not isinstance(period_id, int):
                continue
            ot_lengths[period_id] = max(
                ot_lengths.get(period_id, 0), max(1, int(period['seconds']) // 60),
            )
    columns = _columns(minutes, sorted(ot_lengths.items()))
    quarter = max(1, int(minutes) // 4)
    lengths = {period_id: quarter for period_id in (1, 2, 3, 4)}
    lengths.update(ot_lengths)
    index = {(column['period'], column['minute']): pos for pos, column in enumerate(columns)}
    counts = [0 for _ in columns]
    margin_sum = [0.0 for _ in columns]
    margin_start = [0.0 for _ in columns]
    seconds = {}

    def _bucket(team_id):
        return seconds.setdefault(str(team_id), {})

    for game, payload in payloads:
        home = str(game['home'])
        sign = 1.0 if selected == home else -1.0
        windows = {}
        present = set()
        for period in payload['periods']:
            period_id = _period_id(period)
            if (period_id, 0) not in index and period_id not in (1, 2, 3, 4):
                continue
            length = quarter if period_id in (1, 2, 3, 4) else ot_lengths.get(period_id, 0)
            present.add(period_id)
            for minute in range(length):
                pos = index.get((period_id, minute))
                if pos is None:
                    continue
                windows[pos] = (
                    period['start'] + minute * 60.0,
                    period['start'] + (minute + 1) * 60.0,
                )
                counts[pos] += 1
                margin_start[pos] += sign * _margin_at(payload.get('margin') or [], period['start'])
                margin_sum[pos] += sign * _margin_at(
                    payload.get('margin') or [], windows[pos][1],
                )
        for side in payload.get('teams') or []:
            team_id = str(side.get('team_id'))
            if team_id != selected and team_id != opponent:
                continue
            bucket = _bucket(team_id)
            for player in side.get('players') or []:
                if player.get('dnp'):
                    continue
                person = str(player.get('person_id'))
                shirt = player.get('shirt_number')
                cells = bucket.setdefault(person, {
                    'label': player.get('label') or person_name(id_table, person),
                    'shirt': shirt,
                    'seconds': [0.0 for _ in columns],
                })
                if shirt not in (None, '') and cells.get('shirt') in (None, ''):
                    cells['shirt'] = shirt
                    cells['label'] = player.get('label') or cells['label']
                for stint in player.get('stints') or []:
                    for pos, window in windows.items():
                        cells['seconds'][pos] += _overlap(
                            stint['start'], stint['end'], window[0], window[1],
                        )

    def _players(team_id):
        rows = []
        for person, info in _bucket(team_id).items():
            total = sum(info['seconds'])
            if total <= 0:
                continue
            rates = []
            for pos, amount in enumerate(info['seconds']):
                sample = counts[pos]
                rates.append(None if not sample else amount / 60.0 / sample)
            rows.append({
                'person_id': person,
                'label': info['label'],
                'shirt': info.get('shirt'),
                'seconds': total,
                'rates': rates,
            })
        rows.sort(key=_player_sort_key)
        return rows

    regulation_n = 0
    if columns:
        regulation_n = counts[0]
    opponent_rows = _players(opponent) if opponent else []
    margin = []
    for pos, column in enumerate(columns):
        sample = counts[pos]
        margin.append({
            'n': sample,
            'y': None if not sample else margin_sum[pos] / sample,
            'start': None if not sample else margin_start[pos] / sample,
            'period': column['period'],
            'minute': column['minute'],
        })
    return {
        'columns': columns,
        'counts': counts,
        'quarter': quarter,
        'lengths': lengths,
        'n': regulation_n,
        'clock': _clock_label,
        'players': _players(selected),
        'opponent_players': opponent_rows,
        'margin': margin,
        'opponent': opponent if opponent_rows else None,
    }


def _labeled(payload, id_table, shirts):
    teams = []
    for side in payload.get('teams') or []:
        team_id = str(side.get('team_id'))
        known = (shirts or {}).get(team_id) or {}
        roster_by_id = {
            person_id: {'shirtNumber': number}
            for person_id, number in known.items()
        }
        players = []
        for player in side.get('players') or []:
            person = player.get('person_id')
            copied = dict(player)
            copied['shirt_number'] = known.get(str(person))
            copied['label'] = _shirt_label(person, id_table, roster_by_id)
            players.append(copied)
        copied_side = dict(side)
        copied_side['players'] = players
        teams.append(copied_side)
    copied_payload = dict(payload)
    copied_payload['teams'] = teams
    return copied_payload


def _walk_payload(pbp, starters, home, away):
    walked = walk_lineup(pbp, starters)
    return build_rotation_payload(
        walked, starters or {}, {}, home, away, marks=False,
    )


def _fact_key(org_id, fixture_id):
    return (str(org_id), str(fixture_id))


def _absorb_facts(org_id, fixture_id, roster_payload, stats_rows):
    if isinstance(roster_payload, list):
        roster_rows = roster_payload
    else:
        roster_rows = Parser._roster_from_fixture_json(roster_payload or {})
    if isinstance(stats_rows, dict):
        stats_rows = Parser._roster_from_json(stats_rows)
    roster_rows = list(roster_rows or [])
    stats_rows = list(stats_rows or [])
    merged = Parser._merge_roster(roster_rows, stats_rows)
    absorb_fixture_facts(org_id, fixture_id, roster_rows, stats_rows, merged)


def _ensure_summary(org_id, game, selected):
    from synergy_inbounder.game_status import normalize_status

    pbp = game.get('pbp')
    home = game.get('home')
    away = game.get('away')
    fixture_id = game.get('fixture_id')
    confirmed = normalize_status(game.get('status')) == 'CONFIRMED'
    pbp_id = id(pbp) if pbp is not None else None
    current = get_rotation_summary(
        org_id, fixture_id, pbp_id, allow_confirmed=confirmed,
    )
    selected = str(selected)

    def usable(payload):
        return team_on_court_seconds(payload, selected) > 0

    if current and usable(current.get('payload')):
        return current
    if current and current.get('official_tried'):
        return None
    if pbp is None or getattr(pbp, 'empty', True) or not home or not away:
        return None
    facts = get_fixture_facts(org_id, fixture_id) or []
    if current is None:
        seeded = {}
        for team in (home, away):
            opening = infer_opening_five(pbp, team)
            if opening:
                seeded[team] = opening
        payload = _walk_payload(pbp, seeded, home, away)
        if usable(payload):
            saved = {
                'payload': payload,
                'starters': seeded,
                'official_tried': False,
            }
            set_rotation_summary(org_id, fixture_id, pbp_id, saved, confirmed=confirmed)
            set_fixture_starters(org_id, fixture_id, seeded)
            return saved
        current = {'payload': payload, 'starters': seeded, 'official_tried': False}
    official = Parser.starter_dict_from_rows(facts) if facts else {}
    if not official:
        current['official_tried'] = True
        set_rotation_summary(org_id, fixture_id, pbp_id, current, confirmed=confirmed)
        return None
    payload = _walk_payload(pbp, official, home, away)
    saved = {'payload': payload, 'starters': official, 'official_tried': True}
    set_rotation_summary(org_id, fixture_id, pbp_id, saved, confirmed=confirmed)
    if usable(payload):
        set_fixture_starters(org_id, fixture_id, official)
        return saved
    return None


def load_fixture_facts(
    source, fetch_roster=None, fetch_player_rows=None, allow_confirmed_summary=False,
):
    """Roster and player-stat bibs for games this process has not asked yet."""
    from inbound.cache.frame_store import get_lineup_summary
    from synergy_inbounder.communicator import SynergyAuthError
    from synergy_inbounder.game_status import normalize_status

    if fetch_roster is None:
        fetch_roster = default_fetch_roster
    if fetch_player_rows is None:
        fetch_player_rows = default_fetch_player_rows
    org_id = source.get('org_id')
    games = list(source.get('games') or [])

    def _skip_confirmed(game):
        if not allow_confirmed_summary:
            return False
        if normalize_status(game.get('status')) != 'CONFIRMED':
            return False
        return get_lineup_summary(
            org_id, game.get('fixture_id'), allow_confirmed=True,
        ) is not None

    def _has_source(game):
        pbp = game.get('pbp')
        if pbp is not None and not getattr(pbp, 'empty', True):
            return True
        if normalize_status(game.get('status')) != 'CONFIRMED':
            return False
        fid = game.get('fixture_id')
        return (
            get_rotation_summary(org_id, fid, allow_confirmed=True) is not None
            or get_lineup_summary(org_id, fid, allow_confirmed=True) is not None
        )

    pending = [
        game for game in games
        if _has_source(game)
        and not _skip_confirmed(game)
        and not is_fact_attempted(org_id, game.get('fixture_id'))
    ]

    def _one(game):
        fixture = str(game.get('fixture_id'))
        status = game.get('status')
        roster_payload = None
        stats_rows = None
        roster_error = False
        stats_error = False
        try:
            roster_payload = fetch_roster(org_id, fixture, status)
        except SynergyAuthError:
            raise
        except Exception:
            roster_error = True
        try:
            stats_rows = fetch_player_rows(org_id, fixture, status)
        except SynergyAuthError:
            raise
        except Exception:
            stats_error = True
        return fixture, roster_payload, stats_rows, roster_error and stats_error

    if not pending:
        return
    fetched = run_wave([lambda game=game: _one(game) for game in pending])
    for fixture, roster_payload, stats_rows, both_failed in fetched:
        if both_failed:
            continue
        _absorb_facts(org_id, fixture, roster_payload, stats_rows)


def season_aggregate(source, fetch_starters=None, fetch_roster=None, fetch_player_rows=None):
    """Walk each game once. Roster and player-stats bibs share one wave."""
    del fetch_starters
    load_fixture_facts(source, fetch_roster, fetch_player_rows)
    org_id = source.get('org_id')
    selected = source.get('team')
    games = list(source.get('games') or [])
    prepared = []
    for game in games:
        summary = _ensure_summary(org_id, game, selected)
        if summary is None:
            continue
        prepared.append({
            'home': game.get('home'),
            'away': game.get('away'),
            'summary': summary,
        })
    shirts = snapshot_all_shirts()
    result = aggregate_games(
        prepared,
        selected,
        source.get('opponent'),
        source.get('minutes') or 48,
        source.get('id_table') or {},
        shirts,
    )
    result['games_matched'] = len(games)
    result['games_walked_ok'] = len(prepared)
    return result
