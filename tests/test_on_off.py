# -*- coding: utf-8 -*-
import unittest
from unittest.mock import patch

import pandas as pd

from domain.lineups import empty_side, sum_matchups
from domain.on_off import (
    LOW_SAMPLE_POSS_THRESHOLD,
    METRIC_SPECS,
    ROSTER_CARD_SPECS,
    WOWY_CARD_SPECS,
    aggregate_roster_on_off,
    aggregate_wowy_combinations,
    bucket_rates,
    next_on_off_sort,
    next_sort_state,
    next_wowy_sort,
    reconcile_wowy_selection,
    sort_label_for,
    sort_roster_rows,
    sort_wowy_rows,
    wowy_sort_label_for,
)
from domain.rates import format_signed_diff, pace_from_possessions
from inbound.cache import frame_store
from synergy_inbounder.communicator import SynergyAuthError
from synergy_reporter import on_off as reporter_on_off


def _side(**kwargs):
    data = empty_side()
    data.update(kwargs)
    return data


class RatesAndDiffTests(unittest.TestCase):
    def test_symmetric_pace_plg_and_easl_without_dividing_by_five(self):
        # 12 minutes (720s), own=25 poss, opp=23 poss -> avg 24 poss per 12 min
        # PLG 48 min -> 96.0; EASL 40 min -> 80.0
        self.assertAlmostEqual(pace_from_possessions(25, 23, 720, 48, symmetric=True), 96.0, places=6)
        self.assertAlmostEqual(pace_from_possessions(25, 23, 720, 40, symmetric=True), 80.0, places=6)
        self.assertAlmostEqual(pace_from_possessions(25, 23, 720, 48, symmetric=False), 100.0, places=6)
        self.assertIsNone(pace_from_possessions(25, 23, 0, 48))
        self.assertIsNone(pace_from_possessions(25, 23, -10, 48))

    def test_format_signed_diff_all_kinds_and_zero_normalization(self):
        self.assertEqual(format_signed_diff('112.5', '104.2', 'rate1'), ('+8.3', 8.3))
        self.assertEqual(format_signed_diff('104.2', '112.5', 'rate1'), ('-8.3', -8.3))
        self.assertEqual(format_signed_diff('100.0', '100.0', 'rate1'), ('0.0', 0.0))
        self.assertEqual(format_signed_diff('+5.0', '+5.0', 'rate1'), ('0.0', 0.0))

        self.assertEqual(format_signed_diff('54.1%', '50.0%', 'pct1'), ('+4.1%', 4.1))
        self.assertEqual(format_signed_diff('47.7%', '50.0%', 'pct1'), ('-2.3%', -2.3))
        self.assertEqual(format_signed_diff('50.0%', '50.0%', 'pct1'), ('0.0%', 0.0))

        self.assertEqual(format_signed_diff('2.15', '1.80', 'ratio2'), ('+0.35', 0.35))
        self.assertEqual(format_signed_diff('1.50', '1.50', 'ratio2'), ('0.00', 0.0))

        self.assertEqual(format_signed_diff('.524', '.482', 'prop3'), ('+.042', 0.042))
        self.assertEqual(format_signed_diff('.451', '.482', 'prop3'), ('-.031', -0.031))
        self.assertEqual(format_signed_diff('1.000', '.000', 'prop3'), ('+1.000', 1.0))
        self.assertEqual(format_signed_diff('.000', '1.000', 'prop3'), ('-1.000', -1.0))
        self.assertEqual(format_signed_diff('.524', '.524', 'prop3'), ('.000', 0.0))

        self.assertEqual(format_signed_diff('', '100.0', 'rate1'), ('', None))
        self.assertEqual(format_signed_diff('100.0', '', 'rate1'), ('', None))

    def test_bucket_rates_formulas_and_zero_poss_blanking(self):
        own = _side(
            POSS=25, PTS=30,
            **{'2M': 6, '2A': 12, '3M': 4, '3A': 10, '1M': 6, '1A': 8},
            OR=5, DR=14, AST=8, TOV=4, STL=3, BLK=2, PIP=12, SCP=6, FBP=4, POT=8,
        )
        opp = _side(
            POSS=23, PTS=23,
            **{'2M': 5, '2A': 11, '3M': 3, '3A': 9, '1M': 4, '1A': 6},
            OR=6, DR=15, AST=6, TOV=5, STL=2, BLK=3, PIP=10, SCP=4, FBP=2, POT=6,
        )
        rates = bucket_rates(720.0, own, opp, reg_minutes=48)
        d = rates['display']
        self.assertEqual(d['min'], '12:00')
        self.assertEqual(d['poss'], '25')  # integer own POSS
        self.assertEqual(d['ortg'], '120.0')
        self.assertEqual(d['drtg'], '100.0')
        self.assertEqual(d['net_rtg'], '+20.0')
        self.assertEqual(d['pace'], '96.0')
        # Four Factors Offense: eFG = (10 + 0.5*4)/22 = 12/22 = 54.5%
        self.assertEqual(d['efg'], '54.5%')
        self.assertEqual(d['to_pct'], '16.0%')
        # ORB% Offense: own OR / (own OR + opp DR) = 5 / (5 + 15) = 25.0%
        self.assertEqual(d['orb_pct'], '25.0%')
        # FT-R: 8 / 22 = 36.4%
        self.assertEqual(d['ft_r'], '36.4%')
        # Four Factors Defense: Opp ORB% = opp OR / (opp OR + own DR) = 6 / (6 + 14) = 30.0%
        self.assertEqual(d['opp_orb_pct'], '30.0%')
        # Advanced Offense: AS/TO = 2.00, AST% = 8/10 = 80.0%, 3P-R = 10/22 = 45.5%
        self.assertEqual(d['as_to'], '2.00')
        self.assertEqual(d['ast_pct'], '80.0%')
        self.assertEqual(d['three_pr'], '45.5%')
        # Basic Offense & Defense: 2PT%, 3PT%, Opp ST% = opp STL / own POSS, Opp BS% = opp BLK / own 2A,
        # ST% = own STL / opp POSS, BS% = own BLK / opp 2A
        self.assertEqual(d['two_pct'], '.500')
        self.assertEqual(d['three_pct'], '.400')
        self.assertEqual(d['opp_st_pct'], '8.0%')   # 2 / 25
        self.assertEqual(d['opp_bs_pct'], '25.0%')  # 3 / 12
        self.assertEqual(d['st_pct'], '13.0%')      # 3 / 23
        self.assertEqual(d['bs_pct'], '18.2%')      # 2 / 11
        # Key Stats /100
        self.assertEqual(d['pip_100'], '48.0')
        self.assertEqual(d['scp_100'], '24.0')
        self.assertEqual(d['fbp_100'], '16.0')
        self.assertEqual(d['pot_100'], '32.0')
        self.assertEqual(d['opp_pip_100'], '43.5')

        # Zero opp poss blanks DRtg, NetRtg, ST%; zero 2PA blanks BS% while zero STL/BLK with >0 denom is 0.0%
        zero_opp = bucket_rates(60.0, _side(POSS=2, PTS=4, **{'2A': 2}), _side(POSS=0, PTS=0, **{'2A': 0}), 48)
        self.assertEqual(zero_opp['display']['ortg'], '200.0')
        self.assertEqual(zero_opp['display']['drtg'], '')
        self.assertEqual(zero_opp['display']['net_rtg'], '')
        self.assertEqual(zero_opp['display']['opp_st_pct'], '0.0%')
        self.assertEqual(zero_opp['display']['opp_bs_pct'], '0.0%')
        self.assertEqual(zero_opp['display']['st_pct'], '')
        self.assertEqual(zero_opp['display']['bs_pct'], '')


