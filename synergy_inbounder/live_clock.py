# -*- coding: utf-8 -*-
"""In-progress period clock for the schedule and the game banner."""
import json
import threading

import pandas as pd

from domain.clocks import clock_to_seconds
from domain.ids import same_id
from domain.periods import period_label
from inbound.cache.singleflight import SingleflightGroup
from inbound.cache.wall_clock import elapsed_since, wall_now
from synergy_reporter.rotation import _parse_scores

_LOCK = threading.Lock()
_CLOCKS = {}
_LAST_ATTEMPT = {}
_PREGAME_ATTEMPT = {}
_LAST_OK = {}
_FIRST_SEEN_LIVE = {}
_LAST_VISIBLE = {}
_SUMMARY_FLIGHT = SingleflightGroup()


def clear_live_clocks():
    with _LOCK:
        _CLOCKS.clear()
        _LAST_ATTEMPT.clear()
        _PREGAME_ATTEMPT.clear()
        _LAST_OK.clear()
        _FIRST_SEEN_LIVE.clear()
        _LAST_VISIBLE.clear()


def format_period_clock(period_id, clock):
    seconds = clock_to_seconds(clock)
    if seconds is None or seconds < 0:
        return None
    try:
        if pd.isna(period_id):
            return None
    except TypeError:
        pass
    try:
        period = int(period_id)
    except (TypeError, ValueError):
        return None
    total = int(seconds)
    minutes, secs = divmod(total, 60)
    return '{label} {minutes}:{secs:02d}'.format(
        label=period_label(period),
        minutes=minutes,
        secs=secs,
    )


def label_from_summary(payload):
    status, clock = _summary_clock(payload)
    if status is None or clock is None:
        return None
    if 'periodId' not in status or status.get('periodId') in (None, ''):
        return None
    main = clock.get('main')
    if main in (None, ''):
        return None
    return format_period_clock(status.get('periodId'), main)


def _score_text(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        if pd.isna(value):
            return None
    except TypeError:
        pass
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number.is_integer():
        return str(int(number))
    return str(number)


def clock_from_pbp_frame(frame):
    label, _home, _away = scoreboard_from_pbp_frame(frame, None, None)
    return label


def scoreboard_from_pbp_frame(frame, home_id, away_id):
    """Clock and the scoreboard at that event, from API ``data`` order."""
    if frame is None or getattr(frame, 'empty', True):
        return None, None, None
    if 'periodId' not in frame.columns or 'clock' not in frame.columns:
        return None, None, None
    records = frame.to_dict('records')
    clock_at = None
    label = None
    for index in range(len(records) - 1, -1, -1):
        row = records[index]
        text = format_period_clock(row.get('periodId'), row.get('clock'))
        if text:
            clock_at = index
            label = text
            break
    if clock_at is None:
        return None, None, None
    home_score = None
    away_score = None
    for index in range(clock_at, -1, -1):
        row = records[index]
        found_home = None
        found_away = None
        for key, value in _parse_scores(row.get('scores')).items():
            text = _score_text(value)
            if text is None:
                continue
            if same_id(key, home_id):
                found_home = text
            elif same_id(key, away_id):
                found_away = text
        if found_home is not None and found_away is not None:
            home_score = found_home
            away_score = found_away
            break
    return label, home_score, away_score


def clock_from_pbp_store(raw):
    if not raw:
        return None
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict) or parsed.get('_ui') == 'error':
        return None
    columns = parsed.get('columns')
    data = parsed.get('data')
    if not isinstance(columns, list) or not isinstance(data, list):
        return None
    try:
        frame = pd.DataFrame(data, columns=columns)
    except (TypeError, ValueError):
        return None
    return clock_from_pbp_frame(frame)


def recall(org_id, fixture_id):
    if not org_id or not fixture_id:
        return None
    with _LOCK:
        return _CLOCKS.get((str(org_id), str(fixture_id)))


def remember(org_id, fixture_id, label):
    if not org_id or not fixture_id or not label:
        return
    with _LOCK:
        _CLOCKS[(str(org_id), str(fixture_id))] = label


