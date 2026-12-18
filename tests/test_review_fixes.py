# -*- coding: utf-8 -*-
"""Unit tests for Track 2 runtime fixes (pagination, RAM bounds, 429 isolation, parser, auth retention)."""
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

import pandas as pd

from auth import store as auth_store
from inbound.cache import frame_store
from synergy_inbounder import communicator, http_wave, live_budget, publisher, runtime_cache
from synergy_inbounder.parser import Parser
from synergy_inbounder.settings import SYNERGY_EASL_ORGANIZATION_ID, SYNERGY_ORGANIZATION_ID


class _FakeResp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.url = 'https://example.test'
        self.from_cache = False

    def json(self):
        return self._payload


class DataCorePaginationTests(unittest.TestCase):
    def test_play_by_play_uses_limit_2000_and_follows_links_next(self):
        calls = []

        def fake_get_synergy(url, params=None, **kwargs):
            calls.append((url, params))
            if len(calls) == 1:
                return _FakeResp({
                    'data': [{'sequence': 1}, {'sequence': 2}],
                    'links': {'next': 'https://api.example/pbp?limit=1000&offset=2'},
                })
            return _FakeResp({'data': [{'sequence': 3}]})

        with patch.object(communicator.Communicator, 'get_synergy', side_effect=fake_get_synergy):
            payload = communicator.Communicator.get_game_play_by_play_synergy('org1', 'fix1', live=False)

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][1]['limit'], 2000)
        self.assertEqual(calls[1][0], 'https://api.example/pbp?limit=1000&offset=2')
        self.assertIsNone(calls[1][1])
        self.assertEqual([r['sequence'] for r in payload['data']], [1, 2, 3])

    def test_paged_rows_follows_links_next(self):
        calls = []

        def fake_get_synergy(url, params=None, **kwargs):
            calls.append((url, params))
            if len(calls) == 1:
                return _FakeResp({
                    'data': [{'id': 1}],
                    'links': {'next': '/next-page?offset=1&limit=300'},
                })
            return _FakeResp({'data': [{'id': 2}]})

        with patch.object(communicator.Communicator, 'get_synergy', side_effect=fake_get_synergy):
            rows = communicator.Communicator._paged_rows('org1', 'https://api.example/stats')

        self.assertEqual(len(calls), 2)
        self.assertEqual(rows, [{'id': 1}, {'id': 2}])

    def test_season_game_list_stays_at_limit_1000(self):
        calls = []

        def fake_get_synergy(url, params=None, **kwargs):
            calls.append(params)
            return _FakeResp({'data': []})

        with patch.object(communicator.Communicator, 'get_synergy', side_effect=fake_get_synergy):
            communicator.Communicator.get_season_game_list('org1', 'season')

        self.assertEqual(calls[0]['limit'], 1000)

    def test_a_short_page_at_the_server_limit_keeps_paging(self):
        calls = []

        def fake_get_synergy(url, params=None, **kwargs):
            calls.append((url, params))
            if len(calls) == 1:
                return _FakeResp({
                    'data': [{'sequence': 1}, {'sequence': 2}],
                    'meta': {'limit': 2},
                })
            return _FakeResp({'data': [{'sequence': 3}]})

        with patch.object(communicator.Communicator, 'get_synergy', side_effect=fake_get_synergy):
            payload = communicator.Communicator.get_game_play_by_play_synergy('org1', 'fix1', live=False)

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][1], {'limit': 2000, 'offset': 2})
        self.assertEqual([row['sequence'] for row in payload['data']], [1, 2, 3])


class FrameStoreAndWaveTests(unittest.TestCase):
    def setUp(self):
        frame_store.clear()

    def tearDown(self):
        frame_store.clear()

    def test_raw_pbp_lru_evicts_unpinned_confirmed_frames_but_preserves_open_and_home_pins(self):
        frame_store.pin_open('org1', 'open-1')
        frame_store.pin_home('org1', ['home-1'])
        frame_store.store('org1', 'open-1', status='CONFIRMED', playbyplay_df=pd.DataFrame([{'x': 1}]))
        frame_store.store('org1', 'home-1', status='CONFIRMED', playbyplay_df=pd.DataFrame([{'x': 2}]))

        total = frame_store.RAW_PBP_LRU_LIMIT + 10
        for idx in range(total):
            frame_store.store('org1', f'season-{idx}', status='CONFIRMED', playbyplay_df=pd.DataFrame([{'x': idx}]))

        self.assertIsNotNone(frame_store.peek('org1', 'open-1').playbyplay_df)
        self.assertIsNotNone(frame_store.peek('org1', 'home-1').playbyplay_df)
        # Oldest unpinned season frame had raw playbyplay_df evicted
        self.assertIsNone(frame_store.peek('org1', 'season-0').playbyplay_df)
        # Most recent season frame still retains raw playbyplay_df
        self.assertIsNotNone(frame_store.peek('org1', f'season-{total - 1}').playbyplay_df)

    def test_run_wave_isolates_sessions_across_worker_threads(self):
        seen = {}
        lock = threading.Lock()
        barrier = threading.Barrier(2)

        def job():
            sess = getattr(communicator._wave_local, 'session', None)
            barrier.wait(timeout=5)
            with lock:
                seen[threading.get_ident()] = id(sess)
            return id(sess)

        http_wave.run_wave([job, job])
        self.assertEqual(len(seen), 2)
        self.assertEqual(len(set(seen.values())), 2)


