# -*- coding: utf-8 -*-
"""Coalesced chunked delta sync and SQLite hydration for default latest seasons."""
import datetime
import hashlib
import json
import math
import threading
import time

import pandas as pd

from domain.shot_zones import fixture_shot_summary
from inbound.cache import catalog_cache, frame_store, season_store
from inbound.cache.frame_store import LatestSeasonSnapshot
from inbound.cache.wall_clock import elapsed_since, wall_now
from synergy_inbounder.communicator import SynergyAuthError, force_body_refresh
from synergy_inbounder.game_status import is_finished_status, normalize_status
from synergy_inbounder.http_wave import run_wave
from synergy_inbounder.live_budget import SHORT_CACHE_SECONDS
from synergy_inbounder.logs import auth as log_auth
from synergy_inbounder.logs import season as log_season
from synergy_inbounder.logs import unexpected as log_unexpected
from synergy_inbounder.possessions import annotate_possessions, possession_counts
from synergy_inbounder.runtime_cache import taipei_now_label
from synergy_inbounder.settings import is_latest_season

LATEST_SEASON_TTL_SECONDS = 30 * 60
SYNC_FAILURE_COOLDOWN_SECONDS = 60.0

_retry_lock = threading.Lock()
_sync_retry_after = {}
_owner_force_lock = threading.Lock()
_owner_force = {}


def clear_sync_state():
    """Clear in-memory failure cooldowns (called by clear_runtime_caches / tests)."""
    with _retry_lock:
        _sync_retry_after.clear()
    with _owner_force_lock:
        _owner_force.clear()


def _retry_until(org_id, season_id):
    with _retry_lock:
        return float(_sync_retry_after.get((str(org_id), str(season_id)), 0.0))


def _set_retry_after(org_id, season_id, until_epoch):
    with _retry_lock:
        _sync_retry_after[(str(org_id), str(season_id))] = float(until_epoch)


def _clear_retry_after(org_id, season_id):
    with _retry_lock:
        _sync_retry_after.pop((str(org_id), str(season_id)), None)


def format_sync_warning(synced_at_epoch):
    """Build the yellow warning banner message from a cached snapshot's wall-clock epoch."""
    tz = datetime.timezone(datetime.timedelta(hours=8))
    when = datetime.datetime.fromtimestamp(float(synced_at_epoch or 0.0), tz=tz)
    return (
        'Could not refresh from Synergy. '
        'Showing cached data from {ts} UTC+8.'
    ).format(ts=when.strftime('%Y-%m-%d %H:%M'))


def build_frame_indexes(totals, periods):
    """Pre-slice season totals and periods DataFrames by (fixtureId, entityId)."""
    totals_by_key = {}
    periods_by_key = {}
    entities_by_fixture = {}

    if (
        totals is not None
        and len(totals) > 0
        and 'fixtureId' in getattr(totals, 'columns', [])
        and 'entityId' in getattr(totals, 'columns', [])
    ):
        t_fids = totals['fixtureId'].astype(str)
        t_eids = totals['entityId'].astype(str)
        for (fid, eid), group in totals.groupby([t_fids, t_eids], sort=False):
            totals_by_key[(fid, eid)] = group
            ent_list = entities_by_fixture.setdefault(fid, [])
            raw_entity = group['entityId'].iloc[0]
            if all(str(existing) != eid for existing in ent_list):
                ent_list.append(raw_entity)

    if (
        periods is not None
        and len(periods) > 0
        and 'fixtureId' in getattr(periods, 'columns', [])
        and 'entityId' in getattr(periods, 'columns', [])
    ):
        p_fids = periods['fixtureId'].astype(str)
        p_eids = periods['entityId'].astype(str)
        for (fid, eid), group in periods.groupby([p_fids, p_eids], sort=False):
            periods_by_key[(fid, eid)] = group
            ent_list = entities_by_fixture.setdefault(fid, [])
            raw_entity = group['entityId'].iloc[0]
            if all(str(existing) != eid for existing in ent_list):
                ent_list.append(raw_entity)

    return totals_by_key, periods_by_key, entities_by_fixture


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


def _build_pbp_summary(pbp_df):
    from domain.rates import flag_split_counts

    annotated = annotate_possessions(pbp_df)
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
    ot_periods = tuple(sorted(pid for pid in present_periods if pid not in (1, 2, 3, 4)))
    if len(ot_periods) > 1:
        slice_keys.append(ot_periods)

    by_period = {}
    for pkey in slice_keys:
        by_period[pkey] = {
            'poss': possession_counts(annotated, pkey),
            'leaves': flag_split_counts(annotated, entities, pkey),
        }
    return {'by_period': by_period}