def forget_finished(org_id, records):
    """Drop clocks only for fixtures these records list with a non-live status.

    A fixture absent from ``records`` (another season, another filter) keeps its
    clock, so one viewer cannot wipe clocks another viewer still needs.
    """
    if not org_id:
        return
    ended = set()
    for row in records or []:
        fixture_id = row.get('fixtureId')
        if not fixture_id:
            continue
        if str(row.get('status') or '').strip() != 'IN_PROGRESS':
            ended.add(str(fixture_id))
    org = str(org_id)
    with _LOCK:
        for fixture_id in ended:
            _CLOCKS.pop((org, fixture_id), None)
            _LAST_ATTEMPT.pop((org, fixture_id), None)
            _LAST_OK.pop((org, fixture_id), None)
            _FIRST_SEEN_LIVE.pop((org, fixture_id), None)
            _LAST_VISIBLE.pop((org, fixture_id), None)


def _least_recent_first(org, candidates):
    with _LOCK:
        stamps = {
            index: _LAST_ATTEMPT.get((org, str(row.get('fixtureId') or '')), -1.0)
            for index, row in enumerate(candidates)
        }
    order = sorted(range(len(candidates)), key=lambda index: (stamps[index], index))
    return [candidates[index] for index in order]


def refresh_summaries(org_id, candidates, budget_seconds=15.0):
    from synergy_inbounder.communicator import (
        Communicator,
        SynergyApiError,
        SynergyAuthError,
    )

    if not org_id:
        return
    org = str(org_id)
    ordered = _least_recent_first(org, list(candidates or []))
    started = wall_now()
    with _LOCK:
        for row in ordered:
            fid = str(row.get('fixtureId') or '')
            if not fid:
                continue
            key = (org, fid)
            _FIRST_SEEN_LIVE.setdefault(key, started)
            _LAST_VISIBLE[key] = started
    deadline = started + float(budget_seconds)
    for row in ordered:
        fixture_id = str(row.get('fixtureId') or '')
        if not fixture_id:
            continue
        if wall_now() >= deadline:
            break
        key = (org, fixture_id)
        if _SUMMARY_FLIGHT.is_inflight(key) and recall(org_id, fixture_id):
            continue
        try:
            payload = _SUMMARY_FLIGHT.do(
                key,
                lambda fid=fixture_id: Communicator.get_fixture_live_summary(org_id, fid),
            )
        except SynergyAuthError:
            return
        except SynergyApiError as exc:
            text = str(exc).lower()
            if 'budget' in text or '429' in text:
                return
            with _LOCK:
                _LAST_ATTEMPT[key] = wall_now()
            continue
        except Exception as exc:
            from synergy_inbounder.logs import data as log_data
            log_data.debug('live summary unavailable fixture=%s: %s', fixture_id, exc)
            with _LOCK:
                _LAST_ATTEMPT[key] = wall_now()
            continue
        now = wall_now()
        with _LOCK:
            _LAST_ATTEMPT[key] = now
            if isinstance(payload, dict) and 'data' in payload:
                _LAST_OK[key] = now
        label = label_from_summary(payload)
        if label:
            remember(org_id, fixture_id, label)


def summary_last_ok_epoch(org_id, fixture_ids, cadence_s=35):
    """Oldest effective summary timestamp across visible IN_PROGRESS fixtures."""
    if not org_id or not fixture_ids:
        return None
    org = str(org_id)
    now = wall_now()
    grace = 2.0 * float(cadence_s)
    values = []
    with _LOCK:
        for raw_fid in fixture_ids:
            fid = str(raw_fid or '')
            if not fid:
                continue
            key = (org, fid)
            last_vis = _LAST_VISIBLE.get(key)
            if last_vis is not None and elapsed_since(last_vis, now=now) > grace:
                _LAST_OK.pop(key, None)
                _FIRST_SEEN_LIVE[key] = now
                _LAST_VISIBLE[key] = now
                values.append(now)
                continue
            stamp = _LAST_OK.get(key)
            if stamp is None:
                stamp = _FIRST_SEEN_LIVE.get(key)
            _LAST_VISIBLE[key] = now
            if stamp is not None:
                values.append(stamp)
    return min(values) if values else None


