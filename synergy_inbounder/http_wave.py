# -*- coding: utf-8 -*-
"""One HTTP wave: per-worker-thread Session pools capped at ``MAX_WAVE_WORKERS``."""
from concurrent.futures import ThreadPoolExecutor
import threading

import requests
from requests.adapters import HTTPAdapter

from synergy_inbounder.communicator import _cache_hits, _force_expire, _force_refresh, _wave_local

MAX_WAVE_WORKERS = 12


def _make_worker_session(pool_size):
    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
    session.mount('https://', adapter)
    session.mount('http://', adapter)
    return session


def in_wave():
    """True inside a worker invocation already holding a per-wave Session."""
    return getattr(_wave_local, 'session', None) is not None


def run_wave(calls):
    """Run callables concurrently using one isolated ``requests.Session`` per worker thread."""
    jobs = list(calls or [])
    if not jobs:
        return []
    if in_wave():
        return [call() for call in jobs]
    size = len(jobs)
    workers = min(size, MAX_WAVE_WORKERS)
    thread_sessions = threading.local()
    created_sessions = []
    sessions_lock = threading.Lock()
    box = _cache_hits.get()
    force_exp = _force_expire.get()
    force_ref = _force_refresh.get()

    def _get_session():
        sess = getattr(thread_sessions, 'session', None)
        if sess is None:
            sess = _make_worker_session(workers)
            thread_sessions.session = sess
            with sessions_lock:
                created_sessions.append(sess)
        return sess

    def _invoke(call):
        _wave_local.session = _get_session()
        _wave_local.cache_hits = box
        tok_exp = _force_expire.set(force_exp)
        tok_ref = _force_refresh.set(force_ref)
        try:
            return call()
        finally:
            _force_expire.reset(tok_exp)
            _force_refresh.reset(tok_ref)
            _wave_local.session = None
            _wave_local.cache_hits = None

    try:
        if size == 1:
            return [_invoke(jobs[0])]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_invoke, call) for call in jobs]
            return [future.result() for future in futures]
    finally:
        for sess in created_sessions:
            try:
                sess.close()
            except Exception:
                pass


def run_tracked_wave(calls):
    """Execute ``run_wave(calls)`` and return ``(results, used_network_bool)``."""
    box = []
    token = _cache_hits.set(box)
    try:
        results = run_wave(calls)
    finally:
        _cache_hits.reset(token)
    used_network = any(not hit for hit in box)
    return results, used_network