class RosterAggregationAndSortTests(unittest.TestCase):
    def test_card_schemas_and_polarity_map(self):
        self.assertEqual(len(ROSTER_CARD_SPECS), 9)
        self.assertEqual(
            [spec['id'] for spec in ROSTER_CARD_SPECS],
            ['overview', 'ff_off', 'ff_def', 'adv_off', 'adv_def', 'key_off', 'key_def', 'basic_off', 'basic_def'],
        )
        self.assertEqual(len(WOWY_CARD_SPECS), 5)
        self.assertEqual([spec['id'] for spec in WOWY_CARD_SPECS], ['overview', 'ff', 'adv', 'key', 'basic'])
        self.assertTrue(WOWY_CARD_SPECS[-1].get('full_width'))
        for spec in WOWY_CARD_SPECS[1:]:
            self.assertEqual([g[0] for g in spec['groups']], ['OFFENSE', 'DEFENSE'])
        self.assertEqual(METRIC_SPECS['pace']['header'], 'PACE')
        self.assertEqual(METRIC_SPECS['pace']['wowy_header'], 'PACE')
        self.assertEqual(
            [METRIC_SPECS[m]['wowy_header'] for m in WOWY_CARD_SPECS[-1]['groups'][0][1]],
            ['2PT%', '3PT%', 'Opp ST%', 'Opp BS%'],
        )
        self.assertEqual(
            [METRIC_SPECS[m]['wowy_header'] for m in WOWY_CARD_SPECS[-1]['groups'][1][1]],
            ['Opp 2PT%', 'Opp 3PT%', 'ST%', 'BS%'],
        )
        self.assertEqual(
            [METRIC_SPECS[m]['wowy_header'] for m in WOWY_CARD_SPECS[1]['groups'][1][1]],
            ['eFG%', 'TO%', 'ORB%', 'FT-R'],
        )
        self.assertEqual(METRIC_SPECS['ortg']['polarity'], 'higher')
        self.assertEqual(METRIC_SPECS['drtg']['polarity'], 'lower')
        self.assertEqual(METRIC_SPECS['net_rtg']['polarity'], 'higher')
        self.assertEqual(METRIC_SPECS['pace']['polarity'], 'neutral')
        self.assertEqual(METRIC_SPECS['to_pct']['polarity'], 'lower')
        self.assertEqual(METRIC_SPECS['opp_to_pct']['polarity'], 'higher')
        self.assertEqual(METRIC_SPECS['opp_orb_pct']['polarity'], 'lower')
        self.assertEqual(METRIC_SPECS['three_pr']['polarity'], 'neutral')
        self.assertEqual(METRIC_SPECS['opp_three_pr']['polarity'], 'neutral')
        self.assertEqual(METRIC_SPECS['opp_st_pct']['polarity'], 'lower')
        self.assertEqual(METRIC_SPECS['opp_bs_pct']['polarity'], 'lower')
        self.assertEqual(METRIC_SPECS['st_pct']['polarity'], 'higher')
        self.assertEqual(METRIC_SPECS['bs_pct']['polarity'], 'higher')
        self.assertEqual(METRIC_SPECS['opp_st_pct']['poss_side'], 'own')
        self.assertEqual(METRIC_SPECS['opp_bs_pct']['poss_side'], 'own')
        self.assertEqual(METRIC_SPECS['st_pct']['poss_side'], 'opp')
        self.assertEqual(METRIC_SPECS['bs_pct']['poss_side'], 'opp')
        for k in ('pip_100', 'scp_100', 'fbp_100', 'pot_100'):
            self.assertEqual(METRIC_SPECS[k]['polarity'], 'higher')
        for k in ('opp_pip_100', 'opp_scp_100', 'opp_fbp_100', 'opp_pot_100'):
            self.assertEqual(METRIC_SPECS[k]['polarity'], 'lower')

    def test_played_in_isolation_full_on_court_and_low_sample_muting(self):
        # Game 1: p1 plays full game with p2..p5 (no bench stint in game 1 -> off duration == 0 in played-in!)
        # Game 2: p1 does NOT play; p2..p6 play -> p1 has Off minutes in roster_all, but 0:00 Off in roster_played_in
        g1 = {
            'T1': {
                ('p1', 'p2', 'p3', 'p4', 'p5'): {
                    'ids': ('p1', 'p2', 'p3', 'p4', 'p5'),
                    'duration': 600.0,
                    'own': _side(POSS=25, PTS=30, **{'2M': 10, '2A': 15}, TOV=2, AST=8),
                    'opp': _side(POSS=25, PTS=20, **{'2M': 8, '2A': 16}, TOV=6, AST=4),
                },
            },
        }
        g2 = {
            'T1': {
                ('p2', 'p3', 'p4', 'p5', 'p6'): {
                    'ids': ('p2', 'p3', 'p4', 'p5', 'p6'),
                    'duration': 600.0,
                    'own': _side(POSS=25, PTS=20, **{'2M': 6, '2A': 15}, TOV=5, AST=5),
                    'opp': _side(POSS=25, PTS=30, **{'2M': 12, '2A': 16}, TOV=2, AST=9),
                },
            },
        }
        roster_all, roster_played = aggregate_roster_on_off([g1, g2], 'T1', 48, lambda pid: f'P-{pid}')
        all_by_id = {r['player_id']: r for r in roster_all}
        played_by_id = {r['player_id']: r for r in roster_played}

        # p1 in all games: On 10:00 (25 poss, 120 ORtg, 80 DRtg), Off 10:00 (25 poss, 80 ORtg, 120 DRtg)
        p1_all = all_by_id['p1']
        self.assertEqual(p1_all['on_display']['min'], '10:00')
        self.assertEqual(p1_all['off_display']['min'], '10:00')
        self.assertEqual(p1_all['diff_display']['ortg'], '+40.0')
        self.assertEqual(p1_all['diff_tones']['ortg'], 'favorable')
        self.assertEqual(p1_all['diff_display']['drtg'], '-40.0')
        self.assertEqual(p1_all['diff_tones']['drtg'], 'favorable')
        self.assertEqual(p1_all['diff_tones']['pace'], 'neutral')

        # Basic ST%/BS% Diff polarity (Opp ST%/Opp BS% lower favorable; ST%/BS% higher favorable)
        g_basic = {
            'T1': {
                ('p1', 'p2', 'p3', 'p4', 'p5'): {
                    'ids': ('p1', 'p2', 'p3', 'p4', 'p5'),
                    'duration': 600.0,
                    'own': _side(POSS=25, **{'2A': 20}, STL=5, BLK=4),
                    'opp': _side(POSS=25, **{'2A': 20}, STL=1, BLK=1),
                },
                ('p2', 'p3', 'p4', 'p5', 'p6'): {
                    'ids': ('p2', 'p3', 'p4', 'p5', 'p6'),
                    'duration': 600.0,
                    'own': _side(POSS=25, **{'2A': 20}, STL=1, BLK=1),
                    'opp': _side(POSS=25, **{'2A': 20}, STL=5, BLK=4),
                },
            },
        }
        basic_all, _ = aggregate_roster_on_off([g_basic], 'T1', 48)
        basic_p1 = {r['player_id']: r for r in basic_all}['p1']
        self.assertEqual(basic_p1['diff_display']['opp_st_pct'], '-16.0%')
        self.assertEqual(basic_p1['diff_tones']['opp_st_pct'], 'favorable')
        self.assertEqual(basic_p1['diff_display']['opp_bs_pct'], '-15.0%')
        self.assertEqual(basic_p1['diff_tones']['opp_bs_pct'], 'favorable')
        self.assertEqual(basic_p1['diff_display']['st_pct'], '+16.0%')
        self.assertEqual(basic_p1['diff_tones']['st_pct'], 'favorable')
        self.assertEqual(basic_p1['diff_display']['bs_pct'], '+15.0%')
        self.assertEqual(basic_p1['diff_tones']['bs_pct'], 'favorable')
        self.assertEqual(sort_label_for({'card': 'basic_off', 'column': 'basic_off.opp_st_pct.diff', 'direction': 'asc'}), 'Basic — Offense · Opp ST% Diff')
        self.assertEqual(wowy_sort_label_for({'card': 'basic', 'column': 'basic.bs_pct', 'direction': 'desc'}), 'Basic · BS%')

        # p1 in played-in only: 100% on court -> Off Min = 0:00, Off POSS = 0, rates and diffs blank
        p1_played = played_by_id['p1']
        self.assertEqual(p1_played['off_display']['min'], '0:00')
        self.assertEqual(p1_played['off_display']['poss'], '0')
        self.assertEqual(p1_played['off_display']['ortg'], '')
        self.assertEqual(p1_played['diff_display']['ortg'], '')
        self.assertEqual(p1_played['diff_tones']['ortg'], 'neutral')

        # Low-sample muting (< 20 poss on either side -> Diff visible but neutral tone)
        g_small = {
            'T1': {
                ('p1', 'p2', 'p3', 'p4', 'p5'): {
                    'ids': ('p1', 'p2', 'p3', 'p4', 'p5'),
                    'duration': 300.0,
                    'own': _side(POSS=LOW_SAMPLE_POSS_THRESHOLD - 1, PTS=25),
                    'opp': _side(POSS=LOW_SAMPLE_POSS_THRESHOLD - 1, PTS=15),
                },
                ('p2', 'p3', 'p4', 'p5', 'p6'): {
                    'ids': ('p2', 'p3', 'p4', 'p5', 'p6'),
                    'duration': 600.0,
                    'own': _side(POSS=25, PTS=20),
                    'opp': _side(POSS=25, PTS=25),
                },
            },
        }
        small_all, _ = aggregate_roster_on_off([g_small], 'T1', 48)
        small_p1 = {r['player_id']: r for r in small_all}['p1']
        self.assertTrue(small_p1['diff_display']['ortg'].startswith('+'))
        self.assertEqual(small_p1['diff_tones']['ortg'], 'neutral')
        self.assertEqual(small_p1['diff_tones']['net_rtg'], 'neutral')

    def test_sort_roster_rows_rounded_diff_and_blanks_last(self):
        rows = [
            {
                'player_id': 'a', 'player_label': 'Alpha', 'on_duration': 600.0,
                'on_values': {'min': 600.0}, 'off_values': {}, 'diff_values': {'ortg': 5.0},
            },
            {
                'player_id': 'b', 'player_label': 'Beta', 'on_duration': 900.0,
                'on_values': {'min': 900.0}, 'off_values': {}, 'diff_values': {'ortg': None},
            },
            {
                'player_id': 'c', 'player_label': 'Gamma', 'on_duration': 300.0,
                'on_values': {'min': 300.0}, 'off_values': {}, 'diff_values': {'ortg': -2.0},
            },
        ]
        # Default: On Min desc
        self.assertEqual([r['player_id'] for r in sort_roster_rows(rows, None)], ['b', 'a', 'c'])
        # Diff desc: blanks pinned last
        s_desc = next_on_off_sort(None, 'overview', 'overview.ortg.diff')
        self.assertEqual(s_desc['direction'], 'desc')
        self.assertEqual([r['player_id'] for r in sort_roster_rows(rows, s_desc)], ['a', 'c', 'b'])
        # Diff asc: blanks STILL pinned last
        s_asc = next_on_off_sort(s_desc, 'overview', 'overview.ortg.diff')
        self.assertEqual(s_asc['direction'], 'asc')
        self.assertEqual([r['player_id'] for r in sort_roster_rows(rows, s_asc)], ['c', 'a', 'b'])
        # Third click clears sort
        self.assertIsNone(next_on_off_sort(s_asc, 'overview', 'overview.ortg.diff'))
        # Player sort starts asc and uses canonical label
        sp1 = next_on_off_sort(None, 'overview', 'player')
        self.assertEqual(sp1['direction'], 'asc')
        self.assertEqual(sort_label_for(sp1), 'Player')
        self.assertEqual(sort_label_for(s_desc), 'Overview · ORtg Diff')

        # Cross-card canonical jersey/player cycle advances rather than restarting
        sj1 = next_on_off_sort(None, 'overview', 'jersey')
        self.assertEqual(sj1, {'card': 'overview', 'column': 'jersey', 'direction': 'asc'})
        self.assertEqual(sort_label_for(sj1), '#')
        sj2 = next_on_off_sort(sj1, 'ff_off', 'jersey')
        self.assertEqual(sj2, {'card': 'ff_off', 'column': 'jersey', 'direction': 'desc'})
        self.assertIsNone(next_on_off_sort(sj2, 'adv_def', 'jersey'))

    def test_sort_roster_rows_jersey_tiers_0_vs_00_and_player_family_initials(self):
        rows = [
            {'player_id': 'p_miss', 'jersey': '  ', 'player_name': 'Z.Wang', 'player_label': 'Z.Wang', 'on_duration': 100.0},
            {'player_id': 'p_00', 'jersey': '00', 'player_name': 'K.Lee', 'player_label': '#00 K.Lee', 'on_duration': 200.0},
            {'player_id': 'p_0', 'jersey': '0', 'player_name': 'J.Lee', 'player_label': '#0 J.Lee', 'on_duration': 250.0},
            {'player_id': 'p_7', 'jersey': '7', 'player_name': 'A.Chen', 'player_label': '#7 A.Chen', 'on_duration': 400.0},
            {'player_id': 'p_alpha', 'jersey': '7A', 'player_name': 'M.Lin', 'player_label': '#7A M.Lin', 'on_duration': 300.0},
        ]
        # Jersey asc: numeric ('0' before '00' before '7'), then non-numeric ('7A'), then missing pinned last
        asc = sort_roster_rows(rows, {'card': 'overview', 'column': 'jersey', 'direction': 'asc'})
        self.assertEqual([r['player_id'] for r in asc], ['p_0', 'p_00', 'p_7', 'p_alpha', 'p_miss'])
        # Jersey desc: non-numeric ('7A'), then numeric desc ('7', '00', '0'), then missing STILL pinned last
        desc = sort_roster_rows(rows, {'card': 'overview', 'column': 'jersey', 'direction': 'desc'})
        self.assertEqual([r['player_id'] for r in desc], ['p_alpha', 'p_7', 'p_00', 'p_0', 'p_miss'])
        # Player asc: family then initials (A.Chen < J.Lee < K.Lee < M.Lin < Z.Wang)
        p_asc = sort_roster_rows(rows, {'card': 'overview', 'column': 'player', 'direction': 'asc'})
        self.assertEqual([r['player_id'] for r in p_asc], ['p_7', 'p_0', 'p_00', 'p_alpha', 'p_miss'])
        p_desc = sort_roster_rows(rows, {'card': 'overview', 'column': 'player', 'direction': 'desc'})
        self.assertEqual([r['player_id'] for r in p_desc], ['p_miss', 'p_alpha', 'p_00', 'p_0', 'p_7'])


