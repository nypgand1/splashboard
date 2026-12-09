# -*- coding: utf-8 -*-
"""Persistent compact summary store for default latest seasons (/data/season_cache.db).

Strict SQLite 3.22.0 compatibility:
- Uses ``INSERT OR REPLACE`` inside ``BEGIN IMMEDIATE ... COMMIT`` (no upsert
  clauses, no ``RETURNING``, no ``DROP COLUMN``).
- Isolated from ``/data/auth.db``; all schema initialization, corruption, and
  ``user_version`` mismatch recovery run under ``_STORE_LOCK`` after closing
  any open connection to avoid ``SQLITE_READONLY_DBMOVED``.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import threading
import zlib

import pandas as pd

from synergy_inbounder.logs import unexpected as log_unexpected
from synergy_inbounder.settings import is_latest_season, season_cache_db_path

SCHEMA_VERSION = 1
_STORE_LOCK = threading.RLock()

_CREATE_SEASON_META_SQL = """
CREATE TABLE IF NOT EXISTS season_meta (
    org_id TEXT NOT NULL,
    season_id TEXT NOT NULL,
    data_version INTEGER NOT NULL,
    synced_at_epoch REAL NOT NULL,
    stamp TEXT,
    content_hash TEXT NOT NULL,
    schedule_blob BLOB NOT NULL,
    id_table_blob BLOB NOT NULL,
    totals_blob BLOB NOT NULL,
    periods_blob BLOB NOT NULL,
    shirts_blob BLOB NOT NULL,
    PRIMARY KEY (org_id, season_id)
)
"""

_CREATE_FIXTURE_SUMMARIES_SQL = """
CREATE TABLE IF NOT EXISTS fixture_summaries (
    org_id TEXT NOT NULL,
    season_id TEXT NOT NULL,
    fixture_id TEXT NOT NULL,
    status TEXT NOT NULL,
    pbp_state TEXT NOT NULL,
    updated_at_epoch REAL NOT NULL,
    pbp_summary_blob BLOB,
    shot_summary_blob BLOB,
    rotation_summary_blob BLOB,
    lineup_summary_blob BLOB,
    facts_blob BLOB,
    starters_blob BLOB,
    PRIMARY KEY (org_id, season_id, fixture_id)
)
"""


def _json_clean(value):
    """Recursively normalize pandas/numpy/NaN values into strict JSON primitives."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, dict):
        return {str(k): _json_clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_clean(item) for item in value]
    if hasattr(value, 'item') and callable(value.item):
        try:
            return _json_clean(value.item())
        except Exception:
            pass
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def _compress_json(obj):
    raw = json.dumps(
        _json_clean(obj),
        separators=(',', ':'),
        sort_keys=True,
        allow_nan=False,
    ).encode('utf-8')
    return zlib.compress(raw, level=6)


def _decompress_json(blob):
    if blob is None:
        return None
    raw = zlib.decompress(bytes(blob))
    return json.loads(raw.decode('utf-8'))


def encode_json_blob(obj):
    if obj is None:
        return None
    return _compress_json(obj)


def decode_json_blob(blob):
    return _decompress_json(blob)


def blob_digest(blob):
    if not blob:
        return ''
    return hashlib.sha256(bytes(blob)).hexdigest()


def encode_dataframe(frame):
    """Encode a pandas DataFrame using NaN-safe split orientation."""
    if frame is None or not hasattr(frame, 'columns'):
        return _compress_json({'columns': [], 'data': []})
    columns = [str(col) for col in frame.columns.tolist()]
    if len(frame) == 0:
        return _compress_json({'columns': columns, 'data': []})
    split = frame.to_dict('split')
    return _compress_json({
        'columns': columns,
        'data': split.get('data') or [],
    })


def decode_dataframe(blob):
    payload = _decompress_json(blob)
    if not isinstance(payload, dict):
        return pd.DataFrame()
    columns = payload.get('columns') or []
    data = payload.get('data') or []
    if not columns and not data:
        return pd.DataFrame()
    return pd.DataFrame(data, columns=columns)


def _encode_period_key(pkey):
    if pkey is None:
        return 'all'
    if isinstance(pkey, (tuple, list)):
        return ','.join(str(int(pid)) for pid in pkey)
    return str(pkey)


