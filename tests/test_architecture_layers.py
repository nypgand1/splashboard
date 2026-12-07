# -*- coding: utf-8 -*-
import threading
import unittest

import pandas as pd

from domain.clocks import clock_sort_seconds, clock_to_seconds, minutes_to_mmss, sum_clocks
from domain.ids import player_sort_key, same_id, shirt_label, shirt_sort_key
from domain.periods import (
    build_period_chips,
    chip_spec,
    is_overtime_period,
    known_period_ids,
    period_id_value,
    period_label,
    resolve_period_ids,
)
from domain.rates import (
    efg_pct_display,
    flag_split_counts,
    lineup_ppp_display,
    recompute_rates,
    shot_made,
    shot_pct_display,
    sum_fields,
    three_decimal_rate,
    true_shooting,
)
from domain.schedule_filters import (
    LEAGUE_EASL,
    LEAGUE_PLG,
    choose_game_type,
    default_season_id,
    fixture_type_options,
    plain_fixture_type,
)
from inbound.cache.catalog_cache import clear_catalog_cache
from inbound.cache.frame_store import (
    LINEUP_SUMMARY_LRU_LIMIT,
    ON_OFF_SCOPE_LRU_LIMIT,
    PIN_OPEN_LIMIT,
    FixtureFrame,
    clear_bundles,
    clear_frames,
    clear_rotation_cache,
    get_bundle,
    get_frame,
    get_lineup_summary,
    get_on_off_scope,
    invalidate_piece,
    mark_stale,
    open_pinned_keys,
    pin_season,
    put_bundle,
    put_frame,
    put_rotation_facts,
    rotation_facts,
    set_lineup_summary,
    set_on_off_scope,
    store,
)
from inbound.cache.live_cache import clear_runtime_caches
from inbound.cache.singleflight import SingleflightGroup
from ui.components import last_update_line, sized_select, to_jsonable
from ui.tables.stat_cards import card_header_rows, card_segments, edge_columns
from ui.tokens import BRAND_PRIMARY, HOME_DOT, HOME_STRIPE, MANTINE_THEME, WINNER_STYLE


class SingleflightTests(unittest.TestCase):
    def test_concurrent_callers_share_one_execution(self):
        group = SingleflightGroup()
        barrier = threading.Event()
        release = threading.Event()
        calls = []

        def work():
            calls.append(1)
            barrier.set()
            release.wait(timeout=2.0)
            return 'shared-result'

        results = [None, None]

        def caller(idx):
            results[idx] = group.do('k1', work)

        t0 = threading.Thread(target=caller, args=(0,))
        t1 = threading.Thread(target=caller, args=(1,))
        t0.start()
        barrier.wait(timeout=2.0)
        t1.start()
        release.set()
        t0.join(timeout=2.0)
        t1.join(timeout=2.0)

        self.assertEqual(len(calls), 1)
        self.assertEqual(results, ['shared-result', 'shared-result'])


