# -*- coding: utf-8 -*-
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import pandas as pd

from inbound.cache import catalog_cache, frame_store, season_store
from inbound.cache.wall_clock import elapsed_since
from synergy_inbounder.communicator import SynergyAuthError, _force_refresh
from synergy_inbounder.runtime_cache import clear_runtime_caches
from synergy_inbounder.settings import (
    SYNERGY_ORGANIZATION_ID,
    SYNERGY_SEASON_ID,
    SYNERGY_SEASONS,
)
from synergy_reporter import latest_season_sync, team_rotation, team_season


def _sample_pbp_payload(home='t1', away='t2'):
    return {
        'data': [
            {
                'periodId': 1, 'clock': 'PT12M00S', 'eventType': '2pt', 'subType': '',
                'success': True, 'entityId': home, 'personId': f'p{i}',
                'x': 92, 'y': 50, 'scores': {home: 2 * i, away: 0},
            }
            for i in range(1, 6)
        ] + [
            {
                'periodId': 1, 'clock': 'PT11M30S', 'eventType': '2pt', 'subType': '',
                'success': True, 'entityId': away, 'personId': f'q{i}',
                'x': 8, 'y': 50, 'scores': {home: 10, away: 2 * i},
            }
            for i in range(1, 6)
        ] + [
            {
                'periodId': 1, 'clock': 'PT00M00S', 'eventType': 'period', 'subType': 'end',
                'entityId': home, 'scores': {home: 10, away: 10},
            },
        ],
    }


def _roster_payload(home='t1', away='t2'):
    return {
        'data': [
            {'personId': f'p{i}', 'entityId': home, 'bib': str(i), 'starter': True}
            for i in range(1, 6)
        ] + [
            {'personId': f'q{i}', 'entityId': away, 'bib': str(10 + i), 'starter': True}
            for i in range(1, 6)
        ],
    }


def _schedule_df(rows):
    return pd.DataFrame(rows)