def _decode_period_key(text):
    if text == 'all' or text is None:
        return None
    parts = [part.strip() for part in str(text).split(',') if part.strip()]
    return tuple(int(part) for part in parts)


def encode_pbp_summary(summary):
    """Encode pbp_summary ({'by_period': {None|tuple[int,...]: {'poss', 'leaves'}}})."""
    if summary is None:
        return None
    by_period = {}
    for pkey, entry in ((summary.get('by_period') or {}).items()):
        if not isinstance(entry, dict):
            continue
        by_period[_encode_period_key(pkey)] = {
            'poss': _json_clean(entry.get('poss') or {}),
            'leaves': _json_clean(entry.get('leaves') or {}),
        }
    return _compress_json({'by_period': by_period})


def decode_pbp_summary(blob):
    payload = _decompress_json(blob)
    if not isinstance(payload, dict):
        return None
    by_period = {}
    for raw_key, entry in ((payload.get('by_period') or {}).items()):
        if not isinstance(entry, dict):
            continue
        by_period[_decode_period_key(raw_key)] = {
            'poss': dict(entry.get('poss') or {}),
            'leaves': {
                str(team): dict(leaves or {})
                for team, leaves in (entry.get('leaves') or {}).items()
            },
        }
    return {'by_period': by_period}


def encode_lineup_summary(summary):
    """Encode lineup_summary converting 5-tuple fives keys and tuple IDs to JSON."""
    if summary is None:
        return None
    fives_out = {}
    for team_key, grouped in ((summary.get('fives') or {}).items()):
        team_bucket = {}
        for ids_key, item in (grouped or {}).items():
            if not isinstance(item, dict):
                continue
            raw_ids = item.get('ids') or ids_key
            ids_list = [str(pid) for pid in raw_ids]
            wire_key = ','.join(ids_list)
            team_bucket[wire_key] = {
                'ids': ids_list,
                'duration': float(item.get('duration') or 0.0),
                'own': _json_clean(item.get('own') or {}),
                'opp': _json_clean(item.get('opp') or {}),
            }
        fives_out[str(team_key)] = team_bucket
    pairs_out = []
    for pair in (summary.get('pairs') or []):
        if not isinstance(pair, dict):
            continue
        pairs_out.append({
            'home_team': str(pair.get('home_team') or ''),
            'away_team': str(pair.get('away_team') or ''),
            'home': [str(pid) for pid in (pair.get('home') or ())],
            'away': [str(pid) for pid in (pair.get('away') or ())],
            'duration': float(pair.get('duration') or 0.0),
            'home_stats': _json_clean(pair.get('home_stats') or {}),
            'away_stats': _json_clean(pair.get('away_stats') or {}),
        })
    return _compress_json({'fives': fives_out, 'pairs': pairs_out})


def decode_lineup_summary(blob):
    payload = _decompress_json(blob)
    if not isinstance(payload, dict):
        return None
    fives_out = {}
    for team_key, grouped in ((payload.get('fives') or {}).items()):
        team_bucket = {}
        for wire_key, item in (grouped or {}).items():
            if not isinstance(item, dict):
                continue
            raw_ids = item.get('ids')
            if isinstance(raw_ids, list) and raw_ids:
                ids_tuple = tuple(str(pid) for pid in raw_ids)
            else:
                ids_tuple = tuple(part for part in str(wire_key).split(',') if part)
            team_bucket[ids_tuple] = {
                'ids': ids_tuple,
                'duration': float(item.get('duration') or 0.0),
                'own': dict(item.get('own') or {}),
                'opp': dict(item.get('opp') or {}),
            }
        fives_out[str(team_key)] = team_bucket
    pairs_out = []
    for pair in (payload.get('pairs') or []):
        if not isinstance(pair, dict):
            continue
        pairs_out.append({
            'home_team': str(pair.get('home_team') or ''),
            'away_team': str(pair.get('away_team') or ''),
            'home': tuple(str(pid) for pid in (pair.get('home') or ())),
            'away': tuple(str(pid) for pid in (pair.get('away') or ())),
            'duration': float(pair.get('duration') or 0.0),
            'home_stats': dict(pair.get('home_stats') or {}),
            'away_stats': dict(pair.get('away_stats') or {}),
        })
    return {'fives': fives_out, 'pairs': pairs_out}