class WowyAggregationTests(unittest.TestCase):
    def test_wowy_fives_expansion_bounds_and_tie_breaking(self):
        fives = {
            ('p1', 'p2', 'p3', 'p4', 'p5'): {
                'ids': ('p1', 'p2', 'p3', 'p4', 'p5'),
                'duration': 300.0,
                'own': _side(POSS=10, PTS=14),
                'opp': _side(POSS=10, PTS=10),
            },
            ('p1', 'p3', 'p4', 'p5', 'p6'): {
                'ids': ('p1', 'p3', 'p4', 'p5', 'p6'),
                'duration': 180.0,
                'own': _side(POSS=6, PTS=6),
                'opp': _side(POSS=6, PTS=8),
            },
        }
        valid_own = ['p1', 'p2', 'p3', 'p4', 'p5', 'p6']

        # 2 players -> 4 rows; empty (0:00) rows pinned at bottom ordered by on_count desc, bitmask desc
        rows2 = aggregate_wowy_combinations(fives, ['own:p1', 'own:p2'], valid_own, [], 48, source_kind='fives')
        self.assertEqual(len(rows2), 4)
        self.assertEqual([r['bitmask'] for r in rows2], [0b11, 0b10, 0b01, 0b00])
        self.assertFalse(rows2[0]['empty'])
        self.assertFalse(rows2[1]['empty'])
        self.assertTrue(rows2[2]['empty'])
        self.assertEqual(rows2[2]['display']['min'], '0:00')
        self.assertTrue(rows2[3]['empty'])

        # 3 players -> 8 rows, 4 players -> 16 rows
        self.assertEqual(
            len(aggregate_wowy_combinations(fives, ['own:p1', 'own:p2', 'own:p3'], valid_own, [], 48)),
            8,
        )
        self.assertEqual(
            len(aggregate_wowy_combinations(fives, ['own:p1', 'own:p2', 'own:p3', 'own:p4'], valid_own, [], 48)),
            16,
        )

        # >4 players rejected server-side
        self.assertEqual(
            aggregate_wowy_combinations(
                fives, ['own:p1', 'own:p2', 'own:p3', 'own:p4', 'own:p5'], valid_own, [], 48,
            ),
            [],
        )
        # Forged opp token under empty valid_opp_ids rejected
        self.assertEqual(
            aggregate_wowy_combinations(fives, ['own:p1', 'opp:x1'], valid_own, [], 48),
            [],
        )

    def test_wowy_pairs_with_zero_own_and_two_opp_and_reconcile(self):
        pairs = [
            {
                'home_team': 'T1',
                'away_team': 'T2',
                'home': ('p1', 'p2', 'p3', 'p4', 'p5'),
                'away': ('o1', 'o2', 'o3', 'o4', 'o5'),
                'duration': 240.0,
                'home_stats': _side(POSS=8, PTS=10),
                'away_stats': _side(POSS=8, PTS=6),
            },
        ]
        oriented = sum_matchups(pairs, 'T1')
        rows = aggregate_wowy_combinations(
            oriented,
            ['opp:o1', 'opp:o2'],
            ['p1', 'p2', 'p3', 'p4', 'p5'],
            ['o1', 'o2', 'o3', 'o4', 'o5'],
            48,
            source_kind='pairs',
        )
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]['bitmask'], 0b11)
        # Perspective is ALWAYS selected team T1: 10 PTS / 8 POSS = 125.0 ORtg
        self.assertEqual(rows[0]['display']['ortg'], '125.0')
        self.assertEqual(rows[0]['display']['drtg'], '75.0')

        # Reconcile drops opp:* when single_opponent_active becomes False
        kept = reconcile_wowy_selection(
            ['own:p1', 'opp:o1', 'own:p2', 'own:missing'],
            ['p1', 'p2'],
            ['o1', 'o2'],
            single_opponent_active=False,
        )
        self.assertEqual(kept, ['own:p1', 'own:p2'])

    def test_wowy_net_rtg_tone_thresholds_and_sorting(self):
        # 4 states:
        # 11: >=20 poss both sides, positive NetRtg -> favorable
        # 10: >=20 poss both sides, negative NetRtg -> unfavorable
        # 01: <20 poss on opp side -> neutral despite positive NetRtg
        # 00: 0:00 empty -> neutral, blank net_rtg, pinned bottom
        fives = {
            ('p1', 'p2', 'p3', 'p4', 'p5'): {
                'ids': ('p1', 'p2', 'p3', 'p4', 'p5'),
                'duration': 600.0,
                'own': _side(POSS=25, PTS=30),  # ORtg 120.0
                'opp': _side(POSS=25, PTS=20),  # DRtg 80.0 -> Net +40.0
            },
            ('p1', 'p3', 'p4', 'p5', 'p6'): {
                'ids': ('p1', 'p3', 'p4', 'p5', 'p6'),
                'duration': 500.0,
                'own': _side(POSS=20, PTS=18),  # ORtg 90.0
                'opp': _side(POSS=20, PTS=24),  # DRtg 120.0 -> Net -30.0
            },
            ('p2', 'p3', 'p4', 'p5', 'p6'): {
                'ids': ('p2', 'p3', 'p4', 'p5', 'p6'),
                'duration': 200.0,
                'own': _side(POSS=22, PTS=26),
                'opp': _side(POSS=19, PTS=10),  # min(22, 19) < 20 -> neutral
            },
        }
        rows = aggregate_wowy_combinations(
            fives,
            ['own:p1', 'own:p2'],
            ['p1', 'p2', 'p3', 'p4', 'p5', 'p6'],
            [],
            48,
            label_map={
                'own:p1': {'label': '#7 J.Lee', 'jersey': '7', 'player_name': 'J.Lee'},
                'own:p2': {'label': '#12 K.Lee', 'jersey': '12', 'player_name': 'K.Lee'},
            },
        )
        by_mask = {r['bitmask']: r for r in rows}
        self.assertEqual(by_mask[0b11]['net_rtg_tone'], 'favorable')
        self.assertEqual(by_mask[0b10]['net_rtg_tone'], 'unfavorable')
        self.assertEqual(by_mask[0b01]['net_rtg_tone'], 'neutral')
        self.assertEqual(by_mask[0b00]['net_rtg_tone'], 'neutral')
        self.assertEqual(by_mask[0b00]['display']['net_rtg'], '')
        self.assertEqual(by_mask[0b11]['chips'][0]['jersey'], '7')
        self.assertEqual(by_mask[0b11]['chips'][0]['player_name'], 'J.Lee')

        # 0.0 NetRtg with >=20 poss -> neutral
        even_fives = {
            ('p1', 'p2', 'p3', 'p4', 'p5'): {
                'ids': ('p1', 'p2', 'p3', 'p4', 'p5'),
                'duration': 600.0,
                'own': _side(POSS=25, PTS=25),
                'opp': _side(POSS=25, PTS=25),
            },
        }
        even_rows = aggregate_wowy_combinations(even_fives, ['own:p1', 'own:p2'], ['p1', 'p2', 'p3', 'p4', 'p5'], [], 48)
        self.assertEqual(even_rows[0]['display']['net_rtg'], '0.0')
        self.assertEqual(even_rows[0]['net_rtg_tone'], 'neutral')

        # next_wowy_sort & wowy_sort_label_for
        s1 = next_wowy_sort(None, 'overview', 'combination')
        self.assertEqual(s1, {'card': 'overview', 'column': 'combination', 'direction': 'desc'})
        self.assertEqual(wowy_sort_label_for(s1), 'Combination')
        s2 = next_wowy_sort(s1, 'ff', 'combination')
        self.assertEqual(s2, {'card': 'ff', 'column': 'combination', 'direction': 'asc'})
        self.assertIsNone(next_wowy_sort(s2, 'key', 'combination'))
        self.assertEqual(
            wowy_sort_label_for({'card': 'ff', 'column': 'ff.opp_efg', 'direction': 'desc'}),
            'Four Factors · Opp eFG%',
        )
        self.assertEqual(next_sort_state(None, 'c', 'col', asc_first=True)['direction'], 'asc')

        # sort_wowy_rows: combination desc/asc keeps 0:00 pinned bottom
        self.assertEqual([r['bitmask'] for r in sort_wowy_rows(rows, s1)], [0b11, 0b10, 0b01, 0b00])
        self.assertEqual([r['bitmask'] for r in sort_wowy_rows(rows, s2)], [0b01, 0b10, 0b11, 0b00])

        # sort_wowy_rows: metric asc puts active None below active numbers, above 0:00
        rows_with_none = [dict(r, values=dict(r['values'])) for r in rows]
        for r in rows_with_none:
            if r['bitmask'] == 0b01:
                r['values']['net_rtg'] = None
        net_asc = sort_wowy_rows(rows_with_none, {'card': 'overview', 'column': 'overview.net_rtg', 'direction': 'asc'})
        self.assertEqual([r['bitmask'] for r in net_asc], [0b10, 0b11, 0b01, 0b00])
        net_desc = sort_wowy_rows(rows_with_none, {'card': 'overview', 'column': 'overview.net_rtg', 'direction': 'desc'})
        self.assertEqual([r['bitmask'] for r in net_desc], [0b11, 0b10, 0b01, 0b00])