def _summary_clock(payload):
    if not isinstance(payload, dict):
        return None, None
    data = payload.get('data')
    item = None
    if isinstance(data, list) and data:
        item = data[0]
    elif isinstance(data, dict):
        item = data
    return _clock_pair(item)


def summary_period_id(payload):
    """Extract a positive integer periodId from a summary/live response, or None."""
    status, _clock = _summary_clock(payload)
    if not isinstance(status, dict):
        return None
    raw = status.get('periodId')
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value >= 1 else None


def summary_play_started(payload, quarter_seconds):
    """True on verified quarter advancement (periodId >= 2) or moved Q1 clock."""
    period = summary_period_id(payload)
    if period is None:
        return False
    if period >= 2:
        return True
    _status, clock = _summary_clock(payload)
    if not isinstance(clock, dict):
        return False
    secs = clock_to_seconds(clock.get('main'))
    if secs is None:
        return False
    try:
        limit = float(quarter_seconds)
    except (TypeError, ValueError):
        return False
    return 0.0 < secs < limit


def _probe_pregame_payload(org_id, fixture_id, min_interval_seconds=60.0, now_fn=None):
    """Fetch summary/live at most once per interval when no same-org game is active."""
    from synergy_inbounder.communicator import (
        Communicator,
        SynergyApiError,
        SynergyAuthError,
    )

    if not org_id or not fixture_id:
        return None
    org = str(org_id)
    fid = str(fixture_id)
    clock = wall_now if now_fn is None else now_fn
    now = clock()
    with _LOCK:
        if any(o == org for o, _ in _CLOCKS.keys()):
            return None
        last = _PREGAME_ATTEMPT.get((org, fid))
        if last is not None and elapsed_since(last, now=now) < float(min_interval_seconds):
            return None
    try:
        payload = _SUMMARY_FLIGHT.do(
            (org, fid),
            lambda: Communicator.get_fixture_live_summary(org_id, fixture_id),
        )
    except SynergyAuthError:
        raise
    except SynergyApiError as exc:
        text = str(exc).lower()
        if 'budget' not in text and '429' not in text:
            with _LOCK:
                _PREGAME_ATTEMPT[(org, fid)] = clock()
        return None
    except Exception as exc:
        from synergy_inbounder.logs import data as log_data
        log_data.debug('pregame summary probe unavailable fixture=%s: %s', fid, exc)
        with _LOCK:
            _PREGAME_ATTEMPT[(org, fid)] = clock()
        return None
    with _LOCK:
        _PREGAME_ATTEMPT[(org, fid)] = clock()
    return payload


def probe_pregame_period_id(org_id, fixture_id, min_interval_seconds=60.0, now_fn=None):
    """Compatibility wrapper returning summary periodId when pregame probe runs."""
    payload = _probe_pregame_payload(
        org_id,
        fixture_id,
        min_interval_seconds=min_interval_seconds,
        now_fn=now_fn,
    )
    return summary_period_id(payload) if payload is not None else None


def probe_pregame_started(org_id, fixture_id, quarter_seconds, min_interval_seconds=60.0, now_fn=None):
    """Probe summary/live and return True only when verified live play has started.

    Skips when this organization already has active IN_PROGRESS live clocks so
    Home live clocks are not starved of the 2 req/min summary quota.
    Re-raises SynergyAuthError fail-closed.
    """
    payload = _probe_pregame_payload(
        org_id,
        fixture_id,
        min_interval_seconds=min_interval_seconds,
        now_fn=now_fn,
    )
    if payload is None:
        return False
    return summary_play_started(payload, quarter_seconds)


def _clock_pair(item):
    if not isinstance(item, dict):
        return None, None
    status = item.get('status')
    clock = item.get('clock')
    if isinstance(status, dict) and isinstance(clock, dict):
        if 'periodId' in status or 'main' in clock:
            return status, clock
    inner = item.get('data')
    if isinstance(inner, dict) and inner is not item:
        return _clock_pair(inner)
    return None, None