def encode_shot_summary(summary):
    """Encode shot_summary ({'by_team': {team: {period_int: {'totals': {area_int: ...}, 'placed': int}}}})."""
    if summary is None:
        return None
    return _compress_json(summary)


def decode_shot_summary(blob):
    payload = _decompress_json(blob)
    if not isinstance(payload, dict):
        return None
    by_team_out = {}
    for team_key, per_period in ((payload.get('by_team') or {}).items()):
        periods_out = {}
        for raw_pid, entry in (per_period or {}).items():
            if not isinstance(entry, dict):
                continue
            try:
                period_id = int(raw_pid)
            except (TypeError, ValueError):
                continue
            totals_out = {}
            for raw_area, bucket in (entry.get('totals') or {}).items():
                try:
                    area = int(raw_area)
                except (TypeError, ValueError):
                    continue
                if isinstance(bucket, dict):
                    totals_out[area] = {
                        'two_m': int(bucket.get('two_m') or 0),
                        'three_m': int(bucket.get('three_m') or 0),
                        'attempts': int(bucket.get('attempts') or 0),
                    }
            periods_out[period_id] = {
                'totals': totals_out,
                'placed': int(entry.get('placed') or 0),
            }
        by_team_out[str(team_key)] = periods_out
    return {'by_team': by_team_out}


def encode_rotation_summary(summary):
    if summary is None:
        return None
    return _compress_json(summary)


def decode_rotation_summary(blob):
    payload = _decompress_json(blob)
    if not isinstance(payload, dict):
        return None
    return payload


def _resolve_path(db_path=None):
    return str(db_path or season_cache_db_path())


def _unlink_db_files(path):
    for suffix in ('', '-wal', '-shm'):
        target = path + suffix
        try:
            if os.path.exists(target):
                os.unlink(target)
        except OSError:
            pass


def _open_conn(path):
    parent = Path(path).parent
    parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=NORMAL')
    conn.execute('PRAGMA busy_timeout=5000')
    return conn


def _init_or_recreate_locked(path):
    """Ensure SQLite schema at SCHEMA_VERSION; close+unlink+recreate on mismatch or corruption."""
    conn = None
    try:
        conn = _open_conn(path)
        row = conn.execute('PRAGMA user_version').fetchone()
        version = int(row[0]) if row else 0
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        has_schema = 'season_meta' in tables and 'fixture_summaries' in tables
        if version == SCHEMA_VERSION and has_schema:
            return conn
        if version == 0 and not tables:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute(_CREATE_SEASON_META_SQL)
            conn.execute(_CREATE_FIXTURE_SUMMARIES_SQL)
            conn.execute('PRAGMA user_version = {v}'.format(v=SCHEMA_VERSION))
            conn.execute('COMMIT')
            return conn
        conn.close()
        conn = None
    except sqlite3.DatabaseError:
        log_unexpected.warning('season_cache.db corrupted; recreating %s', path)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            conn = None

    _unlink_db_files(path)
    conn = _open_conn(path)
    conn.execute('BEGIN IMMEDIATE')
    conn.execute(_CREATE_SEASON_META_SQL)
    conn.execute(_CREATE_FIXTURE_SUMMARIES_SQL)
    conn.execute('PRAGMA user_version = {v}'.format(v=SCHEMA_VERSION))
    conn.execute('COMMIT')
    return conn


def prune_non_latest(db_path=None):
    """Delete persisted rows whose (org_id, season_id) is no longer a latest season."""
    path = _resolve_path(db_path)
    with _STORE_LOCK:
        conn = _init_or_recreate_locked(path)
        try:
            keys = set()
            for row in conn.execute('SELECT org_id, season_id FROM season_meta').fetchall():
                keys.add((str(row['org_id']), str(row['season_id'])))
            for row in conn.execute(
                'SELECT DISTINCT org_id, season_id FROM fixture_summaries'
            ).fetchall():
                keys.add((str(row['org_id']), str(row['season_id'])))
            stale = [pair for pair in keys if not is_latest_season(pair[0], pair[1])]
            if not stale:
                return 0
            conn.execute('BEGIN IMMEDIATE')
            for org_id, season_id in stale:
                conn.execute(
                    'DELETE FROM fixture_summaries WHERE org_id = ? AND season_id = ?',
                    (org_id, season_id),
                )
                conn.execute(
                    'DELETE FROM season_meta WHERE org_id = ? AND season_id = ?',
                    (org_id, season_id),
                )
            conn.execute('COMMIT')
            return len(stale)
        except Exception:
            try:
                conn.execute('ROLLBACK')
            except Exception:
                pass
            raise
        finally:
            conn.close()