class ReporterOnOffTests(unittest.TestCase):
    def setUp(self):
        frame_store.clear()

    def tearDown(self):
        frame_store.clear()

    def test_resolve_default_team_chinese_english_fallback_and_empty(self):
        self.assertEqual(
            reporter_on_off.resolve_default_team([
                {'label': 'All Teams', 'value': 'all'},
                {'label': '桃園璞園領航猿', 'value': 't-pilots'},
                {'label': '臺北富邦勇士', 'value': 't-braves'},
            ]),
            't-braves',
        )
        self.assertEqual(
            reporter_on_off.resolve_default_team([
                {'label': 'All Teams', 'value': 'all'},
                {'label': 'Ryukyu Golden Kings', 'value': 't-rgk'},
                {'label': 'Taipei Fubon Braves', 'value': 't-braves-en'},
            ]),
            't-braves-en',
        )
        self.assertEqual(
            reporter_on_off.resolve_default_team([
                {'label': 'All Teams', 'value': 'all'},
                {'label': 'Alpha', 'value': 't-a'},
                {'label': 'Beta', 'value': 't-b'},
            ]),
            't-a',
        )
        self.assertIsNone(
            reporter_on_off.resolve_default_team([{'label': 'All Teams', 'value': 'all'}]),
        )

    def test_build_on_off_scope_all_teams_sets_pairs_none_and_handles_partial_and_total_skip(self):
        chrome = {
            'ok': True,
            'league': 'PLG',
            'season_id': 's1',
            'seasons': [{'label': '2025-26', 'value': 's1'}],
            'game_type': 'REGULAR',
            'game_types': [{'label': 'Regular', 'value': 'REGULAR'}],
            'game_type_visible': False,
            'team': 't1',
            'team_options': [
                {'label': 'All Teams', 'value': 'all'},
                {'label': '臺北富邦勇士', 'value': 't1'},
                {'label': 'Pilots', 'value': 't2'},
            ],
            'team_visible': True,
            'opponent': 'all',
            'opponent_options': [{'label': 'vs All Teams', 'value': 'all'}, {'label': 'vs Pilots', 'value': 't2'}],
            'opponent_width_labels': ['vs All Teams', 'vs Pilots'],
            'opponent_visible': True,
            'stadium': 'all',
            'stadium_options': [{'label': 'All Stadiums', 'value': 'all'}],
            'stadium_visible': False,
            'site': 'all',
            'stamp': 'Last Update: 12:00',
        }
        good_summary = {
            'fives': {
                't1': {
                    ('p1', 'p2', 'p3', 'p4', 'p5'): {
                        'ids': ('p1', 'p2', 'p3', 'p4', 'p5'),
                        'duration': 600.0,
                        'own': _side(POSS=20, PTS=22),
                        'opp': _side(POSS=20, PTS=18),
                    },
                },
            },
            'pairs': [],
        }
        source = {
            'ok': True,
            'org_id': 'org-plg',
            'minutes': 48,
            'id_table': {'p1': 'Lin', 'p2': 'Chen', 'p3': 'Wu', 'p4': 'Ho', 'p5': 'Tsai', 't1': '臺北富邦勇士'},
            'games': [
                {
                    'fixture_id': 'f1', 'status': 'CONFIRMED', 'home': 't1', 'away': 't2',
                    'pbp': pd.DataFrame([{'eventType': '2pt'}]),
                },
                {'fixture_id': 'f2', 'status': 'CONFIRMED', 'home': 't1', 'away': 't2', 'pbp': None},
            ],
            'cache_hits': 1,
            'pbp_ms': 12.0,
        }
        with patch.object(reporter_on_off, 'schedule_chrome', return_value=chrome), \
                patch.object(reporter_on_off, 'rotation_games', return_value=source), \
                patch.object(reporter_on_off, 'load_fixture_facts'), \
                patch.object(reporter_on_off, 'summary_for', return_value=good_summary):
            res = reporter_on_off.build_on_off_scope('PLG', season_id='s1', game_type='REGULAR', team='t1')
        meta = res['scope_store']['meta']
        self.assertEqual(meta['status'], 'ok')
        self.assertEqual(meta['games_matched'], 2)
        self.assertEqual(meta['games_walked_ok'], 1)
        self.assertEqual(meta['games_skipped'], 1)
        cached = reporter_on_off.get_scope_data(res['scope_store'])
        self.assertIsNotNone(cached)
        self.assertIsNone(cached['pairs_buckets'])  # vs All Teams keeps pairs_buckets=None
        self.assertEqual(len(res['scope_store']['players_own']), 5)
        self.assertEqual(res['scope_store']['players_opp'], [])

        # Total failure: games_matched > 0 and games_walked_ok == 0 -> status='error'
        frame_store.clear()
        source_all_missing = dict(source, games=[{'fixture_id': 'f9', 'status': 'CONFIRMED', 'home': 't1', 'away': 't2', 'pbp': None}])
        with patch.object(reporter_on_off, 'schedule_chrome', return_value=chrome), \
                patch.object(reporter_on_off, 'rotation_games', return_value=source_all_missing), \
                patch.object(reporter_on_off, 'load_fixture_facts'):
            err = reporter_on_off.build_on_off_scope('PLG', season_id='s1', game_type='REGULAR', team='t1')
        self.assertEqual(err['scope_store']['meta']['status'], 'error')

        # Auth error from load_fixture_facts -> fail closed to status='error'
        frame_store.clear()
        with patch.object(reporter_on_off, 'schedule_chrome', return_value=chrome), \
                patch.object(reporter_on_off, 'rotation_games', return_value=source), \
                patch.object(reporter_on_off, 'load_fixture_facts', side_effect=SynergyAuthError('401')):
            auth_err = reporter_on_off.build_on_off_scope('PLG', season_id='s1', game_type='REGULAR', team='t1')
        self.assertEqual(auth_err['scope_store']['meta']['status'], 'error')

    def test_on_off_chrome_and_compile_on_off_scope_scalar_handoff_and_error_empty(self):
        chrome_ok = {
            'ok': True,
            'league': 'PLG',
            'season_id': 's1',
            'seasons': [{'label': '2025-26', 'value': 's1'}],
            'game_type': 'REGULAR',
            'game_types': [{'label': 'Regular', 'value': 'REGULAR'}],
            'game_type_visible': False,
            'team': 't1',
            'team_options': [
                {'label': 'All Teams', 'value': 'all'},
                {'label': '臺北富邦勇士', 'value': 't1'},
            ],
            'team_visible': False,
            'opponent': 'all',
            'opponent_options': [{'label': 'vs All Teams', 'value': 'all'}],
            'opponent_width_labels': ['vs All Teams'],
            'opponent_visible': False,
            'stadium': 'all',
            'stadium_options': [{'label': 'All Stadiums', 'value': 'all'}],
            'stadium_visible': False,
            'site': 'all',
            'stamp': 'Last Update: 12:00',
        }
        with patch.object(reporter_on_off, 'schedule_chrome', return_value=chrome_ok) as sc_mock, \
                patch.object(reporter_on_off, 'rotation_games', side_effect=AssertionError('must not fetch pbp')):
            ch = reporter_on_off.on_off_chrome('PLG', season_id='s1', game_type='REGULAR', team='t1')
        self.assertTrue(ch['ok'])
        self.assertEqual(ch['chosen_team'], 't1')
        self.assertIsInstance(ch['scope_key'], tuple)
        self.assertEqual(sc_mock.call_count, 1)

        # compile_on_off_scope uses scalar keys only + honor_ttl=False and populates structured player identity
        frame_store.store_shirt('t1', 'p1', 7.0, 'roster')
        source = {
            'ok': True,
            'org_id': 'org-plg',
            'minutes': 48,
            'id_table': {'p1': 'Jeremy Lin', 'p2': 'Chen', 'p3': 'Wu', 'p4': 'Ho', 'p5': 'Tsai', 't1': '臺北富邦勇士'},
            'games': [
                {
                    'fixture_id': 'f1', 'status': 'CONFIRMED', 'home': 't1', 'away': 't2',
                    'pbp': pd.DataFrame([{'eventType': '2pt'}]),
                },
            ],
            'cache_hits': 1,
            'pbp_ms': 4.0,
        }
        summary = {
            'fives': {
                't1': {
                    ('p1', 'p2', 'p3', 'p4', 'p5'): {
                        'ids': ('p1', 'p2', 'p3', 'p4', 'p5'),
                        'duration': 600.0,
                        'own': _side(POSS=20, PTS=22),
                        'opp': _side(POSS=20, PTS=18),
                    },
                },
            },
            'pairs': [],
        }
        with patch.object(reporter_on_off, 'schedule_chrome', return_value=chrome_ok) as sc_mock2, \
                patch.object(reporter_on_off, 'rotation_games', return_value=source), \
                patch.object(reporter_on_off, 'load_fixture_facts'), \
                patch.object(reporter_on_off, 'summary_for', return_value=summary):
            compiled = reporter_on_off.compile_on_off_scope('PLG', 's1', 'REGULAR', 't1', 'all', 'all', 'all')
        self.assertFalse(sc_mock2.call_args.kwargs['honor_ttl'])
        p1_opt = next(o for o in compiled['scope_store']['players_own'] if o['value'] == 'own:p1')
        self.assertEqual(p1_opt['jersey'], '7')
        self.assertEqual(p1_opt['player_name'], 'J.Lin')
        self.assertEqual(p1_opt['player_full'], 'Jeremy Lin')
        self.assertEqual(p1_opt['label'], '#7 J.Lin')
        cached = reporter_on_off.get_scope_data(compiled['scope_store'])
        p1_row = next(r for r in cached['roster_all'] if r['player_id'] == 'p1')
        self.assertEqual(p1_row['jersey'], '7')
        self.assertEqual(p1_row['player_name'], 'J.Lin')
        self.assertEqual(p1_row['player_full'], 'Jeremy Lin')

        # Error chrome path
        with patch.object(reporter_on_off, 'schedule_chrome', return_value={'ok': False, 'message': 'boom'}):
            err_ch = reporter_on_off.on_off_chrome('PLG')
        self.assertFalse(err_ch['ok'])
        self.assertIsNone(err_ch['scope_key'])

        # Empty named teams path
        chrome_no_teams = dict(chrome_ok, team_options=[{'label': 'All Teams', 'value': 'all'}])
        with patch.object(reporter_on_off, 'schedule_chrome', return_value=chrome_no_teams):
            empty_res = reporter_on_off.compile_on_off_scope('PLG', 's1', 'REGULAR', None)
        self.assertEqual(empty_res['scope_store']['meta']['status'], 'empty')