class FrameStoreLRUTests(unittest.TestCase):
    def setUp(self):
        clear_runtime_caches()

    def tearDown(self):
        clear_runtime_caches()

    def test_pin_open_maintains_lru_up_to_limit(self):
        for idx in range(PIN_OPEN_LIMIT + 3):
            fid = f'fix-{idx}'
            put_frame(
                'org-1',
                fid,
                FixtureFrame('org-1', fid),
                pin='open',
            )
        pinned = open_pinned_keys()
        self.assertEqual(len(pinned), PIN_OPEN_LIMIT)
        self.assertNotIn(('org-1', 'fix-0'), pinned)
        self.assertIn(('org-1', f'fix-{PIN_OPEN_LIMIT + 2}'), pinned)
        self.assertIsNone(get_frame('org-1', 'fix-0'))
        self.assertIsNotNone(get_frame('org-1', f'fix-{PIN_OPEN_LIMIT + 2}'))

    def test_clear_runtime_caches_clears_frames_bundles_and_rotation(self):
        put_frame('org-1', 'fix-1', FixtureFrame('org-1', 'fix-1'), pin='open')
        put_bundle(('org-1', 'season-1'), {'games': {}})
        put_rotation_facts(('org-1', 'fix-1'), {'pbp': []})
        clear_runtime_caches()
        self.assertIsNone(get_frame('org-1', 'fix-1'))
        self.assertIsNone(get_bundle(('org-1', 'season-1')))
        self.assertIsNone(rotation_facts(('org-1', 'fix-1')))
        clear_catalog_cache()
        clear_frames()
        clear_bundles()
        clear_rotation_cache()

    def test_lineup_summary_lru_cap_and_confirmed_survival(self):
        pbp = pd.DataFrame([{'eventType': '2pt'}])
        store('org-1', 'c1', status='CONFIRMED', playbyplay_df=pbp, touch=('playbyplay_df',))
        store('org-1', 'f1', status='FINISHED', playbyplay_df=pbp, touch=('playbyplay_df',))
        pin_season('org-1', 's1', ['c1', 'f1'])
        set_lineup_summary('org-1', 'c1', id(pbp), {'fives': {'t': {}}, 'pairs': []}, confirmed=True)
        set_lineup_summary('org-1', 'f1', id(pbp), {'fives': {'t': {}}, 'pairs': []}, confirmed=False)
        set_on_off_scope(('org-1', 's1', 'REGULAR', 't', 'all', 'all', 'all'), 'stamp-1', {'ok': True})

        # Switch season: evicts raw frames & unconfirmed summary, keeps CONFIRMED summary.
        pin_season('org-1', 's2', ['other'])
        self.assertIsNone(get_frame('org-1', 'c1'))
        self.assertIsNone(get_lineup_summary('org-1', 'f1', id(pbp), allow_confirmed=True))
        self.assertIsNotNone(get_lineup_summary('org-1', 'c1', allow_confirmed=True))

        # mark_stale & invalidate_piece purge only the affected org's _on_off_scopes.
        set_on_off_scope(('org-2', 's1', 'REGULAR', 't', 'all', 'all', 'all'), 'stamp-2', {'ok': True})
        mark_stale('org-1', 'c1')
        self.assertIsNone(get_lineup_summary('org-1', 'c1', allow_confirmed=True))
        self.assertIsNone(get_on_off_scope(('org-1', 's1', 'REGULAR', 't', 'all', 'all', 'all')))
        self.assertEqual(
            get_on_off_scope(('org-2', 's1', 'REGULAR', 't', 'all', 'all', 'all')),
            {'ok': True},
        )

        # Re-insert unpinned CONFIRMED summary and verify invalidate_piece purges it.
        set_lineup_summary('org-1', 'c2', None, {'fives': {}, 'pairs': []}, confirmed=True)
        self.assertIsNotNone(get_lineup_summary('org-1', 'c2', allow_confirmed=True))
        invalidate_piece('org-1', 'c2', 'playbyplay_df')
        self.assertIsNone(get_lineup_summary('org-1', 'c2', allow_confirmed=True))

        # store(pbp_failed=True) & put_frame purge confirmed summaries too.
        set_lineup_summary('org-1', 'c3', None, {'fives': {}, 'pairs': []}, confirmed=True)
        store('org-1', 'c3', status='CONFIRMED', pbp_failed=True, touch=('playbyplay_df',))
        self.assertIsNone(get_lineup_summary('org-1', 'c3', allow_confirmed=True))

        set_lineup_summary('org-1', 'c4', None, {'fives': {}, 'pairs': []}, confirmed=True)
        put_frame('org-1', 'c4', FixtureFrame('org-1', 'c4'))
        self.assertIsNone(get_lineup_summary('org-1', 'c4', allow_confirmed=True))

        # Enforce global LINEUP_SUMMARY_LRU_LIMIT cap.
        for idx in range(LINEUP_SUMMARY_LRU_LIMIT + 5):
            set_lineup_summary('org-1', f'lru-{idx}', None, {'fives': {}, 'pairs': []}, confirmed=True)
        self.assertIsNone(get_lineup_summary('org-1', 'lru-0', allow_confirmed=True))
        self.assertIsNotNone(
            get_lineup_summary('org-1', f'lru-{LINEUP_SUMMARY_LRU_LIMIT + 4}', allow_confirmed=True),
        )

    def test_on_off_scope_lru_cap_and_stamp_validation(self):
        for idx in range(ON_OFF_SCOPE_LRU_LIMIT + 3):
            set_on_off_scope(('org-1', f's{idx}', 'REGULAR', 't', 'all', 'all', 'all'), f'st-{idx}', {'i': idx})
        self.assertIsNone(get_on_off_scope(('org-1', 's0', 'REGULAR', 't', 'all', 'all', 'all')))
        last_key = ('org-1', f's{ON_OFF_SCOPE_LRU_LIMIT + 2}', 'REGULAR', 't', 'all', 'all', 'all')
        self.assertEqual(get_on_off_scope(last_key, expected_stamp=f'st-{ON_OFF_SCOPE_LRU_LIMIT + 2}'), {'i': ON_OFF_SCOPE_LRU_LIMIT + 2})
        self.assertIsNone(get_on_off_scope(last_key, expected_stamp='stale-stamp'))

    def test_summary_for_singleflight_and_auth_fail_closed(self):
        from unittest.mock import patch

        from synergy_inbounder.communicator import SynergyAuthError
        from synergy_reporter import team_lineups, team_rotation, team_season

        pbp = pd.DataFrame([{'eventType': '2pt', 'entityId': 'h', 'periodId': 1, 'clock': 'PT10M00S'}])
        store('org-1', 'sf-1', status='CONFIRMED', playbyplay_df=pbp, touch=('playbyplay_df',))
        barrier = threading.Event()
        release = threading.Event()
        walk_calls = []

        def fake_walk(game, starters):
            walk_calls.append(1)
            barrier.set()
            release.wait(timeout=2.0)
            return {'fives': {'h': {}}, 'pairs': []}

        game = {'fixture_id': 'sf-1', 'status': 'CONFIRMED', 'home': 'h', 'away': 'a', 'pbp': pbp}
        out = [None, None]
        with patch.object(team_lineups, '_starters_for', return_value={'h': ['1', '2', '3', '4', '5'], 'a': ['6', '7', '8', '9', '10']}), \
                patch.object(team_lineups, '_walk_game', side_effect=fake_walk):
            t0 = threading.Thread(target=lambda: out.__setitem__(0, team_lineups.summary_for('org-1', game)))
            t1 = threading.Thread(target=lambda: out.__setitem__(1, team_lineups.summary_for('org-1', game)))
            t0.start()
            barrier.wait(timeout=2.0)
            t1.start()
            release.set()
            t0.join(timeout=2.0)
            t1.join(timeout=2.0)
        self.assertEqual(len(walk_calls), 1)
        self.assertIsNotNone(out[0])
        self.assertEqual(out[0], out[1])

        # _pbp_pending skips CONFIRMED summary only when allow_confirmed_summary=True
        row = {'fixtureId': 'sf-1', 'status': 'CONFIRMED'}
        pin_season('org-1', 's-old', ['sf-1'])
        pin_season('org-1', 'other-season', ['other'])  # evicts raw pbp frame, keeps confirmed summary
        self.assertIsNone(get_frame('org-1', 'sf-1'))
        self.assertEqual(len(team_season._pbp_pending('org-1', [row], allow_confirmed_summary=False)), 1)
        self.assertEqual(len(team_season._pbp_pending('org-1', [row], allow_confirmed_summary=True)), 0)

        # SynergyAuthError re-raises out of _download_pbp and load_fixture_facts
        with patch.object(team_season, 'Communicator_pbp', side_effect=SynergyAuthError('401')):
            with self.assertRaises(SynergyAuthError):
                team_season._download_pbp('org-1', {'fixtureId': 'auth-1', 'status': 'CONFIRMED'})

        with self.assertRaises(SynergyAuthError):
            team_rotation.load_fixture_facts(
                {'org_id': 'org-1', 'games': [{'fixture_id': 'auth-2', 'status': 'CONFIRMED', 'pbp': pbp}]},
                fetch_roster=lambda *a: (_ for _ in ()).throw(SynergyAuthError('401')),
                fetch_player_rows=lambda *a: [],
            )