def load_season(org_id, season_id, db_path=None):
    """Hydrate persisted season metadata and all fixture summaries, or None if absent."""
    path = _resolve_path(db_path)
    org = str(org_id)
    season = str(season_id)
    with _STORE_LOCK:
        if not os.path.exists(path):
            return None
        conn = None
        try:
            conn = _init_or_recreate_locked(path)
            meta_row = conn.execute(
                'SELECT * FROM season_meta WHERE org_id = ? AND season_id = ?',
                (org, season),
            ).fetchone()
            if meta_row is None:
                return None
            fixture_rows = conn.execute(
                'SELECT * FROM fixture_summaries WHERE org_id = ? AND season_id = ?',
                (org, season),
            ).fetchall()
        except sqlite3.DatabaseError:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
                conn = None
            _unlink_db_files(path)
            return None
        finally:
            if conn is not None:
                conn.close()

    try:
        schedule = decode_json_blob(meta_row['schedule_blob']) or []
        id_table = decode_json_blob(meta_row['id_table_blob']) or {}
        totals = decode_dataframe(meta_row['totals_blob'])
        periods = decode_dataframe(meta_row['periods_blob'])
        shirts = decode_json_blob(meta_row['shirts_blob']) or {}
        fixtures = {}
        for row in fixture_rows:
            fid = str(row['fixture_id'])
            pbp_blob = row['pbp_summary_blob']
            shot_blob = row['shot_summary_blob']
            rot_blob = row['rotation_summary_blob']
            lin_blob = row['lineup_summary_blob']
            facts_blob = row['facts_blob']
            starters_blob = row['starters_blob']
            fixtures[fid] = {
                'fixture_id': fid,
                'status': str(row['status'] or ''),
                'pbp_state': str(row['pbp_state'] or 'ok'),
                'updated_at_epoch': float(row['updated_at_epoch'] or 0.0),
                'pbp_summary': decode_pbp_summary(pbp_blob) if pbp_blob else None,
                'shot_summary': decode_shot_summary(shot_blob) if shot_blob else None,
                'rotation_summary': decode_rotation_summary(rot_blob) if rot_blob else None,
                'lineup_summary': decode_lineup_summary(lin_blob) if lin_blob else None,
                'facts': decode_json_blob(facts_blob) if facts_blob else [],
                'starters': decode_json_blob(starters_blob) if starters_blob else None,
                'digests': {
                    'pbp': blob_digest(pbp_blob),
                    'shot': blob_digest(shot_blob),
                    'rotation': blob_digest(rot_blob),
                    'lineup': blob_digest(lin_blob),
                },
            }
        return {
            'org_id': org,
            'season_id': season,
            'data_version': int(meta_row['data_version'] or 1),
            'synced_at_epoch': float(meta_row['synced_at_epoch'] or 0.0),
            'stamp': meta_row['stamp'] or '',
            'content_hash': str(meta_row['content_hash'] or ''),
            'schedule': schedule,
            'id_table': id_table,
            'totals': totals,
            'periods': periods,
            'shirts': shirts,
            'fixtures': fixtures,
        }
    except Exception:
        log_unexpected.exception(
            'season_cache.db decode failed org=%s season=%s; recreating', org, season,
        )
        with _STORE_LOCK:
            _unlink_db_files(path)
        return None