class OnOffCardRendererTests(unittest.TestCase):
    def test_roster_and_wowy_renderer_box_score_columns_chips_grid_and_net_rtg_colors(self):
        from ui.components import to_jsonable
        from ui.tables.on_off_cards import render_roster_on_off_view, render_wowy_view
        from ui.tokens import BRAVES_BLUE_PRIMARY, INK_MUTED, INK_PRIMARY, JERSEY_MUTED, OPP_ALERT_RED

        g1 = {
            'T1': {
                ('p1', 'p2', 'p3', 'p4', 'p5'): {
                    'ids': ('p1', 'p2', 'p3', 'p4', 'p5'),
                    'duration': 600.0,
                    'own': _side(POSS=25, PTS=30),
                    'opp': _side(POSS=25, PTS=20),
                },
                ('p2', 'p3', 'p4', 'p5', 'p6'): {
                    'ids': ('p2', 'p3', 'p4', 'p5', 'p6'),
                    'duration': 500.0,
                    'own': _side(POSS=20, PTS=16),
                    'opp': _side(POSS=20, PTS=24),
                },
            },
        }
        identity = {
            'p1': {'jersey': '7', 'player_name': 'J.Lin', 'player_full': 'Jeremy Lin'},
            'p2': {'jersey': '12', 'player_name': 'K.Lee', 'player_full': 'Kevin Lee'},
        }
        roster_all, _ = aggregate_roster_on_off([g1], 'T1', 48, lambda pid: identity.get(pid, pid))
        meta = {'games_matched': 1, 'games_walked_ok': 1, 'games_skipped': 0}

        roster_view = render_roster_on_off_view(
            meta,
            roster_all,
            sort_state={'card': 'overview', 'column': 'player', 'direction': 'asc'},
        )
        spec_r = to_jsonable(roster_view)
        nodes_r = list(_walk_nodes(spec_r))
        self.assertIn('Sorted by: Player ↑', str(spec_r))

        roster_tables = [n for n in nodes_r if n.get('type') == 'Table']
        self.assertEqual(len(roster_tables), 9)
        for tbl in roster_tables:
            self.assertIn('oo-roster-table', str(tbl.get('props', {}).get('className', '')))

        jersey_tds = [
            n for n in nodes_r
            if n.get('type') == 'TableTd' and 'oo-col-jersey' in str(n.get('props', {}).get('className', ''))
        ]
        self.assertTrue(any(
            n.get('props', {}).get('children') == '7'
            and n.get('props', {}).get('style', {}).get('color') == JERSEY_MUTED
            and n.get('props', {}).get('style', {}).get('fontWeight') == 600
            and n.get('props', {}).get('style', {}).get('textAlign') == 'center'
            for n in jersey_tds
        ))
        player_tds = [
            n for n in nodes_r
            if n.get('type') == 'TableTd' and 'oo-col-player' in str(n.get('props', {}).get('className', ''))
        ]
        self.assertTrue(any(
            'braves-group-end' in str(n.get('props', {}).get('className', ''))
            and n.get('props', {}).get('style', {}).get('color') == INK_PRIMARY
            and n.get('props', {}).get('style', {}).get('fontWeight') == 700
            and n.get('props', {}).get('style', {}).get('textAlign') == 'center'
            for n in player_tds
        ))
        full_title_spans = [
            n for n in nodes_r
            if n.get('type') == 'Span' and n.get('props', {}).get('title') == 'Jeremy Lin'
        ]
        self.assertEqual(len(full_title_spans), 9)

        # WOWY renderer: chips (.oo-wowy-jersey + .oo-wowy-player-name), 5-card SimpleGrid, NetRtg colors, sort bar
        wowy_rows = aggregate_wowy_combinations(
            g1['T1'],
            ['own:p1', 'own:p2'],
            ['p1', 'p2', 'p3', 'p4', 'p5', 'p6'],
            [],
            48,
            label_map={
                'own:p1': {'label': '#7 J.Lin', 'jersey': '7', 'player_name': 'J.Lin', 'player_full': 'Jeremy Lin'},
                'own:p2': {'label': '#12 K.Lee', 'jersey': '12', 'player_name': 'K.Lee', 'player_full': 'Kevin Lee'},
            },
        )
        wowy_view = render_wowy_view(
            meta,
            ['own:p1', 'own:p2'],
            wowy_rows,
            source_kind='fives',
            sort_state={'card': 'overview', 'column': 'combination', 'direction': 'desc'},
        )
        spec_w = to_jsonable(wowy_view)
        nodes_w = list(_walk_nodes(spec_w))
        self.assertIn('Sorted by: Combination ↓', str(spec_w))
        self.assertIn('NetRtg: Blue > 0, Red < 0 (≥ 20 poss)', str(spec_w))

        grids = [n for n in nodes_w if n.get('type') == 'SimpleGrid' and 'oo-wowy-grid' in str(n.get('props', {}).get('className', ''))]
        self.assertEqual(len(grids), 1)
        self.assertEqual(grids[0]['props'].get('cols'), {'base': 1, 'lg': 2})
        card_children = grids[0]['props'].get('children', [])
        card_ids = [c.get('props', {}).get('id') for c in card_children]
        self.assertEqual(card_ids, ['oo-wowy-card-overview', 'oo-wowy-card-ff', 'oo-wowy-card-adv', 'oo-wowy-card-key', 'oo-wowy-card-basic'])
        self.assertIn('oo-wowy-card-full', str(card_children[-1].get('props', {}).get('className', '')))
        wowy_tables = [n for n in nodes_w if n.get('type') == 'Table']
        self.assertEqual(len(wowy_tables), 5)
        for tbl in wowy_tables:
            self.assertIn('oo-wowy-table', str(tbl.get('props', {}).get('className', '')))
        from pages.on_off import wowy_skeleton
        skel_cards = to_jsonable(wowy_skeleton())['props']['children']
        self.assertEqual(len(skel_cards), 5)
        self.assertIn('oo-wowy-card-full', str(skel_cards[-1].get('props', {}).get('className', '')))

        self.assertTrue(any(
            n.get('type') == 'Span'
            and n.get('props', {}).get('className') == 'oo-wowy-jersey'
            and n.get('props', {}).get('children') == '#7'
            for n in nodes_w
        ))
        self.assertTrue(any(
            n.get('type') == 'Span'
            and n.get('props', {}).get('className') == 'oo-wowy-player-name'
            and n.get('props', {}).get('children') == 'J.Lin'
            and n.get('props', {}).get('title') == 'Jeremy Lin'
            for n in nodes_w
        ))

        # NetRtg polarity styles on Overview card (positive blue, negative red, empty blank)
        overview_card = grids[0]['props']['children'][0]
        overview_tds = [n for n in _walk_nodes(overview_card) if n.get('type') == 'TableTd']
        self.assertTrue(any(
            n.get('props', {}).get('children') == '+40.0'
            and n.get('props', {}).get('style', {}).get('color') == BRAVES_BLUE_PRIMARY
            and n.get('props', {}).get('style', {}).get('fontWeight') == 700
            for n in overview_tds
        ))
        self.assertTrue(any(
            n.get('props', {}).get('children') == '-40.0'
            and n.get('props', {}).get('style', {}).get('color') == OPP_ALERT_RED
            and n.get('props', {}).get('style', {}).get('fontWeight') == 700
            for n in overview_tds
        ))
        # Sort buttons exist for combination & metrics across all 4 WOWY cards
        wowy_sort_btns = [
            n for n in nodes_w
            if n.get('type') == 'Button'
            and isinstance(n.get('props', {}).get('id'), dict)
            and n['props']['id'].get('type') == 'oo-wowy-sort-th'
        ]
        self.assertGreater(len(wowy_sort_btns), 30)
        self.assertEqual(INK_MUTED, '#64748b')