def _build_fixture_summaries(row, pbp_df, facts_rows):
    """Single-pass builder for all 4 compact summaries with official starter fallback."""
    from synergy_inbounder.parser import Parser
    from synergy_reporter.rotation import team_on_court_seconds
    from synergy_reporter.team_lineups import _walk_game as _walk_lineup_game
    from synergy_reporter.team_rotation import _walk_payload, infer_opening_five

    fixture_id = str((row or {}).get('fixtureId') or '').strip()
    status = normalize_status((row or {}).get('status'))
    if pbp_df is None or getattr(pbp_df, 'empty', True):
        state = 'empty_confirmed' if status == 'CONFIRMED' else 'empty'
        return None, None, None, None, None, state

    pbp_summary = None
    try:
        pbp_summary = _build_pbp_summary(pbp_df)
    except Exception:
        pbp_summary = None

    shot_summary = None
    try:
        shot_summary = fixture_shot_summary(pbp_df, fixture_id=fixture_id)
    except Exception:
        shot_summary = None

    rotation_summary = None
    lineup_summary = None
    chosen_starters = None
    home = _entity_text((row or {}).get('teamIdHome'))
    away = _entity_text((row or {}).get('teamIdAway'))

    if home and away:
        try:
            seeded = {}
            for team_id in (home, away):
                opening = infer_opening_five(pbp_df, team_id)
                if opening:
                    seeded[team_id] = opening

            official_raw = Parser.starter_dict_from_rows(facts_rows or []) if facts_rows else {}
            official_by_text = {str(k): v for k, v in (official_raw or {}).items()}
            official = {}
            for team_id in (home, away):
                found = official_raw.get(team_id) or official_by_text.get(str(team_id))
                if found:
                    official[team_id] = list(found)

            official_tried = False
            payload = None
            if len(seeded) == 2:
                payload = _walk_payload(pbp_df, seeded, home, away)
                if (
                    team_on_court_seconds(payload, home) > 0
                    and team_on_court_seconds(payload, away) > 0
                ):
                    chosen_starters = seeded
                elif (
                    team_on_court_seconds(payload, home) > 0
                    or team_on_court_seconds(payload, away) > 0
                ):
                    chosen_starters = seeded

            if chosen_starters is None and official:
                merged = dict(seeded)
                merged.update(official)
                if len(merged) == 2:
                    official_tried = True
                    payload = _walk_payload(pbp_df, merged, home, away)
                    if (
                        team_on_court_seconds(payload, home) > 0
                        or team_on_court_seconds(payload, away) > 0
                    ):
                        chosen_starters = merged

            if chosen_starters is not None and payload is not None:
                rotation_summary = {
                    'payload': payload,
                    'starters': chosen_starters,
                    'official_tried': official_tried,
                }
                built = _walk_lineup_game(
                    {'fixture_id': fixture_id, 'home': home, 'away': away, 'pbp': pbp_df},
                    chosen_starters,
                )
                if built is not None:
                    lineup_summary = built
        except Exception:
            pass

    has_any = any(
        item is not None
        for item in (pbp_summary, shot_summary, rotation_summary, lineup_summary)
    )
    if has_any:
        pbp_state = 'ok'
    else:
        pbp_state = 'empty_confirmed' if status == 'CONFIRMED' else 'empty'
    return pbp_summary, shot_summary, rotation_summary, lineup_summary, chosen_starters, pbp_state


def _merge_shirts_from_facts(shirts, shirt_source, roster_rows, merged_rows):
    roster_people = set()
    for row in roster_rows or ():
        person_id = row.get('personId')
        team_id = row.get('entityId')
        number = row.get('shirtNumber')
        if number in (None, '') or not person_id or not team_id:
            continue
        tkey = str(team_id)
        pkey = str(person_id)
        roster_people.add((tkey, pkey))
        shirts.setdefault(tkey, {})[pkey] = number
        shirt_source[(tkey, pkey)] = 'roster'
    for row in merged_rows or ():
        person_id = row.get('personId')
        team_id = row.get('entityId')
        number = row.get('shirtNumber')
        if number in (None, '') or not person_id or not team_id:
            continue
        tkey = str(team_id)
        pkey = str(person_id)
        if (tkey, pkey) in roster_people or shirt_source.get((tkey, pkey)) == 'roster':
            continue
        shirts.setdefault(tkey, {})[pkey] = number
        shirt_source[(tkey, pkey)] = 'stats'