class LiveBudgetAndPublisherTests(unittest.TestCase):
    def test_summary_live_429_does_not_block_live_game_routes(self):
        budget = live_budget.LiveBudget()
        self.assertEqual(live_budget.live_route('https://x/fixtures/g1/summary/live'), 'summary')
        budget.note_429('org1', '60', now=100.0, route='summary')
        self.assertFalse(budget.try_spend('org1', 'summary', now=101.0))
        self.assertTrue(budget.try_spend('org1', 'pbp', now=101.0))
        self.assertEqual(budget.acquire('org1', 'g1', False, 30.0, 101.0), 'fetch')

    def test_game_pending_stops_fast_polling_after_failed_attempt(self):
        publisher.reset()
        old_autostart = publisher.autostart_enabled()
        publisher.set_autostart(False)
        try:
            publisher.register_game_builder(lambda *a, **k: (_ for _ in ()).throw(RuntimeError('404')))
            publisher.note_game('org1', 'bad-game', 'plg', now=10.0)
            self.assertTrue(publisher.game_pending('org1', 'bad-game'))
            publisher.run_once(now=10.0)
            self.assertFalse(publisher.game_pending('org1', 'bad-game'))
        finally:
            publisher.set_autostart(old_autostart)
            publisher.reset()


class ParserAndAuthRetentionTests(unittest.TestCase):
    def test_pbp_filters_soft_deleted_events(self):
        df = Parser._pbp_df_from_json({
            'data': [
                {'sequence': 1, 'eventType': '2pt', 'status': 'added'},
                {'sequence': 2, 'eventType': '2pt', 'status': 'deleted'},
                {'sequence': 3, 'eventType': '3pt', 'status': 'updated'},
            ],
        })
        self.assertEqual(list(df['sequence']), [1, 3])

    def test_merge_roster_marks_absent_players_dnp_when_stats_present(self):
        fixture = Parser._roster_from_fixture_json({
            'data': [
                {'personId': 'p1', 'entityId': 't1', 'starter': True, 'bib': '1'},
                {'personId': 'p2', 'entityId': 't1', 'starter': False, 'bib': '2'},
            ],
        })
        stats = Parser._roster_from_json({
            'data': [
                {'personId': 'p1', 'entityId': 't1', 'starter': True, 'participated': True, 'shirtNumber': '1'},
            ],
        })
        merged = {row['personId']: row for row in Parser._merge_roster(fixture, stats)}
        self.assertTrue(merged['p1']['participated'])
        self.assertFalse(merged['p2']['participated'])

    def test_cached_regulation_minutes_uses_org_fallback_when_uncached(self):
        runtime_cache.clear_catalog_cache()
        self.assertEqual(runtime_cache.cached_regulation_minutes(SYNERGY_ORGANIZATION_ID, 'missing'), 48)
        self.assertEqual(runtime_cache.cached_regulation_minutes(SYNERGY_EASL_ORGANIZATION_ID, 'missing'), 40)

    def test_login_events_retention_prunes_oldest_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = auth_store.Store(os.path.join(tmp, 'auth.db'), bootstrap={'admin@example.com'})
            st.init()
            with patch.object(auth_store, 'MAX_LOGIN_EVENTS', 3):
                for idx in range(5):
                    st.record_login(f'u{idx}@example.com', 'denied')
            rows = st.list_logins(limit=10)
            self.assertEqual(len(rows), 3)
            self.assertEqual([r['email'] for r in rows], ['u4@example.com', 'u3@example.com', 'u2@example.com'])


if __name__ == '__main__':
    unittest.main()