def save_season_delta(
    org_id,
    season_id,
    meta=None,
    fixture_rows=None,
    db_path=None,
):
    """Atomically upsert season_meta and/or a chunk of fixture_summaries."""
    path = _resolve_path(db_path)
    org = str(org_id)
    season = str(season_id)

    encoded_fixtures = []
    for item in fixture_rows or ():
        pbp_blob = (
            item['pbp_summary_blob']
            if 'pbp_summary_blob' in item
            else encode_pbp_summary(item.get('pbp_summary'))
        )
        shot_blob = (
            item['shot_summary_blob']
            if 'shot_summary_blob' in item
            else encode_shot_summary(item.get('shot_summary'))
        )
        rot_blob = (
            item['rotation_summary_blob']
            if 'rotation_summary_blob' in item
            else encode_rotation_summary(item.get('rotation_summary'))
        )
        lin_blob = (
            item['lineup_summary_blob']
            if 'lineup_summary_blob' in item
            else encode_lineup_summary(item.get('lineup_summary'))
        )
        facts_blob = (
            item['facts_blob']
            if 'facts_blob' in item
            else encode_json_blob(item.get('facts'))
        )
        starters_blob = (
            item['starters_blob']
            if 'starters_blob' in item
            else encode_json_blob(item.get('starters'))
        )
        encoded_fixtures.append((
            org,
            season,
            str(item['fixture_id']),
            str(item.get('status') or ''),
            str(item.get('pbp_state') or 'ok'),
            float(item.get('updated_at_epoch') or 0.0),
            pbp_blob,
            shot_blob,
            rot_blob,
            lin_blob,
            facts_blob,
            starters_blob,
        ))

    encoded_meta = None
    if meta is not None:
        schedule_blob = (
            meta['schedule_blob']
            if 'schedule_blob' in meta
            else encode_json_blob(meta.get('schedule') or [])
        )
        id_table_blob = (
            meta['id_table_blob']
            if 'id_table_blob' in meta
            else encode_json_blob(meta.get('id_table') or {})
        )
        totals_blob = (
            meta['totals_blob']
            if 'totals_blob' in meta
            else encode_dataframe(meta.get('totals'))
        )
        periods_blob = (
            meta['periods_blob']
            if 'periods_blob' in meta
            else encode_dataframe(meta.get('periods'))
        )
        shirts_blob = (
            meta['shirts_blob']
            if 'shirts_blob' in meta
            else encode_json_blob(meta.get('shirts') or {})
        )
        encoded_meta = (
            org,
            season,
            int(meta.get('data_version') or 1),
            float(meta.get('synced_at_epoch') or 0.0),
            str(meta.get('stamp') or ''),
            str(meta.get('content_hash') or ''),
            schedule_blob,
            id_table_blob,
            totals_blob,
            periods_blob,
            shirts_blob,
        )

    with _STORE_LOCK:
        conn = _init_or_recreate_locked(path)
        try:
            conn.execute('BEGIN IMMEDIATE')
            if encoded_fixtures:
                conn.executemany(
                    'INSERT OR REPLACE INTO fixture_summaries ('
                    'org_id, season_id, fixture_id, status, pbp_state, updated_at_epoch, '
                    'pbp_summary_blob, shot_summary_blob, rotation_summary_blob, '
                    'lineup_summary_blob, facts_blob, starters_blob'
                    ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    encoded_fixtures,
                )
            if encoded_meta is not None:
                conn.execute(
                    'INSERT OR REPLACE INTO season_meta ('
                    'org_id, season_id, data_version, synced_at_epoch, stamp, content_hash, '
                    'schedule_blob, id_table_blob, totals_blob, periods_blob, shirts_blob'
                    ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    encoded_meta,
                )
            conn.execute('COMMIT')
        except Exception:
            try:
                conn.execute('ROLLBACK')
            except Exception:
                pass
            raise
        finally:
            conn.close()


def delete_season(org_id, season_id, db_path=None):
    """Remove one season's persisted rows (useful for tests/reset)."""
    path = _resolve_path(db_path)
    org = str(org_id)
    season = str(season_id)
    with _STORE_LOCK:
        if not os.path.exists(path):
            return
        conn = _init_or_recreate_locked(path)
        try:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute(
                'DELETE FROM fixture_summaries WHERE org_id = ? AND season_id = ?',
                (org, season),
            )
            conn.execute(
                'DELETE FROM season_meta WHERE org_id = ? AND season_id = ?',
                (org, season),
            )
            conn.execute('COMMIT')
        except Exception:
            try:
                conn.execute('ROLLBACK')
            except Exception:
                pass
            raise
        finally:
            conn.close()