def _compute_content_hash(schedule_blob, totals_blob, periods_blob, fixtures_map):
    fixture_parts = []
    for fid in sorted(fixtures_map.keys()):
        item = fixtures_map[fid]
        digests = item.get('digests') or {}
        fixture_parts.append((
            fid,
            str(item.get('status') or ''),
            str(item.get('pbp_state') or ''),
            str(digests.get('pbp') or ''),
            str(digests.get('shot') or ''),
            str(digests.get('rotation') or ''),
            str(digests.get('lineup') or ''),
        ))
    payload = {
        'schedule': season_store.blob_digest(schedule_blob),
        'totals': season_store.blob_digest(totals_blob),
        'periods': season_store.blob_digest(periods_blob),
        'fixtures': fixture_parts,
    }
    raw = json.dumps(payload, separators=(',', ':'), sort_keys=True).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _snapshot_from_persisted(record, sync_warning=''):
    totals = record['totals']
    periods = record['periods']
    totals_by_key, periods_by_key, entities_by_fixture = build_frame_indexes(totals, periods)
    fixtures = record.get('fixtures') or {}
    pbp_summaries = {}
    shot_summaries = {}
    rotation_summaries = {}
    lineup_summaries = {}
    facts = {}
    starters = {}
    fixtures_meta = {}
    for fid, item in fixtures.items():
        if item.get('pbp_summary') is not None:
            pbp_summaries[fid] = item['pbp_summary']
        if item.get('shot_summary') is not None:
            shot_summaries[fid] = item['shot_summary']
        if item.get('rotation_summary') is not None:
            rotation_summaries[fid] = item['rotation_summary']
        if item.get('lineup_summary') is not None:
            lineup_summaries[fid] = item['lineup_summary']
        if item.get('facts') is not None:
            facts[fid] = item['facts']
        if item.get('starters') is not None:
            starters[fid] = item['starters']
        fixtures_meta[fid] = {
            'status': item.get('status') or '',
            'pbp_state': item.get('pbp_state') or 'ok',
            'updated_at_epoch': float(item.get('updated_at_epoch') or 0.0),
            'digests': dict(item.get('digests') or {}),
        }
    bundle = {
        'schedule': list(record.get('schedule') or []),
        'id_table': dict(record.get('id_table') or {}),
        'totals': totals,
        'periods': periods,
        'stamp': record.get('stamp') or '',
        'fetched_at': float(record.get('synced_at_epoch') or 0.0),
        'data_version': int(record.get('data_version') or 1),
        'sync_warning': sync_warning,
        'totals_by_key': totals_by_key,
        'periods_by_key': periods_by_key,
        'entities_by_fixture': entities_by_fixture,
    }
    return LatestSeasonSnapshot(
        org_id=str(record['org_id']),
        season_id=str(record['season_id']),
        data_version=int(record.get('data_version') or 1),
        synced_at_epoch=float(record.get('synced_at_epoch') or 0.0),
        content_hash=str(record.get('content_hash') or ''),
        stamp=str(record.get('stamp') or ''),
        bundle=bundle,
        totals_by_key=totals_by_key,
        periods_by_key=periods_by_key,
        entities_by_fixture=entities_by_fixture,
        pbp_summaries=pbp_summaries,
        shot_summaries=shot_summaries,
        rotation_summaries=rotation_summaries,
        lineup_summaries=lineup_summaries,
        facts=facts,
        starters=starters,
        shirts={str(k): dict(v or {}) for k, v in (record.get('shirts') or {}).items()},
        fixtures_meta=fixtures_meta,
        sync_warning=sync_warning,
    )


def _snapshot_with_warning(snap, warning):
    bundle = dict(snap.bundle)
    bundle['sync_warning'] = warning
    return LatestSeasonSnapshot(
        org_id=snap.org_id,
        season_id=snap.season_id,
        data_version=snap.data_version,
        synced_at_epoch=snap.synced_at_epoch,
        content_hash=snap.content_hash,
        stamp=snap.stamp,
        bundle=bundle,
        totals_by_key=snap.totals_by_key,
        periods_by_key=snap.periods_by_key,
        entities_by_fixture=snap.entities_by_fixture,
        pbp_summaries=snap.pbp_summaries,
        shot_summaries=snap.shot_summaries,
        rotation_summaries=snap.rotation_summaries,
        lineup_summaries=snap.lineup_summaries,
        facts=snap.facts,
        starters=snap.starters,
        shirts=snap.shirts,
        fixtures_meta=snap.fixtures_meta,
        sync_warning=warning,
    )


