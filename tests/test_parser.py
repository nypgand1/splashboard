import unittest
from unittest.mock import patch

import pandas as pd

from synergy_inbounder.parser import Parser
from synergy_inbounder.player_minutes_log import reset_player_minutes_log


def _empty_stats():
    return {'data': []}


def _team_stats():
    return {'data': [{'entityId': 'home', 'statistics': {'points': 0}}]}


def _player_stats():
    return {'data': [{
        'personId': 'p1',
        'entityId': 'home',
        'starter': False,
        'participated': True,
        'shirtNumber': '99',
        'statistics': {'points': 0},
    }]}


def _player_periods():
    return {'data': [{
        'entityId': 'home',
        'personId': 'p1',
        'periodId': 1,
        'statistics': {'points': 4},
    }]}


class PbpFrameTests(unittest.TestCase):
    def test_missing_columns_are_filled(self):
        df = Parser._pbp_df_from_json({'data': [{'periodId': 1}]})
        for col in ['entityId', 'personId', 'eventType', 'subType', 'clock', 'scores', 'x', 'y']:
            self.assertIn(col, df.columns)
        self.assertEqual(len(df), 1)
        self.assertEqual(df.iloc[0]['periodId'], 1)

    def test_shot_coordinates_are_kept(self):
        df = Parser._pbp_df_from_json({'data': [{
            'eventType': '2pt', 'x': 12.5, 'y': 40, 'periodId': 1,
        }]})
        self.assertEqual(df.iloc[0]['x'], 12.5)
        self.assertEqual(df.iloc[0]['y'], 40)
        self.assertEqual(df.iloc[0]['eventType'], '2pt')

    def test_empty_payload_returns_empty_frame(self):
        df = Parser._pbp_df_from_json({'data': []})
        self.assertTrue(df.empty)
        self.assertIn('clock', df.columns)


class SeasonListTests(unittest.TestCase):
    def test_flattens_home_and_away_competitors(self):
        payload = {'data': [{
            'startTimeLocal': '2026-01-01T19:00:00',
            'startTimeUTC': '2026-01-01T11:00:00Z',
            'fixtureId': 'g1',
            'fixtureType': 'REGULAR',
            'venueId': 'v1',
            'status': 'FINISHED',
            'competitors': [
                {'entityId': 'home', 'isHome': True, 'score': 80},
                {'entityId': 'away', 'isHome': False, 'score': 70},
            ],
        }]}
        with patch(
            'synergy_inbounder.parser.Communicator.get_season_game_list',
            return_value=payload,
        ):
            df = Parser._load_season_game_list_df('org', 'season')
        self.assertEqual(list(df.columns), [
            'startTimeLocal', 'startTimeUTC', 'fixtureId', 'fixtureType',
            'venueId', 'status', 'teamIdHome', 'teamScoreHome',
            'teamIdAway', 'teamScoreAway',
        ])
        self.assertEqual(df.iloc[0]['startTimeUTC'], '2026-01-01T11:00:00Z')
        self.assertEqual(df.iloc[0]['teamIdHome'], 'home')
        self.assertEqual(df.iloc[0]['teamScoreHome'], 80)
        self.assertEqual(df.iloc[0]['teamIdAway'], 'away')
        self.assertEqual(df.iloc[0]['teamScoreAway'], 70)

    def test_handles_empty_missing_score_and_ambiguous_competitors(self):
        with patch(
            'synergy_inbounder.parser.Communicator.get_season_game_list',
            return_value={'data': []},
        ):
            empty_df = Parser._load_season_game_list_df('org', 'season')
        self.assertTrue(empty_df.empty)
        self.assertIn('startTimeUTC', empty_df.columns)
        self.assertEqual(len(empty_df.columns), 10)

        payload = {'data': [
            {
                'startTimeLocal': '2026-01-02T19:00:00',
                'fixtureId': 'g-ambig-true',
                'competitors': [
                    {'entityId': 't1', 'isHome': True},
                    {'entityId': 't2', 'isHome': True, 'score': 55},
                ],
            },
            {
                'startTimeLocal': '2026-01-03T19:00:00',
                'fixtureId': 'g-ambig-false',
                'competitors': [
                    {'entityId': 'a0', 'isHome': False},
                    {'entityId': 'h1', 'isHome': False},
                ],
            },
            {
                'startTimeLocal': '2026-01-04T19:00:00',
                'fixtureId': 'g-one',
                'competitors': [{'entityId': 'solo', 'isHome': False}],
            },
        ]}
        with patch(
            'synergy_inbounder.parser.Communicator.get_season_game_list',
            return_value=payload,
        ):
            df = Parser._load_season_game_list_df('org', 'season')
        self.assertEqual(df.iloc[0]['teamIdHome'], 't1')
        self.assertEqual(df.iloc[0]['teamIdAway'], 't2')
        self.assertTrue(pd.isna(df.iloc[0]['teamScoreHome']))
        self.assertEqual(df.iloc[1]['teamIdHome'], 'h1')
        self.assertEqual(df.iloc[1]['teamIdAway'], 'a0')
        self.assertEqual(df.iloc[2]['teamIdAway'], 'solo')
        self.assertIsNone(df.iloc[2]['teamIdHome'])

    def test_stats_from_json_handles_none_statistics(self):
        team_df, period_df, player_df, starters = Parser._stats_from_json(
            {'data': [{'entityId': 'home', 'statistics': None}]},
            {'data': [{'entityId': 'home', 'periodId': 1, 'statistics': None}]},
            {'data': []},
        )
        self.assertEqual(team_df.iloc[0]['entityId'], 'home')
        self.assertEqual(period_df.iloc[0]['entityId'], 'home')
        self.assertEqual(int(period_df.iloc[0]['periodId']), 1)
        self.assertTrue(player_df.empty)
        self.assertEqual(starters['home'], [])


