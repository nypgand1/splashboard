import unittest
from unittest.mock import patch

import pandas as pd

from synergy_inbounder.parser import Parser
from synergy_reporter.post_game_report import PostGameReport


def _bundle():
    team_stats = pd.DataFrame([
        {'entityId': 'home', 'fieldGoalsAttempted': 50},
    ])
    periods = pd.DataFrame([
        {'entityId': 'home', 'periodId': 1, 'points': 20, 'foulsTotal': 3, 'timeoutsUsed': 1},
        {'entityId': 'home', 'periodId': 11, 'points': 8, 'foulsTotal': 1, 'timeoutsUsed': 0},
        {'entityId': 'away', 'periodId': 1, 'points': 18, 'foulsTotal': 2, 'timeoutsUsed': 0},
        {'entityId': 'away', 'periodId': 11, 'points': 10, 'foulsTotal': 2, 'timeoutsUsed': 1},
    ])
    players = pd.DataFrame([
        {'entityId': 'home', 'personId': 'p1', 'starter': True},
    ])
    return (
        team_stats,
        periods,
        players,
        {'home': ['p1'], 'away': []},
        pd.DataFrame(),
        {'home': 'Braves', 'away': 'Visitors', 'p1': 'Starter'},
        [],
        pd.DataFrame(),
    )


class PeriodTableTests(unittest.TestCase):
    def test_period_columns_use_official_labels(self):
        with patch.object(Parser, 'parse_game_bundle', return_value=_bundle()):
            report = PostGameReport('game-1')
        pts = report.get_period_team_pts_df()
        self.assertIn('1Q', pts.columns)
        self.assertIn('OT', pts.columns)
        self.assertIn('Total', pts.columns)
        braves = pts[pts['Team'] == 'Braves'].iloc[0]
        self.assertEqual(braves['1Q'], 20)
        self.assertEqual(braves['OT'], 8)
        self.assertEqual(braves['Total'], 28)


class MinutesFormatTests(unittest.TestCase):
    def test_pt_duration_becomes_mmss(self):
        from synergy_reporter.post_game_report import minutes_to_mmss
        self.assertEqual(minutes_to_mmss('PT38M12S'), '38:12')
        self.assertEqual(minutes_to_mmss('PT0M05S'), '0:05')
        self.assertEqual(minutes_to_mmss('PT12M'), '12:00')
        self.assertEqual(minutes_to_mmss('PT00M30.4S'), '0:30')
        self.assertEqual(minutes_to_mmss(None), '')
        self.assertNotIn('PT', minutes_to_mmss('PT38M12S'))

    def test_team_stats_min_column_is_mmss(self):
        team_stats = pd.DataFrame([{
            'entityId': 'home',
            'minutes': 'PT38M12S',
            'pointsTwoMade': 10,
            'pointsTwoAttempted': 20,
            'pointsTwoPercentage': 50.0,
            'pointsThreeMade': 5,
            'pointsThreeAttempted': 15,
            'pointsThreePercentage': 33.3,
            'freeThrowsMade': 8,
            'freeThrowsAttempted': 10,
            'freeThrowsPercentage': 80.0,
            'reboundsOffensive': 8,
            'reboundsDefensive': 20,
            'rebounds': 28,
            'assists': 18,
            'turnovers': 12,
            'steals': 6,
            'blocks': 3,
            'foulsTotal': 19,
            'points': 90,
        }])
        players = pd.DataFrame([{
            'entityId': 'home',
            'personId': 'p1',
            'minutes': 'PT32M04S',
            'plusMinus': 5,
            'pointsTwoMade': 4,
            'pointsTwoAttempted': 8,
            'pointsTwoPercentage': 50.0,
            'pointsThreeMade': 1,
            'pointsThreeAttempted': 4,
            'pointsThreePercentage': 25.0,
            'freeThrowsMade': 2,
            'freeThrowsAttempted': 2,
            'freeThrowsPercentage': 100.0,
            'reboundsOffensive': 1,
            'reboundsDefensive': 4,
            'rebounds': 5,
            'assists': 3,
            'turnovers': 2,
            'steals': 1,
            'blocks': 0,
            'foulsTotal': 2,
            'points': 13,
            'fieldGoalsEffectivePercentage': 50.0,
            'usageRate': 20.0,
            'plus': 20,
            'minus': 15,
            'starter': True,
        }])
        bundle = (
            team_stats,
            pd.DataFrame([{'entityId': 'home', 'periodId': 1, 'points': 20}]),
            players,
            {'home': ['p1']},
            pd.DataFrame(),
            {'home': 'Braves', 'p1': 'Starter'},
            [],
            pd.DataFrame(),
        )
        with patch.object(Parser, 'parse_game_bundle', return_value=bundle):
            report = PostGameReport('game-1')
        team = report.get_team_stats_df()
        self.assertEqual(team.iloc[0]['Min'], '38:12')
        self.assertNotIn('PT', str(team.iloc[0]['Min']))
        players_out = report._get_player_stats_df_dict()['Braves']
        self.assertEqual(players_out.iloc[0]['Min'], '32:04')