class LatestSeasonSyncTests(unittest.TestCase):
    def setUp(self):
        clear_runtime_caches()
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, 'season_cache.db')

    def tearDown(self):
        clear_runtime_caches()
        self._tmp.cleanup()

    def _base_patches(
        self,
        schedule_rows,
        pbp_fn=None,
        totals_rows=None,
        periods_rows=None,
        id_table=None,
        roster_fn=None,
        stats_fn=None,
    ):
        return (
            patch.object(
                team_season.Parser, 'parse_season_game_list_df',
                side_effect=lambda _org, _sid: _schedule_df(schedule_rows),
            ),
            patch.object(
                team_season.Parser, 'parse_id_tables',
                side_effect=lambda _org: dict(id_table or {'t1': 'Braves', 't2': 'Kings', 'v1': 'Arena'}),
            ),
            patch.object(
                team_season, 'Communicator_totals',
                side_effect=lambda _org, _sid: list(totals_rows or [
                    {'fixtureId': r['fixtureId'], 'entityId': 't1', 'statistics': {'points': 90, 'minutes': 'PT240M00S'}}
                    for r in schedule_rows
                ]),
            ),
            patch.object(
                team_season, 'Communicator_periods',
                side_effect=lambda _org, _sid: list(periods_rows or [
                    {'fixtureId': r['fixtureId'], 'entityId': 't1', 'periodId': 1, 'statistics': {'points': 24, 'minutes': 'PT60M00S'}}
                    for r in schedule_rows
                ]),
            ),
            patch.object(
                team_season, 'Communicator_pbp',
                side_effect=pbp_fn or (lambda _org, _fid, _st: _sample_pbp_payload()),
            ),
            patch.object(
                team_rotation, 'default_fetch_roster',
                side_effect=roster_fn or (lambda _org, _fid, _st: _roster_payload()),
            ),
            patch.object(
                team_rotation, 'default_fetch_player_rows',
                side_effect=stats_fn or (lambda _org, _fid, _st: []),
            ),
        )

    def test_negative_ntp_skew_clamps_elapsed_since(self):
        self.assertEqual(elapsed_since(2000.0, now=1995.0), 0.0)
        self.assertEqual(elapsed_since(2000.0, now=2010.5), 10.5)

    def test_eight_threads_coalesce_via_singleflight_and_finished_summaries_survive_pbp_drop(self):
        rows = [
            {
                'fixtureId': 'g-fin', 'status': 'FINISHED', 'fixtureType': 'REGULAR',
                'teamIdHome': 't1', 'teamIdAway': 't2', 'venueId': 'v1',
                'startTimeLocal': '2026-11-01T19:00:00',
            },
        ]
        pbp_calls = []

        def _pbp(_org, fid, _st):
            time.sleep(0.05)
            pbp_calls.append(fid)
            return _sample_pbp_payload()

        patches = self._base_patches(rows, pbp_fn=_pbp)
        results = []
        errors = []
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            def _worker():
                try:
                    results.append(
                        latest_season_sync.ensure_latest_season_synced(
                            SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                            now_fn=lambda: 1700000000.0,
                            db_path=self.db_path,
                        )
                    )
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=_worker) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 8)
        self.assertEqual(pbp_calls, ['g-fin'])
        # Raw PBP was never retained in frame_store, yet ALL 4 summaries are visible for FINISHED
        self.assertIsNone(frame_store.peek(SYNERGY_ORGANIZATION_ID, 'g-fin'))
        self.assertIsNotNone(frame_store.get_pbp_summary(SYNERGY_ORGANIZATION_ID, 'g-fin'))
        self.assertIsNotNone(frame_store.get_shot_summary(SYNERGY_ORGANIZATION_ID, 'g-fin'))
        self.assertIsNotNone(frame_store.get_rotation_summary(SYNERGY_ORGANIZATION_ID, 'g-fin'))
        self.assertIsNotNone(frame_store.get_lineup_summary(SYNERGY_ORGANIZATION_ID, 'g-fin'))

    def test_ttl_4h_sqlite_cold_hydrate_content_hash_and_empty_confirmed_skip(self):
        rows = [
            {
                'fixtureId': 'g-ok', 'status': 'CONFIRMED', 'fixtureType': 'REGULAR',
                'teamIdHome': 't1', 'teamIdAway': 't2', 'venueId': 'v1',
                'startTimeLocal': '2026-11-01T19:00:00',
            },
            {
                'fixtureId': 'g-empty', 'status': 'CONFIRMED', 'fixtureType': 'REGULAR',
                'teamIdHome': 't1', 'teamIdAway': 't2', 'venueId': 'v1',
                'startTimeLocal': '2026-11-02T19:00:00',
            },
        ]
        pbp_calls = []

        def _pbp(_org, fid, _st):
            pbp_calls.append(fid)
            return {'data': []} if fid == 'g-empty' else _sample_pbp_payload()

        clock = {'now': 1700000000.0}
        patches = self._base_patches(rows, pbp_fn=_pbp)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            snap1 = latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(snap1.data_version, 1)
            self.assertEqual(snap1.fixtures_meta['g-empty']['pbp_state'], 'empty_confirmed')
            self.assertCountEqual(pbp_calls, ['g-ok', 'g-empty'])

            # Simulate cold boot (RAM cleared) inside the snapshot TTL -> hydrates from SQLite, 0 PBP calls
            frame_store.clear()
            clock['now'] += 60.0
            snap_cold = latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(snap_cold.data_version, 1)
            self.assertEqual(len(pbp_calls), 2)

            # Advance past 4h -> routine sync skips both CONFIRMED ok and empty_confirmed; version stable
            clock['now'] += latest_season_sync.LATEST_SEASON_TTL_SECONDS + 10.0
            snap_stale = latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(snap_stale.data_version, 1)
            self.assertEqual(len(pbp_calls), 2)

            # force=True bypasses 30s caches & re-checks empty_confirmed
            force_flags = []
            orig_sched = team_season.Parser.parse_season_game_list_df

            def _check_force(org, sid):
                force_flags.append(bool(_force_refresh.get()))
                return orig_sched(org, sid)

            with patch.object(team_season.Parser, 'parse_season_game_list_df', side_effect=_check_force), \
                    patch.object(catalog_cache, 'invalidate_season_df', wraps=catalog_cache.invalidate_season_df) as inv:
                latest_season_sync.ensure_latest_season_synced(
                    SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                    force=True, now_fn=lambda: clock['now'], db_path=self.db_path,
                )
            self.assertEqual(force_flags, [True])
            self.assertEqual(inv.call_count, 1)
            self.assertIn('g-empty', pbp_calls[2:])
            self.assertNotIn('g-ok', pbp_calls[2:])

    def test_chunked_24_backfill_commits_per_chunk(self):
        rows = [
            {
                'fixtureId': f'g-{i:02d}', 'status': 'CONFIRMED', 'fixtureType': 'REGULAR',
                'teamIdHome': 't1', 'teamIdAway': 't2', 'venueId': 'v1',
                'startTimeLocal': f'2026-11-{(i % 28) + 1:02d}T19:00:00',
            }
            for i in range(26)
        ]
        patches = self._base_patches(rows)
        chunk_sizes = []
        orig_save = season_store.save_season_delta

        def _spy_save(*args, **kwargs):
            if kwargs.get('fixture_rows'):
                chunk_sizes.append(len(kwargs['fixture_rows']))
            return orig_save(*args, **kwargs)

        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], \
                patch.object(season_store, 'save_season_delta', side_effect=_spy_save):
            snap = latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: 1700000000.0, db_path=self.db_path,
            )
        self.assertEqual(chunk_sizes, [24, 2])
        self.assertEqual(len(snap.pbp_summaries), 26)

    def test_non_auth_failure_serves_cached_with_60s_cooldown_and_auth_fails_closed(self):
        rows = [{
            'fixtureId': 'g1', 'status': 'CONFIRMED', 'fixtureType': 'REGULAR',
            'teamIdHome': 't1', 'teamIdAway': 't2', 'venueId': 'v1',
            'startTimeLocal': '2026-11-01T19:00:00',
        }]
        clock = {'now': 1700000000.0}
        patches = self._base_patches(rows)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )

        # Past the snapshot TTL, upstream raises transient 503 -> cached snapshot + 60s cooldown.
        # Keep the other head calls faked so this test does not reach Synergy.
        clock['now'] += latest_season_sync.LATEST_SEASON_TTL_SECONDS + 5.0
        attempts = []

        def _boom(_org, _sid):
            attempts.append(1)
            raise RuntimeError('upstream 503')

        quiet = self._base_patches(rows)
        with quiet[1], quiet[2], quiet[3], quiet[4], quiet[5], quiet[6], \
                patch.object(team_season.Parser, 'parse_season_game_list_df', side_effect=_boom):
            warned = latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertIn('Could not refresh from Synergy. Showing cached data from ', warned.sync_warning)
            self.assertIn('UTC+8.', warned.sync_warning)
            self.assertEqual(len(attempts), 1)

            # 30s later (inside 60s cooldown): does not re-hit Synergy
            clock['now'] += 30.0
            again = latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(len(attempts), 1)
            self.assertTrue(again.sync_warning)

            # force=True bypasses the 60s cooldown
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                force=True, now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(len(attempts), 2)

        # SynergyAuthError ALWAYS fails closed even with persisted snapshot.
        # Keep the other head calls faked so a parallel wave cannot reach Synergy.
        quiet_auth = self._base_patches(rows)
        with quiet_auth[1], quiet_auth[2], quiet_auth[3], quiet_auth[4], quiet_auth[5], quiet_auth[6], \
                patch.object(
                    team_season.Parser, 'parse_season_game_list_df',
                    side_effect=SynergyAuthError('401'),
                ):
            with self.assertRaises(SynergyAuthError):
                latest_season_sync.ensure_latest_season_synced(
                    SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                    force=True, now_fn=lambda: clock['now'], db_path=self.db_path,
                )

    def test_historical_season_does_not_evict_latest_snapshot_or_latest_on_off_scopes(self):
        rows = [{
            'fixtureId': 'g-latest', 'status': 'CONFIRMED', 'fixtureType': 'REGULAR',
            'teamIdHome': 't1', 'teamIdAway': 't2', 'venueId': 'v1',
            'startTimeLocal': '2026-11-01T19:00:00',
        }]
        patches = self._base_patches(rows)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            snap = latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: 1700000000.0, db_path=self.db_path,
            )

        latest_scope_key = (SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID, 'REGULAR', 't1', 'all', 'all', 'all')
        frame_store.set_on_off_scope(latest_scope_key, snap.stamp, {'ok': True}, version=snap.data_version)

        # Historical season pin_season & piece invalidation must NOT drop latest snapshot or 2026-27 scopes
        hist_season = dict(SYNERGY_SEASONS)['2025-26']
        frame_store.store_season_bundle(SYNERGY_ORGANIZATION_ID, hist_season, {
            'schedule': [{'fixtureId': 'g-hist', 'status': 'CONFIRMED'}],
            'id_table': {},
        })
        frame_store.invalidate_piece(SYNERGY_ORGANIZATION_ID, 'g-hist', 'playbyplay_df')

        self.assertIsNotNone(frame_store.get_latest_snapshot(SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID))
        self.assertIsNotNone(frame_store.get_pbp_summary(SYNERGY_ORGANIZATION_ID, 'g-latest'))
        self.assertIsNotNone(
            frame_store.get_on_off_scope(latest_scope_key, expected_version=snap.data_version),
        )

    def _one_game(self, fixture_id='g1', status='CONFIRMED'):
        return {
            'fixtureId': fixture_id, 'status': status, 'fixtureType': 'REGULAR',
            'teamIdHome': 't1', 'teamIdAway': 't2', 'venueId': 'v1',
            'startTimeLocal': '2026-11-01T19:00:00',
        }

    def test_matching_confirmed_ok_is_not_redownloaded(self):
        rows = [self._one_game('g-ok')]
        calls = []

        def _pbp(_org, fid, _st):
            calls.append(fid)
            return _sample_pbp_payload()

        clock = {'now': 1700000000.0}
        patches = self._base_patches(rows, pbp_fn=_pbp)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            clock['now'] += latest_season_sync.LATEST_SEASON_TTL_SECONDS + 5.0
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                force=True, now_fn=lambda: clock['now'], db_path=self.db_path,
            )
        self.assertEqual(calls, ['g-ok'])

    def test_statistics_change_downloads_only_that_fixture(self):
        rows = [self._one_game('g-a'), self._one_game('g-b')]
        rows[1]['startTimeLocal'] = '2026-11-02T19:00:00'
        totals = [
            {'fixtureId': 'g-a', 'entityId': 't1', 'statistics': {'points': 90}},
            {'fixtureId': 'g-b', 'entityId': 't1', 'note': 'sibling', 'statistics': {'points': 80}},
        ]
        periods = [
            {'fixtureId': 'g-a', 'entityId': 't1', 'periodId': 1, 'statistics': {'points': 20}},
            {'fixtureId': 'g-b', 'entityId': 't1', 'periodId': 1, 'statistics': {'points': 20}},
        ]
        calls = []

        def _pbp(_org, fid, _st):
            calls.append(fid)
            return _sample_pbp_payload()

        clock = {'now': 1700000000.0}
        patches = self._base_patches(rows, pbp_fn=_pbp, totals_rows=totals, periods_rows=periods)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertCountEqual(calls, ['g-a', 'g-b'])
            totals[0]['statistics'] = {'points': 91}
            clock['now'] += latest_season_sync.LATEST_SEASON_TTL_SECONDS + 5.0
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(calls, ['g-a', 'g-b', 'g-a'])
            periods[1]['statistics'] = {'points': 21}
            clock['now'] += latest_season_sync.LATEST_SEASON_TTL_SECONDS + 5.0
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(calls, ['g-a', 'g-b', 'g-a', 'g-b'])
            totals[1]['note'] = 'changed sibling'
            clock['now'] += latest_season_sync.LATEST_SEASON_TTL_SECONDS + 5.0
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(calls, ['g-a', 'g-b', 'g-a', 'g-b'])

    def test_finished_to_confirmed_downloads_and_unchanged_finished_does_not(self):
        rows = [self._one_game('g-fin', status='FINISHED')]
        calls = []

        def _pbp(_org, fid, _st):
            calls.append((fid, _st))
            return _sample_pbp_payload()

        clock = {'now': 1700000000.0}
        patches = self._base_patches(rows, pbp_fn=_pbp)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            clock['now'] += latest_season_sync.LATEST_SEASON_TTL_SECONDS + 5.0
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(len(calls), 1)
            rows[0]['status'] = 'CONFIRMED'
            clock['now'] += latest_season_sync.LATEST_SEASON_TTL_SECONDS + 5.0
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[-1][1], 'CONFIRMED')

    def test_empty_confirmed_retries_on_force_or_digest_change_only(self):
        rows = [self._one_game('g-empty')]
        calls = []

        def _pbp(_org, fid, _st):
            calls.append(fid)
            return {'data': []}

        totals = [{'fixtureId': 'g-empty', 'entityId': 't1', 'statistics': {'points': 0}}]
        clock = {'now': 1700000000.0}
        patches = self._base_patches(rows, pbp_fn=_pbp, totals_rows=totals)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            snap = latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(snap.fixtures_meta['g-empty']['pbp_state'], 'empty_confirmed')
            clock['now'] += latest_season_sync.LATEST_SEASON_TTL_SECONDS + 5.0
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(len(calls), 1)
            totals[0]['statistics'] = {'points': 1}
            clock['now'] += latest_season_sync.LATEST_SEASON_TTL_SECONDS + 5.0
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(len(calls), 2)
            clock['now'] += latest_season_sync.LATEST_SEASON_TTL_SECONDS + 5.0
            latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                force=True, now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(len(calls), 3)

    def test_pbp_failure_stays_not_ok_and_retries_next_stale_open(self):
        rows = [self._one_game('g-bad'), self._one_game('g-ok')]
        rows[1]['startTimeLocal'] = '2026-11-02T19:00:00'
        mode = {'fail': True}
        calls = []

        def _pbp(_org, fid, _st):
            calls.append(fid)
            if fid == 'g-bad' and mode['fail']:
                raise RuntimeError('pbp down')
            return _sample_pbp_payload()

        clock = {'now': 1700000000.0}
        patches = self._base_patches(rows, pbp_fn=_pbp)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            snap = latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(snap.fixtures_meta['g-bad']['pbp_state'], 'failed')
            self.assertEqual(snap.fixtures_meta['g-ok']['pbp_state'], 'ok')
            self.assertEqual(snap.synced_at_epoch, clock['now'])
            self.assertTrue(snap.stamp)
            mode['fail'] = False
            clock['now'] += latest_season_sync.LATEST_SEASON_TTL_SECONDS + 5.0
            again = latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: clock['now'], db_path=self.db_path,
            )
            self.assertEqual(again.fixtures_meta['g-bad']['pbp_state'], 'ok')
            self.assertEqual(again.synced_at_epoch, clock['now'])
            self.assertIn('g-bad', calls)
            self.assertEqual(calls.count('g-ok'), 1)

    def test_missing_snapshot_reraises_without_cooldown(self):
        rows = [self._one_game()]
        patches = self._base_patches(rows)
        with patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], \
                patch.object(team_season.Parser, 'parse_season_game_list_df', side_effect=RuntimeError('down')):
            with self.assertRaises(RuntimeError):
                latest_season_sync.ensure_latest_season_synced(
                    SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                    now_fn=lambda: 1700000000.0, db_path=self.db_path,
                )
        self.assertEqual(latest_season_sync._sync_retry_after, {})

    def test_round_trip_blob_with_null_and_float_selects_no_download(self):
        rows = [self._one_game('g-rt')]
        totals = [{
            'fixtureId': 'g-rt', 'entityId': 't1', 'updatedAt': 'noon',
            'statistics': {'points': 90.0, 'assists': None, 'minutes': 'PT240M00S'},
        }, {
            'fixtureId': 'g-rt', 'entityId': 't2',
            'statistics': {'points': 80, 'rebounds': 30},
        }]
        periods = [
            {'fixtureId': 'g-rt', 'entityId': 't1', 'periodId': 1, 'statistics': {'points': 20}},
            {'fixtureId': 'g-rt', 'entityId': 't1', 'periodId': 2, 'statistics': {'points': None}},
            {'fixtureId': 'g-rt', 'entityId': 't2', 'periodId': 1, 'statistics': {'points': 22}},
            {'fixtureId': 'g-rt', 'entityId': 't2', 'periodId': 2, 'statistics': {'points': 18}},
        ]
        calls = []
        patches = self._base_patches(
            rows, pbp_fn=lambda _o, fid, _s: calls.append(fid) or _sample_pbp_payload(),
            totals_rows=totals, periods_rows=periods,
        )
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            snap = latest_season_sync.ensure_latest_season_synced(
                SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                now_fn=lambda: 1700000000.0, db_path=self.db_path,
            )
            totals_frame = season_store.decode_dataframe(
                season_store.encode_dataframe(snap.bundle['totals']),
            )
            periods_frame = season_store.decode_dataframe(
                season_store.encode_dataframe(snap.bundle['periods']),
            )
            self.assertEqual(
                latest_season_sync._digest_from_raw('g-rt', totals, periods),
                latest_season_sync._digest_from_frames(
                    'g-rt', totals_frame, periods_frame, totals, periods,
                ),
            )
            self.assertEqual(len(calls), 1)

    def test_force_waiter_does_not_adopt_member_sync(self):
        from synergy_inbounder.communicator import _force_expire, fixture_body_expire
        from synergy_inbounder.live_budget import LONG_CACHE_SECONDS, SHORT_CACHE_SECONDS

        rows = [self._one_game('g-force', status='CONFIRMED')]
        started = threading.Event()
        release = threading.Event()
        force_ready = threading.Event()
        schedule_seen = []
        pbp_seen = []

        def _schedule(_org, _sid):
            schedule_seen.append((bool(_force_refresh.get()), _force_expire.get()))
            if not release.is_set():
                started.set()
                release.wait(2)
            return _schedule_df(rows)

        def _pbp(_org, _fid, _st):
            pbp_seen.append((bool(_force_refresh.get()), _force_expire.get()))
            return {'data': []}

        patches = self._base_patches(rows, pbp_fn=_pbp)
        clock = {'now': 1700000000.0}
        holder = {}
        errors = []
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], \
                patch.object(team_season.Parser, 'parse_season_game_list_df', side_effect=_schedule):
            def _member():
                try:
                    holder['member'] = latest_season_sync.ensure_latest_season_synced(
                        SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                        now_fn=lambda: clock['now'], db_path=self.db_path,
                    )
                except Exception as exc:
                    errors.append(exc)

            def _force():
                force_ready.set()
                try:
                    holder['forced'] = latest_season_sync.ensure_latest_season_synced(
                        SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID,
                        force=True, now_fn=lambda: clock['now'], db_path=self.db_path,
                    )
                except Exception as exc:
                    errors.append(exc)

            member = threading.Thread(target=_member)
            member.start()
            self.assertTrue(started.wait(2))
            forced = threading.Thread(target=_force)
            forced.start()
            self.assertTrue(force_ready.wait(2))
            time.sleep(0.05)
            release.set()
            member.join(5)
            forced.join(5)
        self.assertEqual(errors, [])
        self.assertFalse(member.is_alive())
        self.assertFalse(forced.is_alive())
        self.assertIsNot(holder['member'], holder['forced'])
        self.assertEqual(holder['member'].fixtures_meta['g-force']['pbp_state'], 'empty_confirmed')
        self.assertEqual(holder['forced'].fixtures_meta['g-force']['pbp_state'], 'empty_confirmed')
        self.assertEqual(schedule_seen[0], (False, None))
        self.assertEqual(schedule_seen[-1], (True, SHORT_CACHE_SECONDS))
        self.assertEqual(len(pbp_seen), 2)
        self.assertEqual(pbp_seen, [(True, None), (True, None)])
        self.assertIsNone(fixture_body_expire('FINISHED', False))
        self.assertEqual(fixture_body_expire('CONFIRMED', False), LONG_CACHE_SECONDS)


if __name__ == '__main__':
    unittest.main()