def _fixtures_state_from_snapshot(snap):
    if snap is None:
        return {}
    out = {}
    for fid, meta in (snap.fixtures_meta or {}).items():
        out[fid] = {
            'fixture_id': fid,
            'status': meta.get('status') or '',
            'pbp_state': meta.get('pbp_state') or 'ok',
            'updated_at_epoch': float(meta.get('updated_at_epoch') or 0.0),
            'pbp_summary': snap.pbp_summaries.get(fid),
            'shot_summary': snap.shot_summaries.get(fid),
            'rotation_summary': snap.rotation_summaries.get(fid),
            'lineup_summary': snap.lineup_summaries.get(fid),
            'facts': snap.facts.get(fid) or [],
            'starters': snap.starters.get(fid),
            'digests': dict(meta.get('digests') or {}),
        }
    return out


def _download_fixture_delta(org_id, row):
    """Fetch PBP, roster, and player stats for one finished fixture."""
    from synergy_inbounder.parser import Parser
    from synergy_reporter import team_rotation, team_season

    fid = str(row.get('fixtureId') or '').strip()
    status = row.get('status')
    pbp_df = None
    pbp_failed = False
    try:
        payload = team_season.Communicator_pbp(org_id, fid, status)
        pbp_df = Parser._pbp_df_from_json(payload)
    except SynergyAuthError:
        raise
    except Exception:
        log_unexpected.exception('latest season sync pbp failed fixture=%s', fid)
        pbp_failed = True

    roster_rows = []
    stats_rows = []
    try:
        roster_payload = team_rotation.default_fetch_roster(org_id, fid, status)
        if isinstance(roster_payload, list):
            roster_rows = roster_payload
        else:
            roster_rows = Parser._roster_from_fixture_json(roster_payload or {})
    except SynergyAuthError:
        raise
    except Exception:
        roster_rows = []

    try:
        stats_payload = team_rotation.default_fetch_player_rows(org_id, fid, status)
        if isinstance(stats_payload, dict):
            stats_rows = Parser._roster_from_json(stats_payload)
        else:
            stats_rows = list(stats_payload or [])
    except SynergyAuthError:
        raise
    except Exception:
        stats_rows = []

    merged_facts = Parser._merge_roster(roster_rows or [], stats_rows or [])
    return {
        'row': row,
        'fixture_id': fid,
        'status': normalize_status(status),
        'pbp_df': pbp_df,
        'pbp_failed': pbp_failed,
        'roster_rows': roster_rows or [],
        'merged_facts': merged_facts or [],
    }


def _normalize_stat_value(value):
    cleaned = season_store._json_clean(value)
    if isinstance(cleaned, float) and math.isfinite(cleaned):
        as_int = int(cleaned)
        if as_int == cleaned:
            return as_int
        return cleaned
    if isinstance(cleaned, dict):
        return _clean_statistics(cleaned)
    if isinstance(cleaned, list):
        return [_normalize_stat_value(item) for item in cleaned]
    return cleaned


def _clean_statistics(stats):
    if not isinstance(stats, dict):
        return {}
    cleaned = {}
    for key, value in stats.items():
        norm = _normalize_stat_value(value)
        if norm is None:
            continue
        cleaned[str(key)] = norm
    return cleaned


def _dump_statistics_doc(doc):
    return json.dumps(
        _normalize_stat_value(doc),
        sort_keys=True,
        separators=(',', ':'),
        allow_nan=False,
    )


def _digest_sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _key_text(value):
    if value is None:
        return ''
    norm = _normalize_stat_value(value)
    if norm is None:
        return ''
    return str(norm)


def _raw_items_for_fixture(items, fixture_id):
    matched = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        if str(item.get('fixtureId') or '').strip() == fixture_id:
            matched.append(item)
    return matched


def _stored_records(frame):
    if frame is None or not hasattr(frame, 'columns') or len(frame) == 0:
        return []
    if 'fixtureId' not in frame.columns:
        return []
    return frame.to_dict('records')