def _walk_nodes(node):
    if isinstance(node, dict):
        yield node
        for val in node.values():
            yield from _walk_nodes(val)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_nodes(item)


class OnOffPageAndAuthTests(unittest.TestCase):
    def setUp(self):
        frame_store.clear()

    def tearDown(self):
        frame_store.clear()

    def test_layout_dmc_primitives_and_no_all_teams_or_interval(self):
        from pages import on_off as on_off_page
        from ui.components import to_jsonable

        spec = to_jsonable(on_off_page.layout())
        nodes = list(_walk_nodes(spec))
        types = {n.get('type') for n in nodes if isinstance(n, dict) and n.get('type')}
        ids = {n.get('props', {}).get('id') for n in nodes if isinstance(n, dict)}

        self.assertIn('Tabs', types)
        self.assertIn('TabsPanel', types)
        self.assertIn('Switch', types)
        self.assertIn('Popover', types)
        self.assertIn('CheckboxGroup', types)
        self.assertNotIn('MultiSelect', types)
        self.assertIn('Skeleton', types)
        self.assertNotIn('Interval', types)
        self.assertIn('oo-tabs', ids)
        self.assertIn('oo-played-in', ids)
        self.assertIn('oo-wowy-popover', ids)
        self.assertIn('oo-wowy-trigger', ids)
        self.assertIn('oo-wowy-clear', ids)
        self.assertIn('oo-wowy-players', ids)
        self.assertIn('oo-intent', ids)
        self.assertIn('oo-chrome-candidate', ids)
        self.assertIn('oo-job', ids)
        self.assertIn('oo-scope-candidate', ids)
        self.assertIn('oo-scope-store', ids)
        self.assertIn('oo-wowy-sort', ids)
        self.assertIn('oo-wowy-sizer-sync', ids)

        tab_labels = [
            n.get('props', {}).get('children')
            for n in nodes
            if n.get('type') == 'TabsTab'
        ]
        self.assertEqual(tab_labels, ['Roster On/Off', 'WOWY'])

        # oo-team starts empty with value=None (no All Teams option)
        team_sel = next(n for n in nodes if n.get('props', {}).get('id') == 'oo-team')
        self.assertEqual(team_sel['props'].get('data'), [])
        self.assertIsNone(team_sel['props'].get('value'))

        # braves-clean-tabs-2 class on oo-tabs
        tabs = next(n for n in nodes if n.get('props', {}).get('id') == 'oo-tabs')
        self.assertIn('braves-clean-tabs-2', tabs['props'].get('className', ''))

    def test_on_off_callback_graph_has_no_dependency_cycles(self):
        import app
        from collections import defaultdict

        # Ensure app callback map is initialized and collect all oo-* callback edges
        edges = defaultdict(set)
        for cb in list(app.app.callback_map.values()) + list(getattr(app.app, '_inline_clientside_callbacks', [])):
            pass
        for cb_key, spec in app.app.callback_map.items():
            raw_outs = spec.get('output')
            if not isinstance(raw_outs, list):
                raw_outs = [raw_outs] if raw_outs else []
            outs = []
            for item in raw_outs:
                if isinstance(item, dict):
                    cid = item.get('id')
                    prop = item.get('property')
                else:
                    cid = getattr(item, 'component_id', None)
                    prop = getattr(item, 'component_property', None)
                if isinstance(cid, str) and cid.startswith('oo-'):
                    outs.append(f'{cid}.{prop}')
            ins = []
            for item in spec.get('inputs', []):
                cid = item.get('id') if isinstance(item, dict) else getattr(item, 'component_id', None)
                prop = item.get('property') if isinstance(item, dict) else getattr(item, 'component_property', None)
                if isinstance(cid, str) and cid.startswith('oo-'):
                    ins.append(f'{cid}.{prop}')
            for src in ins:
                for dst in outs:
                    edges[src].add(dst)

        # Standard 3-color DFS cycle detection
        color = {}

        def _dfs(node, path):
            color[node] = 1
            for nxt in edges.get(node, ()):
                if color.get(nxt) == 1:
                    raise AssertionError(f'Dependency cycle found: {" -> ".join(path + [nxt])}')
                if color.get(nxt, 0) == 0:
                    _dfs(nxt, path + [nxt])
            color[node] = 2

        for node in list(edges.keys()):
            if color.get(node, 0) == 0:
                _dfs(node, [node])

    def test_roster_and_wowy_card_contracts_tooltips_sort_and_zero_refetch(self):
        from dash import no_update
        from dash.exceptions import PreventUpdate
        from pages import on_off as on_off_page
        from synergy_inbounder.communicator import Communicator
        from ui.components import to_jsonable

        chrome = {
            'ok': True,
            'league': 'PLG',
            'season_id': 's1',
            'seasons': [{'label': '2025-26', 'value': 's1'}],
            'game_type': 'REGULAR',
            'game_types': [{'label': 'Regular', 'value': 'REGULAR'}],
            'game_type_visible': False,
            'team': 't1',
            'team_options': [
                {'label': 'All Teams', 'value': 'all'},
                {'label': '臺北富邦勇士', 'value': 't1'},
                {'label': 'Pilots', 'value': 't2'},
            ],
            'team_visible': True,
            'opponent': 't2',
            'opponent_options': [
                {'label': 'vs All Teams', 'value': 'all'},
                {'label': 'vs Pilots', 'value': 't2'},
            ],
            'opponent_width_labels': ['vs All Teams', 'vs Pilots'],
            'opponent_visible': True,
            'stadium': 'all',
            'stadium_options': [{'label': 'All Stadiums', 'value': 'all'}],
            'stadium_visible': False,
            'site': 'all',
            'stamp': 'Last Update: 12:00',
        }
        summary = {
            'fives': {
                't1': {
                    ('p1', 'p2', 'p3', 'p4', 'p5'): {
                        'ids': ('p1', 'p2', 'p3', 'p4', 'p5'),
                        'duration': 600.0,
                        'own': _side(POSS=25, PTS=30, **{'2M': 10, '2A': 15}, TOV=2, AST=8),
                        'opp': _side(POSS=25, PTS=20, **{'2M': 8, '2A': 16}, TOV=6, AST=4),
                    },
                    ('p2', 'p3', 'p4', 'p5', 'p6'): {
                        'ids': ('p2', 'p3', 'p4', 'p5', 'p6'),
                        'duration': 600.0,
                        'own': _side(POSS=25, PTS=20, **{'2M': 6, '2A': 15}, TOV=5, AST=5),
                        'opp': _side(POSS=25, PTS=30, **{'2M': 12, '2A': 16}, TOV=2, AST=9),
                    },
                },
            },
            'pairs': [
                {
                    'home_team': 't1',
                    'away_team': 't2',
                    'home': ('p1', 'p2', 'p3', 'p4', 'p5'),
                    'away': ('o1', 'o2', 'o3', 'o4', 'o5'),
                    'duration': 600.0,
                    'home_stats': _side(POSS=25, PTS=30),
                    'away_stats': _side(POSS=25, PTS=20),
                },
            ],
        }
        source = {
            'ok': True,
            'org_id': 'org-plg',
            'minutes': 48,
            'id_table': {
                'p1': 'Lin', 'p2': 'Chen', 'p3': 'Wu', 'p4': 'Ho', 'p5': 'Tsai', 'p6': 'Kuo',
                'o1': 'OppA', 'o2': 'OppB', 'o3': 'OppC', 'o4': 'OppD', 'o5': 'OppE',
                't1': '臺北富邦勇士', 't2': 'Pilots',
            },
            'games': [
                {
                    'fixture_id': 'f1', 'status': 'CONFIRMED', 'home': 't1', 'away': 't2',
                    'pbp': pd.DataFrame([{'eventType': '2pt'}]),
                },
            ],
            'cache_hits': 1,
            'pbp_ms': 5.0,
        }
        with patch.object(reporter_on_off, 'schedule_chrome', return_value=chrome), \
                patch.object(reporter_on_off, 'rotation_games', return_value=source), \
                patch.object(reporter_on_off, 'load_fixture_facts'), \
                patch.object(reporter_on_off, 'summary_for', return_value=summary):
            chrome_cand = on_off_page.apply_on_off_chrome(
                None, 'PLG', 's1', 'REGULAR', None, 't2', 'all', 'all', None,
            )
            self.assertEqual(chrome_cand['nonce'], 0)
            self.assertEqual(chrome_cand['team_value'], 't1')
            # Unchanged control values are omitted so oo_commit_chrome emits no_update
            self.assertNotIn('season_value', chrome_cand)
            self.assertNotIn('game_type_value', chrome_cand)
            self.assertNotIn('site_value', chrome_cand)
            self.assertTrue(chrome_cand['applied']['ok'])
            self.assertIn('job', chrome_cand)
            self.assertNotIn('scope_candidate', chrome_cand)

            # Stage 2 job drops stale nonce
            with self.assertRaises(PreventUpdate):
                on_off_page.run_on_off_job(chrome_cand['job'], {'nonce': 1})

            scope_cand = on_off_page.run_on_off_job(chrome_cand['job'], None)
            scope_store = dict(scope_cand['scope_store'], nonce=scope_cand['nonce'])

            # Warm LRU hit in Stage 1 skips Stage 2 (emits scope_candidate, no job)
            warm_cand = on_off_page.apply_on_off_chrome(
                {'league': 'PLG', 'season': 's1', 'game_type': 'REGULAR', 'team': 't1', 'opponent': 't2', 'stadium': 'all', 'site': 'all', 'nonce': 2, 'triggered': 'oo-site'},
                'PLG', 's1', 'REGULAR', 't1', 't2', 'all', 'all', chrome_cand['applied'],
            )
            self.assertEqual(warm_cand['nonce'], 2)
            self.assertIn('scope_candidate', warm_cand)
            self.assertNotIn('job', warm_cand)

        # Stage 1 & Stage 2 exception guards emit recoverable error alerts instead of raising
        with patch.object(on_off_page, 'on_off_chrome', side_effect=RuntimeError('boom')):
            err_cand = on_off_page.apply_on_off_chrome(
                {'league': 'PLG', 'season': 's1', 'game_type': 'REGULAR', 'team': 't1', 'opponent': 'all', 'stadium': 'all', 'site': 'all', 'nonce': 3, 'triggered': 'oo-league'},
                'PLG', 's1', 'REGULAR', 't1', 'all', 'all', 'all', None,
            )
        self.assertFalse(err_cand['applied']['ok'])
        self.assertEqual(err_cand['scope_candidate']['scope_store']['meta']['status'], 'error')

        with patch.object(on_off_page, 'compile_on_off_scope', side_effect=RuntimeError('boom')):
            err_job = on_off_page.run_on_off_job({'league': 'PLG', 'season_id': 's1', 'game_type': 'REGULAR', 'team': 't1', 'nonce': 4}, {'nonce': 4})
        self.assertEqual(err_job['scope_store']['meta']['status'], 'error')

        # sync_scope_chrome builds 2-col grid when opponent players exist, disables popover when empty, handles duplicate team names
        stamp_node, warning_node, _ref_style, hint_style, groups, disabled = on_off_page.sync_scope_chrome(scope_store)
        self.assertIn('Last Update: 12:00', str(to_jsonable(stamp_node)))
        self.assertIsNone(warning_node)
        self.assertEqual(hint_style, {'display': 'none'})
        self.assertFalse(disabled)
        self.assertEqual(to_jsonable(groups)['type'], 'SimpleGrid')

        dup_store = dict(
            scope_store,
            meta=dict(scope_store['meta'], team_name='Same', opponent_name='Same'),
        )
        _, _, _, _, dup_groups, _ = on_off_page.sync_scope_chrome(dup_store)
        self.assertIn('Same (Opp)', str(to_jsonable(dup_groups)))

        empty_store = dict(scope_store, players_own=[], players_opp=[])
        _, _, _, _, empty_groups, empty_disabled = on_off_page.sync_scope_chrome(empty_store)
        self.assertEqual(empty_groups, [])
        self.assertTrue(empty_disabled)

        # Zero refetch during Tab 1 render, Played-In toggle, sort/reset, and Tab 2 WOWY
        with patch.object(reporter_on_off, 'rotation_games', side_effect=AssertionError('must not refetch')) as rot_mock, \
                patch.object(Communicator, 'get_synergy', side_effect=AssertionError('must not call Synergy')) as http_mock:
            # Stale nonce guard prevents local click from replacing skeletons during in-flight load
            with self.assertRaises(PreventUpdate):
                on_off_page.render_tab1_roster(scope_store, False, None, [], [], 'tab-roster', None, intent={'nonce': 99})
            with self.assertRaises(PreventUpdate):
                on_off_page.render_tab2_wowy(scope_store, ['own:p1', 'own:p2'], None, [], [], 'tab-wowy', None, intent={'nonce': 99})

            # Hidden-tab scope update resets sort store cleanly
            with patch.object(on_off_page, '_triggered_id', return_value='oo-scope-store'):
                hid_sort1, hid_body1, hid_ver1 = on_off_page.render_tab1_roster(
                    scope_store, False, None, [], [], 'tab-wowy',
                    {'card': 'overview', 'column': 'player', 'direction': 'asc'},
                )
                self.assertIsNone(hid_sort1)
                self.assertIs(hid_body1, no_update)
                self.assertIs(hid_ver1, no_update)
                hid_sort2, hid_body2, hid_ver2 = on_off_page.render_tab2_wowy(
                    scope_store, ['own:p1', 'own:p2'], None, [], [], 'tab-roster',
                    {'card': 'overview', 'column': 'combination', 'direction': 'desc'},
                )
                self.assertIsNone(hid_sort2)
                self.assertIs(hid_body2, no_update)
                self.assertIs(hid_ver2, no_update)

            sort_out, body1, ver1 = on_off_page.render_tab1_roster(scope_store, False, None, [], [], 'tab-roster', None)
            self.assertIs(sort_out, no_update)
            self.assertIsInstance(ver1, str)
            self.assertTrue(ver1)
            self.assertEqual(ver1, on_off_page._oo_tab_fingerprint(scope_store, 'tab-roster', played_in=False))

            spec1 = to_jsonable(body1)
            nodes1 = list(_walk_nodes(spec1))
            tables1 = [n for n in nodes1 if n.get('type') == 'Table']
            self.assertEqual(len(tables1), 9)
            buttons1 = [n for n in nodes1 if n.get('type') == 'Button' and 'ts-sort-hit' in str(n.get('props', {}).get('className', ''))]
            self.assertGreater(len(buttons1), 20)
            spans_with_title = [
                n for n in nodes1
                if n.get('type') == 'Span' and n.get('props', {}).get('title') == 'Lin'
            ]
            self.assertGreater(len(spans_with_title), 0)
            self.assertEqual(
                [n for n in nodes1 if n.get('type') == 'Span' and 'On:' in str(n.get('props', {}).get('title', ''))],
                [],
            )
            group_end_tds = [
                n for n in nodes1
                if n.get('type') == 'TableTd' and 'braves-group-end' in str(n.get('props', {}).get('className', ''))
            ]
            self.assertGreater(len(group_end_tds), 0)

            # Toggle Played-In Games Only -> zero refetch
            sort_out2, _, _ = on_off_page.render_tab1_roster(scope_store, True, None, [], [], 'tab-roster', None)
            self.assertIs(sort_out2, no_update)

            # Sort click & Reset click via mocked trigger helpers -> zero refetch
            with patch.object(on_off_page, '_triggered_list', return_value=[{'value': 1}]), \
                    patch.object(on_off_page, '_triggered_id', return_value={'type': 'oo-sort-th', 'card': 'overview', 'column': 'overview.ortg.diff'}):
                new_sort, sorted_body, _ = on_off_page.render_tab1_roster(scope_store, False, None, [1], [], 'tab-roster', None)
            self.assertEqual(new_sort, {'card': 'overview', 'column': 'overview.ortg.diff', 'direction': 'desc'})
            self.assertIn('Sorted by: Overview · ORtg Diff ↓', str(to_jsonable(sorted_body)))

            with patch.object(on_off_page, '_triggered_list', return_value=[{'value': 1}]), \
                    patch.object(on_off_page, '_triggered_id', return_value={'type': 'oo-sort-reset', 'index': 0}):
                reset_sort, _, _ = on_off_page.render_tab1_roster(scope_store, False, None, [], [1], 'tab-roster', new_sort)
            self.assertIsNone(reset_sort)

            # Tab 2 WOWY (<2 players -> prompt; 2 own -> fives; 1 own + 1 opp -> pairs; sort + reset)
            w_sort_prompt, prompt_view, ver_w = on_off_page.render_tab2_wowy(scope_store, ['own:p1'], None, active_tab='tab-wowy')
            self.assertIs(w_sort_prompt, no_update)
            self.assertIsInstance(ver_w, str)
            self.assertTrue(ver_w)
            self.assertEqual(ver_w, on_off_page._oo_tab_fingerprint(scope_store, 'tab-wowy', selected_values=['own:p1']))
            self.assertIn(reporter_on_off.EMPTY_WOWY_SELECT, str(to_jsonable(prompt_view)))

            w_sort_own, wowy_own, _ = on_off_page.render_tab2_wowy(scope_store, ['own:p1', 'own:p2'], None, active_tab='tab-wowy')
            self.assertIs(w_sort_own, no_update)
            nodes_wowy = list(_walk_nodes(to_jsonable(wowy_own)))
            self.assertEqual(len([n for n in nodes_wowy if n.get('type') == 'Table']), 5)

            _, wowy_pairs, _ = on_off_page.render_tab2_wowy(scope_store, ['own:p1', 'opp:o1'], None, active_tab='tab-wowy')
            self.assertIn('5v5 overlaps', str(to_jsonable(wowy_pairs)))

            with patch.object(on_off_page, '_triggered_list', return_value=[{'value': 1}]), \
                    patch.object(on_off_page, '_triggered_id', return_value={'type': 'oo-wowy-sort-th', 'card': 'overview', 'column': 'overview.net_rtg'}):
                new_w_sort, wowy_sorted, _ = on_off_page.render_tab2_wowy(scope_store, ['own:p1', 'own:p2'], None, [1], [], 'tab-wowy', None)
            self.assertEqual(new_w_sort, {'card': 'overview', 'column': 'overview.net_rtg', 'direction': 'desc'})
            self.assertIn('Sorted by: Overview · NetRtg ↓', str(to_jsonable(wowy_sorted)))

            with patch.object(on_off_page, '_triggered_list', return_value=[{'value': 1}]), \
                    patch.object(on_off_page, '_triggered_id', return_value={'type': 'oo-wowy-sort-reset', 'index': 0}):
                reset_w_sort, _, _ = on_off_page.render_tab2_wowy(scope_store, ['own:p1', 'own:p2'], None, [], [1], 'tab-wowy', new_w_sort)
            self.assertIsNone(reset_w_sort)

            self.assertEqual(rot_mock.call_count, 0)
            self.assertEqual(http_mock.call_count, 0)

    def test_auth_gate_restricts_on_off_to_admin_and_blocks_member_and_demoted(self):
        import os
        import tempfile
        import time

        from dash import no_update
        from dash.exceptions import PreventUpdate
        from starlette.testclient import TestClient

        import app
        import pages.on_off as on_off_page
        from auth.config import load_config
        from auth.cookie import COOKIE_NAME, sign_session
        from auth.current import Principal, reset, set_principal
        from auth.gate import is_public_path
        from auth.guard import DENIAL_MESSAGE, is_admin
        from auth.policy import LOCKED_ADMIN
        from auth.store import connect_path
        from synergy_inbounder.communicator import Communicator
        from synergy_reporter import on_off as reporter_on_off
        from ui.components import to_jsonable

        self.assertFalse(is_public_path('/on-off'))
        cfg = load_config()
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, 'auth.db')
            store = connect_path(db_path, bootstrap={LOCKED_ADMIN})
            store.add_user(LOCKED_ADMIN, 'member@example.com', 'member')

            # Direct layout and all 5 server callbacks fail closed for member
            member_tok = set_principal(Principal('member@example.com', 'member', int(time.time())))
            try:
                self.assertFalse(is_admin())
                denied_layout = str(to_jsonable(on_off_page.layout()))
                self.assertIn(DENIAL_MESSAGE, denied_layout)
                self.assertNotIn('oo-tabs', denied_layout)
                self.assertNotIn('oo-scope-store', denied_layout)

                with patch.object(reporter_on_off, 'on_off_chrome', side_effect=AssertionError('must not run')), \
                        patch.object(reporter_on_off, 'compile_on_off_scope', side_effect=AssertionError('must not run')), \
                        patch.object(Communicator, 'get_synergy', side_effect=AssertionError('must not call Synergy')):
                    chrome_cand = on_off_page.apply_on_off_chrome(
                        {'nonce': 3}, 'PLG', None, None, None, 'all', 'all', 'all', None,
                    )
                    self.assertEqual(chrome_cand['nonce'], 3)
                    self.assertEqual(chrome_cand['scope_candidate']['scope_store']['meta']['status'], 'error')
                    self.assertEqual(chrome_cand['scope_candidate']['scope_store']['meta']['message'], DENIAL_MESSAGE)
                    self.assertEqual(chrome_cand['scope_candidate']['scope_store']['players_own'], [])

                    job_cand = on_off_page.run_on_off_job({'nonce': 4, 'league': 'PLG'}, intent={'nonce': 4})
                    self.assertEqual(job_cand['nonce'], 4)
                    self.assertEqual(job_cand['scope_store']['meta']['status'], 'error')
                    self.assertEqual(job_cand['scope_store']['meta']['message'], DENIAL_MESSAGE)

                    with self.assertRaises(PreventUpdate):
                        on_off_page.sync_scope_chrome({'meta': {'status': 'ok'}})

                    with self.assertRaises(PreventUpdate):
                        on_off_page.refresh_on_off_season(1, 'PLG', 's1', 0)

                    s1, b1, v1 = on_off_page.render_tab1_roster({'meta': {'status': 'ok'}}, False, None, [], [], 'tab-roster', None)
                    self.assertIs(s1, no_update)
                    self.assertIs(v1, no_update)
                    self.assertIn(DENIAL_MESSAGE, str(to_jsonable(b1)))

                    s2, b2, v2 = on_off_page.render_tab2_wowy({'meta': {'status': 'ok'}}, ['own:p1', 'own:p2'], None, active_tab='tab-wowy')
                    self.assertIs(s2, no_update)
                    self.assertIs(v2, no_update)
                    self.assertIn(DENIAL_MESSAGE, str(to_jsonable(b2)))
            finally:
                reset(member_tok)

            # Missing principal with configured AUTH_DB_PATH fails closed
            none_tok = set_principal(None)
            try:
                configured = type(cfg)(
                    cfg.session_secret, cfg.public_base_url, cfg.https_only,
                    cfg.bootstrap, db_path, False,
                )
                with patch('auth.guard.load_config', return_value=configured):
                    self.assertFalse(is_admin())
                    self.assertIn(DENIAL_MESSAGE, str(to_jsonable(on_off_page.layout())))
            finally:
                reset(none_tok)

            # End-to-end ASGI: anonymous 303, member hidden from navbar + denied on forged POST,
            # mid-session demotion takes effect immediately, admin allowed.
            with patch('auth.gate.get_store', return_value=store):
                with TestClient(app.server, base_url=cfg.public_base_url, follow_redirects=False) as client:
                    anon = client.get('/on-off')
                    self.assertEqual(anon.status_code, 303)
                    self.assertEqual(anon.headers.get('location'), '/login?next=%2Fon-off')

                    # Cookie claims role='admin' but live auth.db says 'member' (mid-session demotion)
                    demoted_cookie = sign_session(
                        {'email': 'member@example.com', 'role': 'admin', 'issued_at': int(time.time())},
                        cfg.session_secret,
                    )
                    layout_resp = client.get('/_dash-layout', cookies={COOKIE_NAME: demoted_cookie})
                    self.assertEqual(layout_resp.status_code, 200)
                    self.assertNotIn('app-section-on-off', layout_resp.text)

                    # Forged POST /_dash-update-component targeting apply_on_off_chrome returns denial, zero data
                    forged = client.post(
                        '/_dash-update-component',
                        cookies={COOKIE_NAME: demoted_cookie},
                        headers={'Origin': cfg.public_base_url, 'Sec-Fetch-Site': 'same-origin'},
                        json={
                            'output': 'oo-chrome-candidate.data',
                            'outputs': {'id': 'oo-chrome-candidate', 'property': 'data'},
                            'inputs': [{'id': 'oo-intent', 'property': 'data', 'value': {'nonce': 1}}],
                            'changedPropIds': ['oo-intent.data'],
                            'state': [
                                {'id': 'oo-league', 'property': 'value', 'value': 'PLG'},
                                {'id': 'oo-season', 'property': 'value', 'value': None},
                                {'id': 'oo-game-type', 'property': 'value', 'value': None},
                                {'id': 'oo-team', 'property': 'value', 'value': None},
                                {'id': 'oo-opponent', 'property': 'value', 'value': 'all'},
                                {'id': 'oo-stadium', 'property': 'value', 'value': 'all'},
                                {'id': 'oo-site', 'property': 'value', 'value': 'all'},
                                {'id': 'oo-applied', 'property': 'data', 'value': None},
                            ],
                        },
                    )
                    self.assertEqual(forged.status_code, 200)
                    body = forged.json()
                    cand = body['response']['oo-chrome-candidate']['data']
                    self.assertEqual(cand['scope_candidate']['scope_store']['meta']['status'], 'error')
                    self.assertEqual(cand['scope_candidate']['scope_store']['meta']['message'], DENIAL_MESSAGE)
                    self.assertEqual(cand['scope_candidate']['scope_store']['players_own'], [])

                    admin_cookie = sign_session(
                        {'email': LOCKED_ADMIN, 'role': 'admin', 'issued_at': int(time.time())},
                        cfg.session_secret,
                    )
                    admin_layout = client.get('/_dash-layout', cookies={COOKIE_NAME: admin_cookie})
                    self.assertEqual(admin_layout.status_code, 200)
                    self.assertIn('app-section-on-off', admin_layout.text)
                    admin_page = client.get('/on-off', cookies={COOKIE_NAME: admin_cookie})
                    self.assertEqual(admin_page.status_code, 200)

    def test_tab_version_stores_are_split_and_single_owner(self):
        import app
        from pages import on_off as on_off_page
        from ui.components import to_jsonable

        with patch.object(on_off_page, 'is_admin', return_value=True):
            nodes = list(_walk_nodes(to_jsonable(on_off_page.layout())))
        stores_by_id = {
            n.get('props', {}).get('id'): n.get('props', {})
            for n in nodes
            if isinstance(n, dict) and n.get('type') == 'Store' and n.get('props', {}).get('id')
        }
        all_ids = {
            n.get('props', {}).get('id')
            for n in nodes
            if isinstance(n, dict) and n.get('props', {}).get('id')
        }
        self.assertNotIn('oo-tab-versions', all_ids)
        for store_id in ('oo-tab1-version', 'oo-tab2-version'):
            self.assertIn(store_id, stores_by_id)
            self.assertEqual(stores_by_id[store_id].get('data'), '')
            self.assertEqual(stores_by_id[store_id].get('storage_type'), 'memory')

        tab1_owner_keys = [
            key for key in app.app.callback_map
            if 'oo-tab1-version.data' in key
        ]
        tab2_owner_keys = [
            key for key in app.app.callback_map
            if 'oo-tab2-version.data' in key
        ]
        self.assertEqual(len(tab1_owner_keys), 1)
        self.assertEqual(len(tab2_owner_keys), 1)
        self.assertNotIn('oo-tab1-version.data@', tab1_owner_keys[0])
        self.assertNotIn('oo-tab2-version.data@', tab2_owner_keys[0])
        self.assertFalse(any('oo-tab-versions' in key for key in app.app.callback_map))

        router_key = '..oo-tab1-fetch.data...oo-tab2-fetch.data..'
        self.assertIn(router_key, app.app.callback_map)
        router_state = {
            (item.get('id'), item.get('property'))
            for item in app.app.callback_map[router_key].get('state', [])
            if isinstance(item, dict)
        }
        self.assertIn(('oo-tab1-version', 'data'), router_state)
        self.assertIn(('oo-tab2-version', 'data'), router_state)
        self.assertNotIn(('oo-tab-versions', 'data'), router_state)


if __name__ == '__main__':
    unittest.main()
