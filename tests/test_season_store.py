# -*- coding: utf-8 -*-
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from domain.shot_zones import _add_totals, _blank_totals, fixture_shot_summary
from inbound.cache import season_store
from synergy_inbounder.settings import (
    EASL_SEASON_ID,
    SYNERGY_EASL_ORGANIZATION_ID,
    SYNERGY_ORGANIZATION_ID,
    SYNERGY_SEASON_ID,
    SYNERGY_SEASONS,
    is_latest_season,
    season_cache_db_path,
)


class SeasonStoreContractTests(unittest.TestCase):
    def test_static_sqlite_322_safety_check(self):
        source = Path('inbound/cache/season_store.py').read_text(encoding='utf-8')
        upper = source.upper()
        # Strip docstrings/comments before checking SQL clauses.
        code_lines = [
            line for line in upper.splitlines()
            if not line.strip().startswith('#') and 'NO UPSERT' not in line and 'NO ``RETURNING``' not in line
        ]
        code = '\n'.join(code_lines)
        self.assertNotIn('ON CONFLICT', code)
        self.assertNotIn('DO UPDATE', code)
        self.assertNotIn('DROP COLUMN', code)
        self.assertNotIn(' RETURNING ', code)
        self.assertIn('INSERT OR REPLACE', code)
        self.assertIn('BEGIN IMMEDIATE', code)

    def test_db_path_resolution_isolated_from_auth_db(self):
        with patch.dict(os.environ, {'SEASON_CACHE_DB_PATH': '/tmp/custom_season.db'}, clear=False):
            self.assertEqual(season_cache_db_path(), '/tmp/custom_season.db')
        with patch.dict(os.environ, {'SEASON_CACHE_DB_PATH': '', 'FLY_APP_NAME': 'splashboard'}, clear=False):
            self.assertEqual(season_cache_db_path(), '/data/season_cache.db')
            self.assertNotEqual(season_cache_db_path(), '/data/auth.db')
        with patch.dict(os.environ, {'SEASON_CACHE_DB_PATH': '', 'FLY_APP_NAME': ''}, clear=False):
            resolved = season_cache_db_path()
            self.assertTrue(resolved.endswith(os.path.join('.cache', 'season_cache.db')))
        self.assertTrue(is_latest_season(SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID))
        self.assertTrue(is_latest_season(SYNERGY_EASL_ORGANIZATION_ID, EASL_SEASON_ID))
        self.assertFalse(is_latest_season(SYNERGY_ORGANIZATION_ID, dict(SYNERGY_SEASONS)['2025-26']))

    def test_all_four_summary_codecs_and_nan_safe_dataframes_roundtrip(self):
        pbp_summary = {
            'by_period': {
                None: {'poss': {'t1': 72, 't2': 70}, 'leaves': {'t1': {'SCP2M': 3}, 't2': {'FBP3M': 1}}},
                (1,): {'poss': {'t1': 18, 't2': 17}, 'leaves': {'t1': {'SCP2M': 1}}},
                (1, 2): {'poss': {'t1': 36, 't2': 35}, 'leaves': {'t1': {'SCP2M': 2}}},
                (3, 4): {'poss': {'t1': 36, 't2': 35}, 'leaves': {'t2': {'FBP3M': 1}}},
                (5,): {'poss': {'t1': 8, 't2': 8}, 'leaves': {}},
            },
        }
        decoded_pbp = season_store.decode_pbp_summary(
            season_store.encode_pbp_summary(pbp_summary),
        )
        self.assertEqual(decoded_pbp, pbp_summary)
        self.assertIn(None, decoded_pbp['by_period'])
        self.assertIn((1, 2), decoded_pbp['by_period'])
        self.assertIn((5,), decoded_pbp['by_period'])

        ids_a = ('p1', 'p2', 'p3', 'p4', 'p5')
        ids_b = ('q1', 'q2', 'q3', 'q4', 'q5')
        lineup_summary = {
            'fives': {
                't1': {
                    ids_a: {
                        'ids': ids_a,
                        'duration': 312.5,
                        'own': {'PTS': 12, 'POSS': 10},
                        'opp': {'PTS': 8, 'POSS': 9},
                    },
                },
            },
            'pairs': [
                {
                    'home_team': 't1',
                    'away_team': 't2',
                    'home': ids_a,
                    'away': ids_b,
                    'duration': 180.0,
                    'home_stats': {'PTS': 6, 'POSS': 5},
                    'away_stats': {'PTS': 4, 'POSS': 5},
                },
            ],
        }
        decoded_lineup = season_store.decode_lineup_summary(
            season_store.encode_lineup_summary(lineup_summary),
        )
        self.assertEqual(decoded_lineup, lineup_summary)
        self.assertIn(ids_a, decoded_lineup['fives']['t1'])
        self.assertIsInstance(decoded_lineup['fives']['t1'][ids_a]['ids'], tuple)
        self.assertIsInstance(decoded_lineup['pairs'][0]['home'], tuple)
        self.assertIsInstance(decoded_lineup['pairs'][0]['away'], tuple)

        shot_summary = fixture_shot_summary(
            [
                {'entityId': 't1', 'eventType': '2pt', 'periodId': 1, 'success': True, 'x': 92, 'y': 50},
                {'entityId': 't1', 'eventType': '3pt', 'periodId': 2, 'success': False, 'x': 70, 'y': 10},
            ],
            fixture_id='g1',
        )
        decoded_shot = season_store.decode_shot_summary(
            season_store.encode_shot_summary(shot_summary),
        )
        self.assertEqual(decoded_shot, shot_summary)
        # Verify integer period_id & 1..13 area keys work directly with domain.shot_zones._add_totals
        acc = _blank_totals()
        for pid, entry in decoded_shot['by_team']['t1'].items():
            self.assertIsInstance(pid, int)
            _add_totals(acc, entry['totals'])
        self.assertEqual(sum(v['attempts'] for v in acc.values()), 2)

        rot_summary = {
            'payload': {'periods': [{'id': 1, 'seconds': 720}], 'teams': [{'team_id': 't1', 'players': []}]},
            'starters': {'t1': ['p1', 'p2', 'p3', 'p4', 'p5']},
            'official_tried': False,
        }
        self.assertEqual(
            season_store.decode_rotation_summary(season_store.encode_rotation_summary(rot_summary)),
            rot_summary,
        )

        df = pd.DataFrame([
            {'fixtureId': 'g1', 'entityId': 't1', 'points': 95, 'note': np.nan},
            {'fixtureId': 'g1', 'entityId': 't2', 'points': np.nan, 'note': 'ok'},
        ])
        decoded_df = season_store.decode_dataframe(season_store.encode_dataframe(df))
        self.assertEqual(list(decoded_df.columns), list(df.columns))
        self.assertEqual(len(decoded_df), 2)
        self.assertEqual(decoded_df.iloc[0]['points'], 95)
        self.assertTrue(pd.isna(decoded_df.iloc[1]['points']))
        self.assertTrue(pd.isna(decoded_df.iloc[0]['note']))

    def test_wal_user_version_corruption_recovery_and_rollover_pruning(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, 'season_cache.db')
            old_season = dict(SYNERGY_SEASONS)['2025-26']

            # Save latest + old season rows
            for sid in (SYNERGY_SEASON_ID, old_season):
                season_store.save_season_delta(
                    SYNERGY_ORGANIZATION_ID,
                    sid,
                    meta={
                        'data_version': 3,
                        'synced_at_epoch': 1700000000.0,
                        'stamp': 'Last Update: test',
                        'content_hash': 'hash-' + sid,
                        'schedule': [{'fixtureId': 'g1', 'status': 'CONFIRMED'}],
                        'id_table': {'t1': 'Braves'},
                        'totals': pd.DataFrame([{'fixtureId': 'g1', 'entityId': 't1', 'points': 90}]),
                        'periods': pd.DataFrame([{'fixtureId': 'g1', 'entityId': 't1', 'periodId': 1, 'points': 22}]),
                        'shirts': {'t1': {'p1': '7'}},
                    },
                    fixture_rows=[{
                        'fixture_id': 'g1',
                        'status': 'CONFIRMED',
                        'pbp_state': 'ok',
                        'updated_at_epoch': 1700000000.0,
                        'pbp_summary': {'by_period': {None: {'poss': {'t1': 70}, 'leaves': {}}}},
                        'shot_summary': None,
                        'rotation_summary': None,
                        'lineup_summary': None,
                        'facts': [{'personId': 'p1', 'entityId': 't1', 'shirtNumber': '7'}],
                        'starters': {'t1': ['p1']},
                    }],
                    db_path=db_path,
                )

            # Verify WAL + user_version=1
            conn = sqlite3.connect(db_path)
            try:
                mode = conn.execute('PRAGMA journal_mode').fetchone()[0]
                ver = conn.execute('PRAGMA user_version').fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(str(mode).lower(), 'wal')
            self.assertEqual(ver, season_store.SCHEMA_VERSION)

            # Rollover pruning deletes 2025-26 and retains 2026-27
            pruned = season_store.prune_non_latest(db_path=db_path)
            self.assertEqual(pruned, 1)
            self.assertIsNone(season_store.load_season(SYNERGY_ORGANIZATION_ID, old_season, db_path=db_path))
            loaded = season_store.load_season(SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID, db_path=db_path)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded['data_version'], 3)
            self.assertEqual(loaded['fixtures']['g1']['pbp_state'], 'ok')

            # Bump user_version -> unlink & recreate cleanly
            conn = sqlite3.connect(db_path)
            try:
                conn.execute('PRAGMA user_version = 99')
                conn.commit()
            finally:
                conn.close()
            self.assertIsNone(season_store.load_season(SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID, db_path=db_path))

            # Corrupt DB bytes -> recovers cleanly without crashing
            with open(db_path, 'wb') as fh:
                fh.write(b'not-a-sqlite-database-at-all')
            self.assertIsNone(season_store.load_season(SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID, db_path=db_path))
            season_store.save_season_delta(
                SYNERGY_ORGANIZATION_ID,
                SYNERGY_SEASON_ID,
                meta={
                    'data_version': 1,
                    'synced_at_epoch': 1700000100.0,
                    'stamp': 'Last Update: recovered',
                    'content_hash': 'ok',
                    'schedule': [],
                    'id_table': {},
                    'totals': pd.DataFrame(),
                    'periods': pd.DataFrame(),
                    'shirts': {},
                },
                db_path=db_path,
            )
            reloaded = season_store.load_season(SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID, db_path=db_path)
            self.assertEqual(reloaded['stamp'], 'Last Update: recovered')


if __name__ == '__main__':
    unittest.main()