def _stored_statistics(record, stat_keys, sibling_keys):
    """Rebuild a statistics object for compare. Do not mutate the stored row."""
    skip = {'fixtureId', 'entityId', 'periodId'}
    sibling_only = set(sibling_keys) - set(stat_keys)
    keys = set(stat_keys)
    for key in record.keys():
        if key in skip or key in sibling_only:
            continue
        keys.add(str(key))
    stats = {}
    for key in keys:
        if key not in record:
            continue
        norm = _normalize_stat_value(record.get(key))
        if norm is None:
            continue
        stats[str(key)] = norm
    return stats


def _digest_from_raw(fixture_id, raw_totals, raw_periods):
    totals_doc = {}
    periods_doc = {}
    for item in _raw_items_for_fixture(raw_totals, fixture_id):
        eid = _key_text(item.get('entityId'))
        stats = item.get('statistics') if isinstance(item.get('statistics'), dict) else {}
        totals_doc[eid] = _clean_statistics(stats)
    for item in _raw_items_for_fixture(raw_periods, fixture_id):
        eid = _key_text(item.get('entityId'))
        pid = _key_text(item.get('periodId'))
        stats = item.get('statistics') if isinstance(item.get('statistics'), dict) else {}
        periods_doc.setdefault(eid, {})[pid] = _clean_statistics(stats)
    return _dump_statistics_doc({'totals': totals_doc, 'periods': periods_doc})


def _index_raw_keys(items, with_period):
    """Map (fixture, entity[, period]) to statistics keys and sibling keys."""
    indexed = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        fid = str(item.get('fixtureId') or '').strip()
        eid = _key_text(item.get('entityId'))
        if not fid:
            continue
        stat_keys = set()
        stats = item.get('statistics') if isinstance(item.get('statistics'), dict) else {}
        stat_keys.update(str(key) for key in stats.keys())
        sibling = {str(key) for key in item.keys() if key != 'statistics'}
        if with_period:
            pid = _key_text(item.get('periodId'))
            indexed[(fid, eid, pid)] = (stat_keys, sibling)
        else:
            indexed[(fid, eid)] = (stat_keys, sibling)
    return indexed


def _digest_from_frames(fixture_id, totals_frame, periods_frame, raw_totals, raw_periods):
    totals_keys = _index_raw_keys(raw_totals, with_period=False)
    period_keys = _index_raw_keys(raw_periods, with_period=True)
    totals_doc = {}
    periods_doc = {}
    for record in _stored_records(totals_frame):
        if str(record.get('fixtureId') or '').strip() != fixture_id:
            continue
        eid = _key_text(record.get('entityId'))
        stat_keys, sibling = totals_keys.get((fixture_id, eid), (set(), set()))
        totals_doc[eid] = _stored_statistics(record, stat_keys, sibling)
    for record in _stored_records(periods_frame):
        if str(record.get('fixtureId') or '').strip() != fixture_id:
            continue
        eid = _key_text(record.get('entityId'))
        pid = _key_text(record.get('periodId'))
        stat_keys, sibling = period_keys.get((fixture_id, eid, pid), (set(), set()))
        periods_doc.setdefault(eid, {})[pid] = _stored_statistics(record, stat_keys, sibling)
    return _dump_statistics_doc({'totals': totals_doc, 'periods': periods_doc})


def _needs_fixture_delta(existing, incoming_status, force, digest_changed):
    if existing is None:
        return True
    prev_status = normalize_status(existing.get('status'))
    incoming = normalize_status(incoming_status)
    prev_state = str(existing.get('pbp_state') or '')
    if prev_state == 'failed':
        return True
    if prev_status == 'FINISHED' and incoming == 'CONFIRMED':
        return True
    if prev_status == 'FINISHED' and incoming == 'FINISHED':
        return bool(digest_changed)
    if prev_status == 'CONFIRMED' and incoming == 'CONFIRMED':
        if prev_state == 'ok':
            return bool(digest_changed)
        if prev_state == 'empty_confirmed':
            return bool(force or digest_changed)
        return True
    return True


