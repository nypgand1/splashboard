# -*- coding: utf-8 -*-
"""Cache Module 1: Organization Catalog & Season Schedule Cache (TTL 2h / 30s).

Uses manual singleflight dicts to coalesce concurrent requests for ``season_df``
and ``id_table``, with stale-on-error fallback (`delayed=True`).
"""
import concurrent.futures
from concurrent.futures import Future
import datetime
import threading

from inbound.cache.wall_clock import elapsed_since, wall_now
from synergy_inbounder.live_budget import LONG_CACHE_SECONDS, SHORT_CACHE_SECONDS

SEASON_LIST_TTL_SECONDS = SHORT_CACHE_SECONDS
ID_TABLE_TTL_SECONDS = LONG_CACHE_SECONDS

_meta_lock = threading.Lock()
_season_cache = {}
_season_inflight = {}
_id_table_cache = {}
_id_inflight = {}


def taipei_now_label():
    when = datetime.datetime.now(tz=datetime.timezone(datetime.timedelta(hours=8)))
    return 'Last Update: {when}'.format(when=when)


def load_meta(cache, inflight, key, ttl, builder, now, allow_stale=False, wait_timeout=None):
    from synergy_inbounder.communicator import SynergyAuthError

    with _meta_lock:
        entry = cache.get(key)
        if entry and elapsed_since(entry['fetched_at'], now=now) < ttl:
            return entry['value']
        fut = inflight.get(key)
        if fut is None:
            fut = Future()
            inflight[key] = fut
            is_builder = True
        elif allow_stale and entry is not None:
            return entry['value']
        else:
            is_builder = False
    if not is_builder:
        if wait_timeout is None:
            return fut.result()
        try:
            return fut.result(timeout=wait_timeout)
        except concurrent.futures.TimeoutError:
            with _meta_lock:
                entry = cache.get(key)
                if entry is not None:
                    if elapsed_since(entry['fetched_at'], now=wall_now()) >= ttl:
                        entry['delayed'] = True
                    return entry['value']
            raise
    try:
        value = builder()
        with _meta_lock:
            cache[key] = {
                'value': value,
                'fetched_at': wall_now(),
                'delayed': False,
                'label': taipei_now_label(),
            }
        fut.set_result(value)
        return value
    except SynergyAuthError as exc:
        from synergy_inbounder.logs import auth
        auth.exception('meta refresh auth failed')
        fut.set_exception(exc)
        raise
    except Exception as exc:
        from synergy_inbounder.logs import unexpected
        unexpected.exception('meta refresh failed')
        with _meta_lock:
            entry = cache.get(key)
            if entry:
                entry['delayed'] = True
                fut.set_result(entry['value'])
                return entry['value']
        fut.set_exception(exc)
        raise
    finally:
        with _meta_lock:
            inflight.pop(key, None)


def get_cached_season_df(org_id, season_id, builder, now_fn=None, allow_stale=False, wait_timeout=None):
    moment = wall_now() if now_fn is None else now_fn()
    return load_meta(
        _season_cache,
        _season_inflight,
        (org_id, season_id),
        SEASON_LIST_TTL_SECONDS,
        builder,
        moment,
        allow_stale=allow_stale,
        wait_timeout=wait_timeout,
    )


def get_cached_id_table(org_id, builder, now_fn=None, allow_stale=False, wait_timeout=None):
    moment = wall_now() if now_fn is None else now_fn()
    return load_meta(
        _id_table_cache,
        _id_inflight,
        org_id,
        ID_TABLE_TTL_SECONDS,
        builder,
        moment,
        allow_stale=allow_stale,
        wait_timeout=wait_timeout,
    )


def invalidate_season_df(org_id, season_id):
    with _meta_lock:
        _season_cache.pop((org_id, season_id), None)


def season_refresh_state(org_id, season_id):
    with _meta_lock:
        entry = _season_cache.get((org_id, season_id))
        if not entry:
            return {'label': None, 'delayed': False, 'fetched_at': None}
        return {
            'label': entry.get('label'),
            'delayed': bool(entry.get('delayed')),
            'fetched_at': entry.get('fetched_at'),
        }


def id_refresh_state(org_id):
    with _meta_lock:
        entry = _id_table_cache.get(org_id)
        if not entry:
            return {'delayed': False}
        return {'delayed': bool(entry.get('delayed'))}


def cached_fixture_match(organization_id, game_id):
    wanted = str(game_id or '')
    if not wanted:
        return None, None
    with _meta_lock:
        items = list(_season_cache.items())
    for (org, season_id), entry in items:
        if org != organization_id:
            continue
        frame = entry.get('value') if isinstance(entry, dict) else None
        if frame is None or getattr(frame, 'empty', True) or 'fixtureId' not in getattr(frame, 'columns', []):
            continue
        matched = frame[frame['fixtureId'].astype(str) == wanted]
        if not matched.empty:
            return season_id, matched.iloc[0]
    return None, None


def cached_id_table(org_id):
    with _meta_lock:
        entry = _id_table_cache.get(org_id)
        if isinstance(entry, dict) and isinstance(entry.get('value'), dict):
            return entry['value']
        return None


def clear_catalog_cache():
    with _meta_lock:
        _season_cache.clear()
        _season_inflight.clear()
        _id_table_cache.clear()
        _id_inflight.clear()