class ShotPctDisplayTests(unittest.TestCase):
    def test_blank_when_no_attempts(self):
        from synergy_reporter.post_game_report import efg_pct_display, shot_pct_display
        self.assertEqual(shot_pct_display(0, 0), '')
        self.assertEqual(shot_pct_display('', ''), '')
        self.assertEqual(efg_pct_display(0, 0, 0, 0), '')

    def test_zero_made_with_attempts_is_zero_pct(self):
        from synergy_reporter.post_game_report import efg_pct_display, shot_pct_display
        self.assertEqual(shot_pct_display(0, 5), '.000')
        self.assertEqual(shot_pct_display('', 4), '.000')
        self.assertEqual(efg_pct_display(0, 3, 0, 2), '0.0%')
        self.assertEqual(efg_pct_display(0, 4, 0, 0), '0.0%')

    def test_made_keeps_source_percentage(self):
        from synergy_reporter.post_game_report import efg_pct_display, shot_pct_display
        self.assertEqual(shot_pct_display(2, 4, 50.0), '.500')
        self.assertEqual(efg_pct_display(2, 4, 0, 0, 50.0), '50.0%')

    def test_player_zero_made_fills_group_pct(self):
        team_stats = pd.DataFrame([{'entityId': 'home', 'minutes': 'PT38M12S'}])
        players = pd.DataFrame([{
            'entityId': 'home',
            'personId': 'p1',
            'minutes': 'PT12M00S',
            'participated': True,
            'plusMinus': -2,
            'pointsTwoMade': 0,
            'pointsTwoAttempted': 5,
            'pointsTwoPercentage': 0.0,
            'pointsThreeMade': 0,
            'pointsThreeAttempted': 3,
            'pointsThreePercentage': 0.0,
            'freeThrowsMade': 0,
            'freeThrowsAttempted': 2,
            'freeThrowsPercentage': 0.0,
            'reboundsOffensive': 0,
            'reboundsDefensive': 1,
            'rebounds': 1,
            'assists': 0,
            'turnovers': 0,
            'steals': 0,
            'blocks': 0,
            'foulsTotal': 1,
            'points': 0,
            'fieldGoalsEffectivePercentage': 0.0,
            'usageRate': 10.0,
            'plus': 4,
            'minus': 6,
            'starter': False,
        }])
        bundle = (
            team_stats,
            pd.DataFrame([{'entityId': 'home', 'periodId': 1, 'points': 20}]),
            players,
            {'home': []},
            pd.DataFrame(),
            {'home': 'Braves', 'p1': 'Bench'},
            [],
            pd.DataFrame(),
        )
        with patch.object(Parser, 'parse_game_bundle', return_value=bundle):
            report = PostGameReport('game-1')
        row = report._get_player_stats_df_dict()['Braves'].iloc[0]
        self.assertEqual(row['2M'], '')
        self.assertEqual(row['2A'], 5)
        self.assertEqual(row['2FG%'], '.000')
        self.assertEqual(row['3M'], '')
        self.assertEqual(row['3A'], 3)
        self.assertEqual(row['3FG%'], '.000')
        self.assertEqual(row['FTM'], '')
        self.assertEqual(row['FTA'], 2)
        self.assertEqual(row['FT%'], '.000')
        self.assertEqual(row['eFG%'], '0.0%')

    def test_player_nan_counts_blank_instead_of_raising(self):
        missing = float('nan')
        team_stats = pd.DataFrame([{'entityId': 'home', 'minutes': 'PT38M12S'}])
        players = pd.DataFrame([{
            'entityId': 'home',
            'personId': 'p1',
            'minutes': 'PT12M00S',
            'participated': True,
            'plusMinus': missing,
            'pointsTwoMade': missing,
            'pointsTwoAttempted': missing,
            'pointsThreeMade': 2,
            'pointsThreeAttempted': 4,
            'freeThrowsMade': missing,
            'freeThrowsAttempted': missing,
            'reboundsOffensive': missing,
            'reboundsDefensive': missing,
            'rebounds': missing,
            'assists': missing,
            'turnovers': missing,
            'steals': missing,
            'blocks': missing,
            'foulsTotal': missing,
            'foulsDrawn': missing,
            'points': missing,
            'plus': missing,
            'minus': missing,
            'starter': True,
        }])
        bundle = (
            team_stats,
            pd.DataFrame([{'entityId': 'home', 'periodId': 1, 'points': 20}]),
            players,
            {'home': ['p1']},
            pd.DataFrame(),
            {'home': 'Braves', 'p1': 'Starter'},
            [],
            pd.DataFrame(),
        )
        with patch.object(Parser, 'parse_game_bundle', return_value=bundle):
            report = PostGameReport('game-1')
        row = report._get_player_stats_df_dict()['Braves'].iloc[0]
        self.assertEqual(row['2M'], '')
        self.assertEqual(row['2A'], '')
        self.assertEqual(row['3M'], 2)
        self.assertEqual(row['3A'], 4)
        self.assertEqual(row['PTS'], '')
        self.assertEqual(row['PM'], '0-0')