def _run_delta_sync(org_id, season_id, existing_snap, force, now, db_path):
    from synergy_reporter import team_season

    try:
        season_store.prune_non_latest(db_path=db_path)
    except Exception:
        log_unexpected.exception('season_cache.db prune failed')

    def _head_call(fn):
        def _run():
            if force:
                with force_body_refresh(SHORT_CACHE_SECONDS):
                    return fn()
            return fn()
        return _run

    if force:
        catalog_cache.invalidate_season_df(org_id, season_id)
    season_df, total_rows, period_rows, id_table = run_wave([
        _head_call(lambda: team_season.Parser.parse_season_game_list_df(org_id, season_id)),
        _head_call(lambda: team_season.Communicator_totals(org_id, season_id)),
        _head_call(lambda: team_season.Communicator_periods(org_id, season_id)),
        lambda: team_season.Parser.parse_id_tables(org_id),
    ])

    schedule = team_season._records(season_df)
    totals = team_season._normalize_items(total_rows, with_period=False)
    periods = team_season._normalize_items(period_rows, with_period=True)
    id_table = id_table or {}

    fixtures_map = _fixtures_state_from_snapshot(existing_snap)
    shirts = {
        str(k): dict(v or {})
        for k, v in (getattr(existing_snap, 'shirts', None) or {}).items()
    }
    shirt_source = {}

    finished_rows = []
    for row in schedule:
        if not isinstance(row, dict):
            continue
        if not is_finished_status(row.get('status')):
            continue
        fid = str(row.get('fixtureId') or '').strip()
        if fid:
            finished_rows.append(row)

    stored_bundle = getattr(existing_snap, 'bundle', None) or {}
    stored_totals = stored_bundle.get('totals') if existing_snap is not None else None
    stored_periods = stored_bundle.get('periods') if existing_snap is not None else None
    digest_by_fid = {}
    delta_rows = []
    for row in finished_rows:
        fid = str(row.get('fixtureId') or '').strip()
        incoming_status = normalize_status(row.get('status'))
        new_digest = _digest_from_raw(fid, total_rows, period_rows)
        if existing_snap is None:
            old_digest = ''
        else:
            old_digest = _digest_from_frames(
                fid, stored_totals, stored_periods, total_rows, period_rows,
            )
        digest_by_fid[fid] = (old_digest, new_digest)
        changed = old_digest != new_digest
        existing = fixtures_map.get(fid)
        if _needs_fixture_delta(existing, incoming_status, force, changed):
            delta_rows.append(row)
            continue
        log_season.info(
            'season fixture org=%s season=%s fixture=%s decision=skip old=%s new=%s',
            org_id, season_id, fid, _digest_sha(old_digest), _digest_sha(new_digest),
        )

    chunk_size = max(1, int(frame_store.RAW_PBP_LRU_LIMIT))
    for start in range(0, len(delta_rows), chunk_size):
        chunk = delta_rows[start:start + chunk_size]

        def _download_selected(row):
            with force_body_refresh(None):
                return _download_fixture_delta(org_id, row)

        fetched = run_wave([
            lambda r=r: _download_selected(r) for r in chunk
        ])

        chunk_db_rows = []
        for item in fetched:
            fid = item['fixture_id']
            row = item['row']
            pbp_df = item['pbp_df']
            pbp_failed = item['pbp_failed']
            roster_rows = item['roster_rows']
            merged_facts = item['merged_facts']
            _merge_shirts_from_facts(shirts, shirt_source, roster_rows, merged_facts)

            old_digest, new_digest = digest_by_fid.get(fid, ('', ''))
            if pbp_failed:
                item['pbp_df'] = None
                prev = fixtures_map.get(fid) or {}
                failed_state = 'failed'
                pbp_summary = prev.get('pbp_summary')
                shot_summary = prev.get('shot_summary')
                rotation_summary = prev.get('rotation_summary')
                lineup_summary = prev.get('lineup_summary')
                starters = prev.get('starters')
                merged_keep = prev.get('facts') if prev.get('facts') is not None else merged_facts
                fixtures_map[fid] = {
                    'fixture_id': fid,
                    'status': item['status'],
                    'pbp_state': failed_state,
                    'updated_at_epoch': now,
                    'pbp_summary': pbp_summary,
                    'shot_summary': shot_summary,
                    'rotation_summary': rotation_summary,
                    'lineup_summary': lineup_summary,
                    'facts': merged_keep,
                    'starters': starters,
                    'digests': dict(prev.get('digests') or {}),
                }
                chunk_db_rows.append({
                    'fixture_id': fid,
                    'status': item['status'],
                    'pbp_state': failed_state,
                    'updated_at_epoch': now,
                    'pbp_summary_blob': season_store.encode_pbp_summary(pbp_summary),
                    'shot_summary_blob': season_store.encode_shot_summary(shot_summary),
                    'rotation_summary_blob': season_store.encode_rotation_summary(rotation_summary),
                    'lineup_summary_blob': season_store.encode_lineup_summary(lineup_summary),
                    'facts_blob': season_store.encode_json_blob(merged_keep),
                    'starters_blob': season_store.encode_json_blob(starters),
                })
                log_season.info(
                    'season fixture org=%s season=%s fixture=%s decision=failed old=%s new=%s',
                    org_id, season_id, fid, _digest_sha(old_digest), _digest_sha(new_digest),
                )
                continue
            log_season.info(
                'season fixture org=%s season=%s fixture=%s decision=download old=%s new=%s',
                org_id, season_id, fid, _digest_sha(old_digest), _digest_sha(new_digest),
            )

            (
                pbp_summary,
                shot_summary,
                rotation_summary,
                lineup_summary,
                starters,
                pbp_state,
            ) = _build_fixture_summaries(row, pbp_df, merged_facts)
            # Release raw playbyplay_df immediately after single-pass walk.
            pbp_df = None
            item['pbp_df'] = None

            pbp_blob = season_store.encode_pbp_summary(pbp_summary)
            shot_blob = season_store.encode_shot_summary(shot_summary)
            rot_blob = season_store.encode_rotation_summary(rotation_summary)
            lin_blob = season_store.encode_lineup_summary(lineup_summary)
            facts_blob = season_store.encode_json_blob(merged_facts)
            starters_blob = season_store.encode_json_blob(starters)

            digests = {
                'pbp': season_store.blob_digest(pbp_blob),
                'shot': season_store.blob_digest(shot_blob),
                'rotation': season_store.blob_digest(rot_blob),
                'lineup': season_store.blob_digest(lin_blob),
            }
            fixtures_map[fid] = {
                'fixture_id': fid,
                'status': item['status'],
                'pbp_state': pbp_state,
                'updated_at_epoch': now,
                'pbp_summary': pbp_summary,
                'shot_summary': shot_summary,
                'rotation_summary': rotation_summary,
                'lineup_summary': lineup_summary,
                'facts': merged_facts,
                'starters': starters,
                'digests': digests,
            }
            chunk_db_rows.append({
                'fixture_id': fid,
                'status': item['status'],
                'pbp_state': pbp_state,
                'updated_at_epoch': now,
                'pbp_summary_blob': pbp_blob,
                'shot_summary_blob': shot_blob,
                'rotation_summary_blob': rot_blob,
                'lineup_summary_blob': lin_blob,
                'facts_blob': facts_blob,
                'starters_blob': starters_blob,
            })

        if chunk_db_rows:
            season_store.save_season_delta(
                org_id, season_id, fixture_rows=chunk_db_rows, db_path=db_path,
            )

    schedule_blob = season_store.encode_json_blob(schedule)
    id_table_blob = season_store.encode_json_blob(id_table)
    totals_blob = season_store.encode_dataframe(totals)
    periods_blob = season_store.encode_dataframe(periods)
    shirts_blob = season_store.encode_json_blob(shirts)

    content_hash = _compute_content_hash(
        schedule_blob, totals_blob, periods_blob, fixtures_map,
    )
    if existing_snap is not None and existing_snap.content_hash == content_hash:
        data_version = int(existing_snap.data_version)
    elif existing_snap is not None:
        data_version = int(existing_snap.data_version) + 1
    else:
        data_version = 1

    stamp = taipei_now_label()
    season_store.save_season_delta(
        org_id,
        season_id,
        meta={
            'data_version': data_version,
            'synced_at_epoch': now,
            'stamp': stamp,
            'content_hash': content_hash,
            'schedule_blob': schedule_blob,
            'id_table_blob': id_table_blob,
            'totals_blob': totals_blob,
            'periods_blob': periods_blob,
            'shirts_blob': shirts_blob,
        },
        db_path=db_path,
    )

    persisted_view = {
        'org_id': str(org_id),
        'season_id': str(season_id),
        'data_version': data_version,
        'synced_at_epoch': now,
        'stamp': stamp,
        'content_hash': content_hash,
        'schedule': schedule,
        'id_table': id_table,
        'totals': totals,
        'periods': periods,
        'shirts': shirts,
        'fixtures': fixtures_map,
    }
    snap = _snapshot_from_persisted(persisted_view, sync_warning='')
    frame_store.set_latest_snapshot(org_id, season_id, snap)
    _clear_retry_after(org_id, season_id)
    _log_sync_return(org_id, season_id, force, existing_snap, snap, 'delta')
    return snap