class DomainLayerTests(unittest.TestCase):
    def test_clocks_and_ids(self):
        self.assertEqual(clock_to_seconds('PT10M30S'), 630.0)
        self.assertEqual(minutes_to_mmss('PT05M04S'), '5:04')
        self.assertEqual(sum_clocks(['PT1M30S', 'PT2M30S']), 'PT4M0S')
        self.assertEqual(clock_sort_seconds('01:30'), 90.0)
        self.assertTrue(same_id('abc', 'abc'))
        self.assertFalse(same_id(None, 'abc'))
        self.assertFalse(same_id(float('nan'), float('nan')))
        self.assertFalse(same_id(pd.NA, pd.NA))
        self.assertEqual(shirt_sort_key('00'), (0, 0, ''))
        self.assertEqual(shirt_sort_key('   '), (2, 0, ''))
        self.assertEqual(shirt_sort_key(''), (2, 0, ''))
        self.assertEqual(shirt_sort_key(None), (2, 0, ''))
        self.assertEqual(shirt_sort_key(' 7 '), (0, 7, ''))
        self.assertEqual(shirt_sort_key(' 7A '), (1, 0, '7A'))
        self.assertLess(player_sort_key('A.Chen'), player_sort_key('J.Lee'))
        self.assertLess(player_sort_key('J.Lee'), player_sort_key('K.Lee'))
        self.assertEqual(
            shirt_label('p1', {'p1': 'Lin'}, {'p1': {'shirtNumber': '7'}}),
            '#7 Lin',
        )

    def test_periods_and_rates(self):
        self.assertEqual(period_label(1), '1Q')
        self.assertEqual(period_label(5), 'OT')
        self.assertEqual(period_label(12), '2OT')
        self.assertTrue(is_overtime_period(5))
        self.assertEqual(period_id_value('2.0'), 2)
        self.assertEqual(known_period_ids(pd.DataFrame({'periodId': [1, 2, 5]})), {1, 2, 5})
        self.assertEqual(chip_spec('h1'), ((1, 2), True))
        chips = build_period_chips([1, 2, 3, 4, 5])
        self.assertTrue(any(c['label'] == 'OT' for c in chips))
        self.assertEqual(resolve_period_ids('h1'), (1, 2))
        self.assertEqual(three_decimal_rate(1 / 3), '.333')
        self.assertEqual(shot_pct_display(1, 2), '.500')
        self.assertEqual(lineup_ppp_display(23, 20), '1.15')
        self.assertEqual(efg_pct_display(2, 4, 1, 2), '58.3%')
        self.assertEqual(true_shooting(20, 15, 4), '59.7%')
        totals = sum_fields(
            pd.DataFrame([
                {'pointsTwoMade': 2, 'pointsTwoAttempted': 4},
                {'pointsTwoMade': 1, 'pointsTwoAttempted': 2},
            ]),
            ('pointsTwoMade', 'pointsTwoAttempted'),
        )
        recompute_rates(totals)
        self.assertEqual(totals['pointsTwoPercentage'], 50.0)
        self.assertTrue(shot_made(True))
        splits = flag_split_counts(
            pd.DataFrame([
                {
                    'entityId': 't1',
                    'periodId': 1,
                    'eventType': '2pt',
                    'success': True,
                    'options': {'fastBreak': True},
                },
            ]),
            ['t1'],
            None,
        )
        self.assertEqual(splits['t1']['FBP2M'], 1)
        self.assertEqual(splits['t1']['FBP2A'], 1)

    def test_schedule_filters(self):
        self.assertEqual(default_season_id(LEAGUE_PLG), default_season_id('plg'))
        self.assertNotEqual(default_season_id(LEAGUE_PLG), default_season_id(LEAGUE_EASL))
        self.assertEqual(plain_fixture_type('REGULAR'), 'REGULAR')
        opts = fixture_type_options([{'fixtureType': 'REGULAR'}, {'fixtureType': 'PLAYOFF'}])
        self.assertEqual(len(opts), 2)
        self.assertEqual(choose_game_type(opts, 'PLAYOFF'), 'PLAYOFF')

    def test_domain_on_off_has_no_dash_or_http_imports(self):
        import ast
        from pathlib import Path

        for path in ('domain/on_off.py', 'domain/ids.py'):
            tree = ast.parse(Path(path).read_text(encoding='utf-8'))
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imported.add(alias.name.split('.')[0])
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split('.')[0])
            forbidden = {
                'dash', 'dash_mantine_components', 'dash_ag_grid',
                'pandas', 'requests', 'urllib', 'httpx', 'flask', 'starlette',
            }
            self.assertEqual(imported & forbidden, set(), msg=path)