class ParseGameBundleTests(unittest.TestCase):
    def setUp(self):
        from synergy_inbounder.runtime_cache import clear_runtime_caches
        clear_runtime_caches()
    def _run_bundle(self, live_flag):
        seen = []

        def record(name, payload):
            def _call(org_id, game_id, live=True, *args, **kwargs):
                seen.append((name, live))
                return payload
            return _call

        def roster(org_id, game_id, fixture_status=None):
            seen.append(('roster', None))
            return {'data': [{
                'personId': 'p1',
                'entityId': 'home',
                'starter': True,
                'bib': '10',
            }]}

        with patch(
            'synergy_inbounder.parser.should_use_live_endpoints',
            return_value=live_flag,
        ), patch.object(Parser, 'parse_id_tables', return_value={'home': 'Home'}), \
                patch(
                    'synergy_inbounder.parser.Communicator.get_game_team_stats_synergy',
                    side_effect=record('team', _team_stats()),
                ), patch(
                    'synergy_inbounder.parser.Communicator.get_game_team_stats_periods_synergy',
                    side_effect=record('periods', _empty_stats()),
                ), patch(
                    'synergy_inbounder.parser.Communicator.get_game_player_stats_synergy',
                    side_effect=record('player', _player_stats()),
                ), patch(
                    'synergy_inbounder.parser.Communicator.get_game_player_stats_periods_synergy',
                    side_effect=record('player_periods', _player_periods()),
                ), patch(
                    'synergy_inbounder.parser.Communicator.get_game_play_by_play_synergy',
                    side_effect=lambda org, game, period_id=None, live=True, fixture_status=None: (
                        seen.append(('pbp', live)) or _empty_stats()
                    ),
                ), patch(
                    'synergy_inbounder.parser.Communicator.get_fixture_roster_synergy',
                    side_effect=roster,
                ):
            result = Parser.parse_game_bundle('org', 'game-1')
        return seen, result

    def test_finished_games_request_official_routes(self):
        seen, _result = self._run_bundle(False)
        live_calls = [live for name, live in seen if name != 'roster']
        self.assertTrue(live_calls)
        self.assertTrue(all(live is False for live in live_calls))
        self.assertIn(('roster', None), seen)

    def test_live_games_request_live_routes(self):
        seen, _result = self._run_bundle(True)
        live_calls = [live for name, live in seen if name != 'roster']
        self.assertTrue(all(live is True for live in live_calls))

    def test_live_bundle_logs_player_minutes_and_a_finished_bundle_does_not(self):
        with self.assertLogs('synergy.live.minutes', level='INFO') as caught:
            self._run_bundle(True)
        self.assertTrue(any('player-minutes' in line and 'route=live' in line for line in caught.output))
        reset_player_minutes_log()
        with self.assertNoLogs('synergy.live.minutes', level='INFO'):
            self._run_bundle(False)

    def test_fixture_roster_supplies_bib_and_starters(self):
        _seen, result = self._run_bundle(False)
        _team, _periods, _player, starter_dict, pbp_df, id_table, roster, player_periods = result
        self.assertTrue(pbp_df.empty)
        self.assertEqual(id_table['home'], 'Home')
        self.assertEqual(roster[0]['shirtNumber'], '10')
        self.assertTrue(roster[0]['starter'])
        self.assertEqual(starter_dict.get('home'), ['p1'])
        self.assertEqual(int(player_periods.iloc[0]['periodId']), 1)
        self.assertEqual(player_periods.iloc[0]['points'], 4)

    def _bundle(self, live_flag, **failures):
        from synergy_inbounder.communicator import SynergyAuthError

        def maybe(name, payload):
            def _call(*_args, **_kwargs):
                failure = failures.get(name)
                if failure == 'auth':
                    raise SynergyAuthError('401')
                if failure == 'down':
                    raise RuntimeError('down')
                return payload
            return _call

        with patch(
            'synergy_inbounder.parser.should_use_live_endpoints',
            return_value=live_flag,
        ), patch.object(Parser, 'parse_id_tables', return_value={'home': 'Home'}), \
                patch(
                    'synergy_inbounder.parser.Communicator.get_game_team_stats_synergy',
                    side_effect=maybe('team', _team_stats()),
                ), patch(
                    'synergy_inbounder.parser.Communicator.get_game_team_stats_periods_synergy',
                    side_effect=maybe('periods', _empty_stats()),
                ), patch(
                    'synergy_inbounder.parser.Communicator.get_game_player_stats_synergy',
                    side_effect=maybe('player', _player_stats()),
                ), patch(
                    'synergy_inbounder.parser.Communicator.get_game_player_stats_periods_synergy',
                    side_effect=maybe('player_periods', _player_periods()),
                ), patch(
                    'synergy_inbounder.parser.Communicator.get_game_play_by_play_synergy',
                    side_effect=maybe('pbp', {'data': [{
                        'periodId': 1,
                        'clock': 'PT10M00S',
                        'scores': '{"home": 0, "away": 0}',
                    }]}),
                ), patch(
                    'synergy_inbounder.parser.Communicator.get_fixture_roster_synergy',
                    side_effect=maybe('roster', {'data': []}),
                ):
            return Parser.parse_game_bundle('org', 'game-1')

    def test_live_stats_failure_marks_the_frame_without_a_ninth_value(self):
        result = self._bundle(True, team='down')
        self.assertEqual(len(result), 8)
        pbp = result[4]
        self.assertTrue(pbp.attrs['stats_failed'])
        self.assertEqual(len(pbp), 1)

    def test_live_auth_on_team_stats_is_not_a_soft_failure(self):
        from synergy_inbounder.communicator import SynergyAuthError

        with self.assertRaises(SynergyAuthError):
            self._bundle(True, team='auth')

    def test_player_period_failure_does_not_mark_stats_failed(self):
        result = self._bundle(True, player_periods='down')
        self.assertFalse(result[4].attrs['stats_failed'])
        self.assertTrue(result[7].empty)

    def test_official_stats_failure_raises(self):
        with self.assertRaises(RuntimeError):
            self._bundle(False, periods='down')

    def test_load_id_tables_uses_flat_run_wave_and_propagates_auth_error(self):
        from synergy_inbounder import http_wave
        from synergy_inbounder.communicator import Communicator, SynergyAuthError

        with patch.object(Communicator, 'get_org_persons_synergy', return_value={'data': [{'personId': 'p1', 'nameFullLocal': 'Lin'}]}), \
                patch.object(Communicator, 'get_org_entities_synergy', return_value={'data': [{'entityId': 't1', 'nameFullLocal': 'Braves'}]}), \
                patch.object(Communicator, 'get_org_venues_synergy', return_value={'data': [{'venueId': 'v1', 'nameLocal': 'Arena'}]}), \
                patch('synergy_inbounder.parser.run_wave', wraps=http_wave.run_wave) as wave_spy:
            out = Parser._load_id_tables('org')
            self.assertEqual(wave_spy.call_count, 1)
            self.assertEqual(out, {'p1': 'Lin', 't1': 'Braves', 'v1': 'Arena'})

        with patch.object(Communicator, 'get_org_persons_synergy', side_effect=SynergyAuthError('401')), \
                patch.object(Communicator, 'get_org_entities_synergy', return_value={'data': []}), \
                patch.object(Communicator, 'get_org_venues_synergy', return_value={'data': []}):
            with self.assertRaises(SynergyAuthError):
                Parser._load_id_tables('org')

        # Inside an active run_wave, nested run_wave runs sequentially without ThreadPoolExecutor
        with patch.object(Communicator, 'get_org_persons_synergy', return_value={'data': [{'personId': 'p1', 'nameFullLocal': 'Lin'}]}), \
                patch.object(Communicator, 'get_org_entities_synergy', return_value={'data': []}), \
                patch.object(Communicator, 'get_org_venues_synergy', return_value={'data': []}), \
                patch('synergy_inbounder.http_wave.ThreadPoolExecutor', wraps=http_wave.ThreadPoolExecutor) as pool_spy:
            res = http_wave.run_wave([
                lambda: Parser._load_id_tables('org'),
                lambda: {'extra': True},
            ])
        self.assertEqual(res, [{'p1': 'Lin'}, {'extra': True}])
        self.assertEqual(pool_spy.call_count, 1)