class EmptyReportFrameTests(unittest.TestCase):
    def test_empty_periods_team_stats_and_pbp_views(self):
        from synergy_reporter.post_game_report import (
            KEY_STATS_OUTPUT_COLS,
            PBP_VIEW_OUTPUT_COLS,
        )

        report = PostGameReport.__new__(PostGameReport)
        report.team_stats_df = pd.DataFrame()
        report.team_stats_periods_df = pd.DataFrame()
        report.player_stats_df = pd.DataFrame()
        report.player_stats_periods_df = pd.DataFrame()
        report.playbyplay_df = pd.DataFrame()
        report.starter_dict = {}
        report.id_table = {'home': 'Braves'}
        report.roster = []

        self.assertEqual(list(report.get_period_team_pts_df().columns), ['Team'])
        self.assertEqual(list(report.get_period_team_fouls_df().columns), ['Team'])
        self.assertEqual(list(report.get_period_team_timeout_df().columns), ['Team'])
        self.assertEqual(list(report.get_team_key_stats_df().columns), KEY_STATS_OUTPUT_COLS)
        self.assertEqual(report._get_player_stats_df_dict(), {})
        self.assertEqual(report.get_player_box_score_summary_json_dict(), {})
        self.assertEqual(len(report._possession_totals(pd.DataFrame(), None)), 0)
        missing_col = report._possession_totals(pd.DataFrame([{'foo': 1}]), None)
        self.assertEqual(missing_col.tolist(), [0.0])

        pbp = report._build_play_by_play_view()
        self.assertEqual(list(pbp.columns), PBP_VIEW_OUTPUT_COLS)
        self.assertTrue(pbp.empty)

        report_missing_col = PostGameReport.__new__(PostGameReport)
        report_missing_col.id_table = {'home': 'Braves', 'p1': 'Lin'}
        report_missing_col.roster = []
        report_missing_col.starter_dict = {}
        report_missing_col.playbyplay_df = pd.DataFrame([
            {'periodId': 1, 'clock': 'PT10M00S', 'sequence': 1, 'entityId': 'home',
             'personId': 'p1', 'eventType': '2pt', 'subType': 'jump', 'success': 1,
             'scores': {'home': 2}, 'timestamp': 't0', 'options': None},
        ])
        pbp_missing = report_missing_col._build_play_by_play_view()
        self.assertIn('Braves', pbp_missing.columns)