class UiLayerTests(unittest.TestCase):
    def test_tokens_and_shared_stat_cards(self):
        self.assertEqual(BRAND_PRIMARY, '#0077b6')
        self.assertEqual(HOME_DOT, '#00b4d8')
        self.assertEqual(HOME_STRIPE, BRAND_PRIMARY)
        self.assertEqual(WINNER_STYLE['color'], BRAND_PRIMARY)
        self.assertEqual(MANTINE_THEME['primaryColor'], 'bravesBlue')
        segs = card_segments('pace', ['Team', 'Pace', 'eFG%', 'TO%', 'ORB%', 'FT-R'])
        self.assertEqual(segs[-1][0], 'group')
        edges = edge_columns('pace', ['Team', 'Pace', 'eFG%', 'TO%', 'ORB%', 'FT-R'])
        self.assertIn('FT-R', edges)
        rows = card_header_rows('pace', ['Team', 'Pace', 'eFG%', 'TO%', 'ORB%', 'FT-R'])
        self.assertEqual(len(rows), 2)
        node = last_update_line('Last Update: 12:00', delayed=False)
        self.assertIsInstance(to_jsonable(node), dict)
        sel = sized_select('sel-id', 'probe-id', 'All Teams', [{'label': 'All Teams', 'value': 'all'}], 'all')
        self.assertIsInstance(to_jsonable(sel), dict)


if __name__ == '__main__':
    unittest.main()