def _log_sync_return(org_id, season_id, force, previous, snap, path):
    epoch = 0.0
    if previous is not None:
        epoch = float(getattr(previous, 'synced_at_epoch', 0.0) or 0.0)
    age = elapsed_since(epoch) if previous is not None else -1.0
    version = getattr(snap, 'data_version', None)
    log_season.info(
        'season sync org=%s season=%s force=%s age=%s data_version=%s path=%s',
        org_id, season_id, bool(force), age, version, path,
    )


def ensure_latest_season_synced(
    org_id,
    season_id,
    force=False,
    now_fn=None,
    db_path=None,
):
    """Ensure the latest season is hydrated and synced within 30 minutes.

    - Fresh RAM hit (<30 min, !force): returns immediately.
    - Cold boot with fresh SQLite (<30 min, !force): hydrates under singleflight.
    - Stale (>=30 min) or ``force=True``: re-reads the season head and downloads
      finished fixtures whose statistics digest changed, whose ``pbp_state`` is
      ``failed`` or otherwise not ``ok``, or whose status changed from
      ``FINISHED`` to ``CONFIRMED``. ``empty_confirmed`` downloads on a normal
      open only when the digest changes, and on ``force=True`` even when it
      matches. A fixture that remains ``FINISHED`` downloads only when the
      digest changes. A matching ``CONFIRMED`` ``ok`` fixture is not downloaded,
      including when ``force=True``. Chunks stay at ``RAW_PBP_LRU_LIMIT``.
      ``synced_at_epoch`` advances when the attempt finishes.
    - Non-auth upstream failure with a persisted snapshot: returns that snapshot
      with a yellow ``sync_warning`` and sets a 60s retry cooldown. ``force=True``
      ignores the cooldown. With no snapshot, the error is re-raised.
    - ``SynergyAuthError`` (401/403): always fails closed (never serves cached data).
    """
    if not is_latest_season(org_id, season_id):
        raise ValueError(
            'ensure_latest_season_synced called for non-latest season ({0}, {1})'.format(
                org_id, season_id,
            )
        )
    clock = wall_now if now_fn is None else now_fn
    now = float(clock())

    if not force:
        snap = frame_store.get_latest_snapshot(org_id, season_id)
        if snap is not None:
            if elapsed_since(snap.synced_at_epoch, now=now) < LATEST_SEASON_TTL_SECONDS:
                _log_sync_return(org_id, season_id, force, snap, snap, 'fresh')
                return snap
            if now < _retry_until(org_id, season_id):
                _log_sync_return(org_id, season_id, force, snap, snap, 'cooldown')
                return snap

    sync_key = (str(org_id), str(season_id))

    def _sync():
        with _owner_force_lock:
            _owner_force[sync_key] = bool(force)
        moment = float(clock())
        snap = frame_store.get_latest_snapshot(org_id, season_id)
        if snap is None:
            persisted = frame_store.singleflight(
                ('season_hydrate', str(org_id), str(season_id)),
                lambda: season_store.load_season(org_id, season_id, db_path=db_path),
            )
            if persisted is not None:
                snap = _snapshot_from_persisted(persisted, sync_warning='')
                frame_store.set_latest_snapshot(org_id, season_id, snap)

        if not force and snap is not None:
            if elapsed_since(snap.synced_at_epoch, now=moment) < LATEST_SEASON_TTL_SECONDS:
                _log_sync_return(org_id, season_id, force, snap, snap, 'fresh')
                return snap
            if moment < _retry_until(org_id, season_id):
                _log_sync_return(org_id, season_id, force, snap, snap, 'cooldown')
                return snap

        try:
            return _run_delta_sync(org_id, season_id, snap, force, moment, db_path)
        except SynergyAuthError:
            log_auth.exception(
                'latest season sync auth failed org=%s season=%s', org_id, season_id,
            )
            raise
        except Exception:
            log_unexpected.exception(
                'latest season sync failed org=%s season=%s', org_id, season_id,
            )
            if snap is not None:
                _set_retry_after(
                    org_id, season_id, moment + SYNC_FAILURE_COOLDOWN_SECONDS,
                )
                warned = _snapshot_with_warning(
                    snap, format_sync_warning(snap.synced_at_epoch),
                )
                frame_store.set_latest_snapshot(org_id, season_id, warned)
                return warned
            raise

    while True:
        result = frame_store.singleflight(
            ('season_sync', str(org_id), str(season_id)),
            _sync,
        )
        with _owner_force_lock:
            owner_force = _owner_force.get(sync_key, bool(force))
        if not force or owner_force:
            return result
        # The completed flight can still be mapped until its owner leaves
        # ``finally``. A tight retry would adopt that result again.
        time.sleep(0.001)
