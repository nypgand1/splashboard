# -*- coding: utf-8 -*-
import threading
import time
import unittest
from unittest.mock import patch

import pandas as pd

from synergy_inbounder.frame_store import (
    clear as clear_frames,
    peek,
    piece_fresh,
    pin_home,
    pin_open,
    pin_season,
    singleflight,
    store,
)
from synergy_inbounder.game_status import FINISHED_STATUSES
from synergy_inbounder.http_wave import run_wave
from synergy_inbounder.live_budget import LONG_CACHE_SECONDS, SHORT_CACHE_SECONDS
from synergy_inbounder.runtime_cache import (
    cached_fixture_status,
    cached_regulation_minutes,
    clear_runtime_caches,
    get_cached_season_df,
)
from synergy_inbounder.settings import (
    EASL_SEASONS,
    SYNERGY_EASL_ORGANIZATION_ID,
    SYNERGY_ORGANIZATION_ID,
    SYNERGY_SEASONS,
    regulation_minutes,
    selectable_seasons,
)
from synergy_reporter.post_game_report import PostGameReport
from synergy_reporter.team_season import (
    EMPTY_TEAM_STATS,
    EMPTY_TEAM_STATS_NEXT,
    _paint_pair,
    build_team_cards,
    choose_game_type,
    _finished_rows,
    fixture_type_options,
    period_chips_for_ids,
    plain_fixture_type,
    schedule_chrome,
    team_stats_payload,
    type_needs_download,
)
from ui_kit import ERROR_GAME


def _fixture(fixture_id, fixture_type, status, **extra):
    row = {
        'fixtureId': fixture_id,
        'fixtureType': fixture_type,
        'status': status,
        'startTimeLocal': extra.pop('startTimeLocal', '2026-01-01T12:00:00'),
    }
    row.update(extra)
    return row


def _total(fixture_id, entity_id, **stats):
    row = {
        'fixtureId': fixture_id,
        'entityId': entity_id,
        'minutes': 'PT10M',
        'points': 0,
        'pointsTwoMade': 0,
        'pointsTwoAttempted': 0,
        'pointsThreeMade': 0,
        'pointsThreeAttempted': 0,
        'freeThrowsMade': 0,
        'freeThrowsAttempted': 0,
        'reboundsOffensive': 0,
        'reboundsDefensive': 0,
        'rebounds': 0,
        'reboundsDefensiveAgainst': 0,
        'assists': 0,
        'turnovers': 0,
        'steals': 0,
        'blocks': 0,
        'foulsTotal': 0,
        'foulsDrawn': 0,
        'pointsInThePaintMade': 0,
        'pointsInThePaintAttempted': 0,
        'pointsInThePaint': 0,
        'pointsSecondChance': 0,
        'pointsFastBreak': 0,
        'pointsFromTurnover': 0,
        'pointsFromBench': 0,
        'fieldGoalsAttempted': 0,
        'fieldGoalsMade': 0,
    }
    row.update(stats)
    return row


def _period(fixture_id, entity_id, period_id, **stats):
    row = _total(fixture_id, entity_id, **stats)
    row['periodId'] = period_id
    return row


def _text(cards, card, team, column):
    for row in cards[card]['rows']:
        if row['Team']['text'] == team:
            return row[column]['text']
    raise AssertionError('{0} {1}'.format(card, team))


def _winner(cards, card, team, column):
    for row in cards[card]['rows']:
        if row['Team']['text'] == team:
            return row[column]['winner']
    raise AssertionError(team)


def _opp_cell(cards, card, index, column):
    return cards[card]['opp_rows'][index][column]


def _opp_text(cards, card, index, column):
    return _opp_cell(cards, card, index, column)['text']


def _opp_best(cards, card, index, column):
    return _opp_cell(cards, card, index, column)['opp_best']


class RegulationMinuteTests(unittest.TestCase):
    def test_minutes_follow_the_season_id(self):
        for _label, season_id in SYNERGY_SEASONS:
            self.assertEqual(regulation_minutes(season_id), 48)
        for _label, season_id in EASL_SEASONS:
            self.assertEqual(regulation_minutes(season_id), 40)
        self.assertIsNone(regulation_minutes('missing-season'))
        self.assertEqual(selectable_seasons('PLG')[0][0], '2026-27')
        self.assertEqual(selectable_seasons('easl')[0][0], '2026-27')

    def test_cached_season_row_supplies_minutes_and_status(self):
        clear_runtime_caches()
        season_id = dict(EASL_SEASONS)['2025-26']
        frame = pd.DataFrame([{'fixtureId': 'g-easl', 'status': 'CONFIRMED'}])
        get_cached_season_df(SYNERGY_EASL_ORGANIZATION_ID, season_id, lambda: frame)
        self.assertEqual(
            cached_regulation_minutes(SYNERGY_EASL_ORGANIZATION_ID, 'g-easl'),
            40,
        )
        self.assertEqual(
            cached_fixture_status(SYNERGY_EASL_ORGANIZATION_ID, 'g-easl'),
            'CONFIRMED',
        )
        self.assertEqual(cached_regulation_minutes(SYNERGY_ORGANIZATION_ID, 'missing'), 48)
        clear_runtime_caches()


class GameTypeTests(unittest.TestCase):
    def test_options_skip_blanks_and_prefer_regular(self):
        missing = float('nan')
        self.assertEqual(plain_fixture_type(missing), '')
        self.assertEqual(plain_fixture_type('NaN'), '')
        self.assertEqual(plain_fixture_type(' REGULAR '), 'REGULAR')
        options = fixture_type_options([
            {'fixtureType': 'PLAYOFF'},
            {'fixtureType': ''},
            {'fixtureType': 'REGULAR'},
            {'fixtureType': 'PLAYOFF'},
            {'fixtureType': None},
            {'fixtureType': missing},
            {'fixtureType': 'nan'},
            {'fixtureType': 1},
        ])
        self.assertEqual(
            [item['value'] for item in options],
            ['PLAYOFF', 'REGULAR'],
        )
        self.assertEqual(
            _finished_rows(
                [
                    {'fixtureId': 'g1', 'fixtureType': 'REGULAR', 'status': 'CONFIRMED'},
                    {'fixtureId': 'g-missing', 'fixtureType': missing, 'status': 'CONFIRMED'},
                ],
                'REGULAR',
            ),
            [{'fixtureId': 'g1', 'fixtureType': 'REGULAR', 'status': 'CONFIRMED'}],
        )
        self.assertEqual(options[0]['label'], 'Playoff')
        self.assertEqual(choose_game_type(options, None), 'REGULAR')
        self.assertEqual(choose_game_type(options, 'PLAYOFF'), 'PLAYOFF')
        self.assertEqual(choose_game_type(options[:1], 'REGULAR'), 'PLAYOFF')


class TeamCardTests(unittest.TestCase):
    def setUp(self):
        self.fixtures = [
            _fixture('g1', 'REGULAR', 'CONFIRMED'),
            _fixture('g2', 'REGULAR', 'FINISHED'),
            _fixture('g3', 'REGULAR', 'SCHEDULED'),
            _fixture('g4', 'PLAYOFF', 'CONFIRMED'),
            _fixture('g5', 'REGULAR', 'IF_NEEDED'),
            _fixture('g6', '', 'CONFIRMED'),
        ]
        self.totals = pd.DataFrame([
            _total('g1', 'a', points=30, pointsTwoMade=9, pointsTwoAttempted=10, minutes='PT10M',
                   turnovers=2, foulsTotal=4, fieldGoalsAttempted=10, pointsThreeAttempted=4,
                   pointsSecondChance=5),
            _total('g1', 'b', points=10, pointsTwoMade=0, pointsTwoAttempted=100, minutes='PT10M',
                   turnovers=8, foulsTotal=1, fieldGoalsAttempted=100, pointsThreeAttempted=1),
            _total('g2', 'a', points=0, pointsTwoMade=1, pointsTwoAttempted=1, minutes='PT10M',
                   turnovers=0, foulsTotal=0, fieldGoalsAttempted=1),
            _total('g2', 'tbd', points=99, minutes='PT10M'),
            _total('g3', 'a', points=1000, minutes='PT10M'),
            _total('g4', 'a', points=7, minutes='PT10M'),
            _total('g5', 'a', points=8, minutes='PT10M'),
        ])
        self.periods = pd.DataFrame([
            _period('g1', 'a', 1, points=8, minutes='PT6M', pointsTwoMade=1, pointsTwoAttempted=2),
            _period('g1', 'b', 1, points=4, minutes='PT6M'),
            _period('g1', 'a', 2, points=6, minutes='PT6M'),
            _period('g1', 'b', 2, points=2, minutes='PT6M'),
            _period('g2', 'a', 1, points=1, minutes='PT6M'),
            _period('g1', 'a', 11, points=3, minutes='PT5M', fieldGoalsAttempted=1),
        ])
        self.names = {'a': 'Aces', 'b': 'Braves', 'tbd': 'TBD'}

    def _cards(self, pbp=None, period='all', game_type='REGULAR', minutes=48):
        return build_team_cards(
            self.fixtures, self.totals, self.periods, pbp or {}, self.names,
            minutes, game_type, period,
        )

    def test_finished_games_only_and_tbd_omitted(self):
        built = self._cards()
        self.assertFalse(built['empty'])
        names = [row['Team']['text'] for row in built['cards']['team']['rows']]
        self.assertEqual(names, ['Aces', 'Braves'])
        self.assertEqual(_text(built['cards'], 'team', 'Aces', 'GP'), '2')
        self.assertEqual(_text(built['cards'], 'team', 'Braves', 'GP'), '1')
        self.assertEqual(_text(built['cards'], 'team', 'Aces', 'PTS'), '15.0')
        self.assertEqual(_text(built['cards'], 'team', 'Aces', 'Min'), '10:00')
        self.assertEqual(_text(built['cards'], 'team', 'Aces', 'TO'), '1.0')
        self.assertEqual(_text(built['cards'], 'team', 'Braves', 'TO'), '8.0')
        self.assertTrue(_winner(built['cards'], 'team', 'Aces', 'PTS'))
        self.assertFalse(_winner(built['cards'], 'team', 'Braves', 'PTS'))
        self.assertTrue(_winner(built['cards'], 'team', 'Aces', 'TO'))
        self.assertFalse(_winner(built['cards'], 'team', 'Aces', 'GP'))
        self.assertFalse(_winner(built['cards'], 'team', 'Aces', 'Min'))
        team = built['cards']['team']
        self.assertEqual(len(team['opp_rows']), len(team['rows']))
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'Team'), 'Opp')
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'GP'), '')
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'Min'), '')
        self.assertEqual(_opp_text(built['cards'], 'team', 1, 'GP'), '')
        self.assertEqual(_opp_text(built['cards'], 'team', 1, 'Min'), '')
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'PTS'), '54.5')
        self.assertEqual(_opp_text(built['cards'], 'team', 1, 'PTS'), '30.0')
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'TO'), '4.0')
        self.assertEqual(_opp_text(built['cards'], 'team', 1, 'TO'), '2.0')
        self.assertTrue(_opp_best(built['cards'], 'team', 0, 'PTS'))
        self.assertFalse(_opp_best(built['cards'], 'team', 1, 'PTS'))
        self.assertFalse(_opp_best(built['cards'], 'team', 0, 'TO'))
        self.assertTrue(_opp_best(built['cards'], 'team', 1, 'TO'))
        self.assertFalse(team['rows'][0]['PTS']['opp_best'])
        self.assertTrue(team['opp_rows'][0]['opp'])
        for key in ('pace', 'advanced', 'key', 'team'):
            card = built['cards'][key]
            self.assertEqual(len(card['opp_rows']), len(card['rows']))
            self.assertEqual(
                [row['Team']['text'] for row in card['opp_rows']],
                ['Opp', 'Opp'],
            )

    def test_shot_percentage_uses_season_makes_over_attempts(self):
        built = self._cards()
        self.assertEqual(_text(built['cards'], 'team', 'Aces', '2FG%'), '.909')
        self.assertEqual(_text(built['cards'], 'team', 'Braves', '2FG%'), '.000')
        self.assertEqual(_text(built['cards'], 'team', 'Aces', '2M'), '5.0')
        self.assertEqual(_text(built['cards'], 'team', 'Aces', '2A'), '5.5')

    def test_all_uses_full_game_totals_not_period_sums(self):
        built = self._cards(period='all')
        quarter = self._cards(period='1')
        self.assertEqual(_text(built['cards'], 'team', 'Aces', 'PTS'), '15.0')
        self.assertEqual(_text(quarter['cards'], 'team', 'Aces', 'PTS'), '4.5')
        self.assertEqual(_text(quarter['cards'], 'team', 'Aces', 'GP'), '2')
        self.assertEqual(_opp_text(quarter['cards'], 'team', 0, 'PTS'), '2.0')
        self.assertEqual(_opp_text(quarter['cards'], 'team', 0, 'GP'), '')
        self.assertEqual(_opp_text(quarter['cards'], 'team', 1, 'PTS'), '8.0')

    def test_half_recomputes_the_rate_from_both_periods(self):
        built = self._cards(period='h1')
        self.assertEqual(_text(built['cards'], 'team', 'Aces', '2FG%'), '.500')
        self.assertIn({'label': '1H', 'value': 'h1'}, built['period_chips'])
        self.assertIn({'label': 'OT', 'value': '11'}, built['period_chips'])
        self.assertEqual(built['period_chips'][0], {'label': 'All', 'value': 'all'})

    def test_overtime_omits_a_team_that_did_not_play_it(self):
        built = self._cards(period='11')
        names = [row['Team']['text'] for row in built['cards']['team']['rows']]
        self.assertEqual(names, ['Aces'])
        self.assertEqual(_text(built['cards'], 'team', 'Aces', 'GP'), '1')
        self.assertEqual(_text(built['cards'], 'team', 'Aces', 'PTS'), '3.0')
        self.assertFalse(_winner(built['cards'], 'team', 'Aces', 'PTS'))
        self.assertEqual(len(built['cards']['team']['opp_rows']), 1)
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'GP'), '')
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'Min'), '')
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'PTS'), '0.0')
        self.assertFalse(_opp_best(built['cards'], 'team', 0, 'PTS'))

    def test_each_team_keeps_its_own_pace(self):
        pbp = {
            'g1': pd.DataFrame([
                {'eventType': '2pt', 'entityId': 'a', 'success': 1, 'periodId': 1, 'subType': 'jump'},
                {'eventType': '2pt', 'entityId': 'a', 'success': 1, 'periodId': 1, 'subType': 'jump'},
                {'eventType': '2pt', 'entityId': 'b', 'success': 1, 'periodId': 1, 'subType': 'jump'},
                {'eventType': '2pt', 'entityId': 'b', 'success': 1, 'periodId': 1, 'subType': 'jump'},
                {'eventType': '2pt', 'entityId': 'b', 'success': 1, 'periodId': 1, 'subType': 'jump'},
                {'eventType': '2pt', 'entityId': 'b', 'success': 1, 'periodId': 1, 'subType': 'jump'},
            ]),
            'g2': None,
        }
        built = self._cards(pbp=pbp, minutes=48)
        self.assertEqual(_text(built['cards'], 'pace', 'Aces', 'Pace'), '36.0')
        self.assertEqual(_text(built['cards'], 'pace', 'Braves', 'Pace'), '96.0')
        shorter = self._cards(pbp=pbp, minutes=40)
        self.assertEqual(_text(shorter['cards'], 'pace', 'Braves', 'Pace'), '80.0')

    def test_failed_play_by_play_estimates_possessions_and_zero_leaves(self):
        shot = pd.DataFrame([
            {
                'eventType': '2pt', 'entityId': 'a', 'success': 1, 'periodId': 1,
                'subType': 'jump', 'options': {'secondChance': True},
            },
        ])
        built = self._cards(pbp={'g1': None, 'g2': shot})
        self.assertEqual(_text(built['cards'], 'key', 'Aces', 'SCP2M'), '0.5')
        self.assertEqual(_text(built['cards'], 'key', 'Aces', 'SCP'), '2.5')
        self.assertEqual(_text(built['cards'], 'key', 'Braves', 'SCP2M'), '0.0')
        failed = build_team_cards(
            [_fixture('g1', 'REGULAR', 'CONFIRMED')],
            pd.DataFrame([
                _total('g1', 'a', minutes='PT10M', fieldGoalsAttempted=10),
                _total('g1', 'b', minutes='PT10M'),
            ]),
            pd.DataFrame(),
            {'g1': None},
            {'a': 'Aces', 'b': 'Braves'},
            48,
            'REGULAR',
            'all',
        )
        self.assertEqual(_text(failed['cards'], 'pace', 'Aces', 'Pace'), '240.0')
        self.assertEqual(_text(failed['cards'], 'key', 'Aces', 'SCP2M'), '0.0')

    def test_playoff_is_separate_and_three_point_rate_is_not_colored(self):
        built = self._cards(game_type='PLAYOFF')
        self.assertEqual(_text(built['cards'], 'team', 'Aces', 'GP'), '1')
        self.assertEqual(_text(built['cards'], 'team', 'Aces', 'PTS'), '7.0')
        self.assertFalse(_winner(built['cards'], 'team', 'Aces', 'PTS'))
        self.assertEqual(len(built['cards']['team']['opp_rows']), 1)
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'GP'), '')
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'Min'), '')
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'PTS'), '0.0')
        self.assertFalse(_opp_best(built['cards'], 'team', 0, 'PTS'))
        regular = self._cards()
        self.assertFalse(_winner(regular['cards'], 'advanced', 'Aces', '3P-R'))
        self.assertFalse(_winner(regular['cards'], 'advanced', 'Braves', '3P-R'))
        self.assertNotEqual(
            _text(regular['cards'], 'advanced', 'Aces', '3P-R'),
            _text(regular['cards'], 'advanced', 'Braves', '3P-R'),
        )

    def test_equal_values_are_not_colored(self):
        totals = pd.DataFrame([
            _total('g1', 'a', points=10, turnovers=3),
            _total('g1', 'b', points=10, turnovers=3),
        ])
        built = build_team_cards(
            [_fixture('g1', 'REGULAR', 'FINISHED')],
            totals, pd.DataFrame(), {}, {'a': 'Aces', 'b': 'Braves'},
            48, 'REGULAR', 'all',
        )
        self.assertFalse(_winner(built['cards'], 'team', 'Aces', 'PTS'))
        self.assertFalse(_winner(built['cards'], 'team', 'Braves', 'TO'))
        self.assertFalse(_opp_best(built['cards'], 'team', 0, 'PTS'))
        self.assertFalse(_opp_best(built['cards'], 'team', 1, 'TO'))

    def test_shared_best_is_colored_and_a_blank_sits_out(self):
        shared = build_team_cards(
            [
                _fixture('g1', 'REGULAR', 'FINISHED'),
                _fixture('g2', 'REGULAR', 'FINISHED'),
            ],
            pd.DataFrame([
                _total('g1', 'a', points=20),
                _total('g1', 'b', points=20),
                _total('g2', 'a', points=20),
                _total('g2', 'c', points=18),
            ]),
            pd.DataFrame(),
            {},
            {'a': 'Aces', 'b': 'Braves', 'c': 'Clippers'},
            48,
            'REGULAR',
            'all',
        )
        self.assertTrue(_winner(shared['cards'], 'team', 'Aces', 'PTS'))
        self.assertTrue(_winner(shared['cards'], 'team', 'Braves', 'PTS'))
        self.assertFalse(_winner(shared['cards'], 'team', 'Clippers', 'PTS'))
        blank_tie = build_team_cards(
            [
                _fixture('g1', 'REGULAR', 'FINISHED'),
                _fixture('g2', 'REGULAR', 'FINISHED'),
            ],
            pd.DataFrame([
                _total('g1', 'a', pointsTwoMade=0, pointsTwoAttempted=0),
                _total('g1', 'b', pointsTwoMade=0, pointsTwoAttempted=2),
                _total('g2', 'a', pointsTwoMade=0, pointsTwoAttempted=0),
                _total('g2', 'c', pointsTwoMade=0, pointsTwoAttempted=4),
            ]),
            pd.DataFrame(),
            {},
            {'a': 'Aces', 'b': 'Braves', 'c': 'Clippers'},
            48,
            'REGULAR',
            'all',
        )
        self.assertEqual(_text(blank_tie['cards'], 'team', 'Aces', '2FG%'), '')
        self.assertEqual(_text(blank_tie['cards'], 'team', 'Braves', '2FG%'), '.000')
        self.assertEqual(_text(blank_tie['cards'], 'team', 'Clippers', '2FG%'), '.000')
        self.assertFalse(_winner(blank_tie['cards'], 'team', 'Aces', '2FG%'))
        self.assertFalse(_winner(blank_tie['cards'], 'team', 'Braves', '2FG%'))
        self.assertFalse(_winner(blank_tie['cards'], 'team', 'Clippers', '2FG%'))
        partial = build_team_cards(
            [
                _fixture('g1', 'REGULAR', 'FINISHED'),
                _fixture('g2', 'REGULAR', 'FINISHED'),
            ],
            pd.DataFrame([
                _total('g1', 'a', pointsTwoMade=0, pointsTwoAttempted=0),
                _total('g1', 'b', pointsTwoMade=1, pointsTwoAttempted=2),
                _total('g2', 'a', pointsTwoMade=0, pointsTwoAttempted=0),
                _total('g2', 'c', pointsTwoMade=1, pointsTwoAttempted=4),
            ]),
            pd.DataFrame(),
            {},
            {'a': 'Aces', 'b': 'Braves', 'c': 'Clippers'},
            48,
            'REGULAR',
            'all',
        )
        self.assertEqual(_text(partial['cards'], 'team', 'Braves', '2FG%'), '.500')
        self.assertEqual(_text(partial['cards'], 'team', 'Clippers', '2FG%'), '.250')
        self.assertFalse(_winner(partial['cards'], 'team', 'Aces', '2FG%'))
        self.assertTrue(_winner(partial['cards'], 'team', 'Braves', '2FG%'))
        self.assertFalse(_winner(partial['cards'], 'team', 'Clippers', '2FG%'))

    def test_empty_type_has_the_switch_copy_inputs(self):
        built = build_team_cards([], pd.DataFrame(), pd.DataFrame(), {}, {}, 48, None, 'all')
        self.assertTrue(built['empty'])
        self.assertFalse(built['period_visible'])
        self.assertEqual(EMPTY_TEAM_STATS, 'No games in this view.')
        self.assertEqual(
            EMPTY_TEAM_STATS_NEXT,
            'Switch Game Type, Team, Opponent, Stadium, or Home/Away.',
        )

    def test_chips_do_not_use_a_person_period_gate(self):
        chips = period_chips_for_ids([1, 2, 11])
        self.assertEqual(
            [item['value'] for item in chips],
            ['all', '1', '2', 'h1', '11'],
        )
        self.assertNotIn('h2', [item['value'] for item in chips])


class SliceFilterTests(unittest.TestCase):
    def _built(self, **kwargs):
        fixtures = [
            _fixture('g1', 'REGULAR', 'CONFIRMED', venueId='v1', teamIdHome='a', teamIdAway='b'),
            _fixture('g2', 'REGULAR', 'FINISHED', venueId='v2', teamIdHome='b', teamIdAway='a'),
            _fixture('g3', 'REGULAR', 'CONFIRMED', venueId='v1', teamIdHome='a', teamIdAway='c'),
            _fixture('g4', 'PLAYOFF', 'CONFIRMED', venueId='v3', teamIdHome='a', teamIdAway='d'),
            _fixture('g5', 'REGULAR', 'SCHEDULED', venueId='v9', teamIdHome='a', teamIdAway='e'),
        ]
        totals = pd.DataFrame([
            _total('g1', 'a', points=10),
            _total('g1', 'b', points=4),
            _total('g2', 'a', points=8),
            _total('g2', 'b', points=6),
            _total('g3', 'a', points=30),
            _total('g3', 'c', points=2),
            _total('g4', 'a', points=100),
            _total('g4', 'd', points=1),
        ])
        periods = pd.DataFrame([
            _period('g1', 'a', 1, points=10),
            _period('g1', 'b', 1, points=4),
            _period('g2', 'a', 3, points=8),
            _period('g2', 'b', 3, points=6),
            _period('g3', 'a', 2, points=30),
            _period('g3', 'c', 2, points=2),
        ])
        names = {
            'a': 'Aces', 'b': 'Braves', 'c': 'Clippers', 'd': 'Dragons', 'e': 'Eagles',
            'v1': 'Arena One', 'v2': 'Arena Two', 'v3': 'Arena Three', 'v9': 'TBD',
        }
        return build_team_cards(
            fixtures, totals, periods, {}, names, 48, 'REGULAR', kwargs.get('period', 'all'),
            opponent=kwargs.get('opponent', 'all'),
            stadium=kwargs.get('stadium', 'all'),
            site=kwargs.get('site', 'all'),
            team=kwargs.get('team', 'all'),
        )

    def test_opponent_drops_that_team_and_renames_opp(self):
        built = self._built(opponent='b')
        names = [row['Team']['text'] for row in built['cards']['team']['rows']]
        self.assertEqual(names, ['Aces'])
        self.assertEqual(_text(built['cards'], 'team', 'Aces', 'GP'), '2')
        self.assertEqual(_text(built['cards'], 'team', 'Aces', 'PTS'), '9.0')
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'Team'), 'Braves')
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'PTS'), '5.0')
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'GP'), '')
        self.assertNotIn('2', [item['value'] for item in built['period_chips']])
        self.assertIn('3', [item['value'] for item in built['period_chips']])
        labels = [item['label'] for item in built['opponent_options']]
        self.assertEqual(labels[0], 'vs All Teams')
        self.assertEqual(labels[1:], [
            'vs Aces', 'vs Braves', 'vs Clippers', 'vs Eagles',
        ])
        self.assertTrue(built['opponent_visible'])

    def test_game_type_menu_lists_unplayed_clubs_and_drops_other_types(self):
        fixtures = [
            _fixture('reg', 'REGULAR', 'FINISHED', venueId='v1', teamIdHome='a', teamIdAway='b'),
            _fixture('fin-later', 'FINAL', 'SCHEDULED', venueId='v9', teamIdHome='a', teamIdAway='d'),
            _fixture('fin-done', 'FINAL', 'CONFIRMED', venueId='v3', teamIdHome='d', teamIdAway='a'),
        ]
        names = {
            'a': 'Aces', 'b': 'Braves', 'd': 'Dragons',
            'v1': 'Arena One', 'v3': 'Arena Three', 'v9': 'Future Hall',
        }
        built = build_team_cards(
            fixtures,
            pd.DataFrame([
                _total('fin-done', 'a', points=4),
                _total('fin-done', 'd', points=2),
            ]),
            pd.DataFrame(),
            {},
            names,
            48,
            'FINAL',
            'all',
            team='b',
        )
        self.assertEqual(
            [item['label'] for item in built['team_options']],
            ['All Teams', 'Aces', 'Dragons'],
        )
        self.assertTrue(built['team_visible'])
        self.assertEqual(built['team'], 'all')
        self.assertEqual(
            [item['label'] for item in built['opponent_options']],
            ['vs All Teams', 'vs Aces', 'vs Dragons'],
        )
        self.assertEqual(
            [item['label'] for item in built['stadium_options']],
            ['All Stadiums', 'Arena Three'],
        )
        self.assertNotIn('Braves', [item['label'] for item in built['team_options']])
        self.assertNotIn('Future Hall', [item['label'] for item in built['stadium_options']])

    def test_stadium_and_site_stack_and_site_does_not_change_chips(self):
        stadium = self._built(stadium='v1')
        self.assertEqual(_text(stadium['cards'], 'team', 'Aces', 'GP'), '2')
        self.assertEqual(_text(stadium['cards'], 'team', 'Braves', 'GP'), '1')
        self.assertEqual(_text(stadium['cards'], 'team', 'Clippers', 'GP'), '1')
        both = self._built(opponent='b', stadium='v1')
        self.assertEqual(
            [row['Team']['text'] for row in both['cards']['team']['rows']],
            ['Aces'],
        )
        self.assertEqual(_text(both['cards'], 'team', 'Aces', 'PTS'), '10.0')
        self.assertEqual(_opp_text(both['cards'], 'team', 0, 'Team'), 'Braves')
        home = self._built(site='home')
        away = self._built(site='away')
        self.assertEqual(_text(home['cards'], 'team', 'Aces', 'GP'), '2')
        self.assertEqual(_text(home['cards'], 'team', 'Braves', 'GP'), '1')
        self.assertNotIn('Clippers', [row['Team']['text'] for row in home['cards']['team']['rows']])
        self.assertEqual(_text(away['cards'], 'team', 'Aces', 'GP'), '1')
        self.assertEqual(_text(away['cards'], 'team', 'Aces', 'PTS'), '8.0')
        self.assertEqual(home['period_chips'], away['period_chips'])
        self.assertIn('2', [item['value'] for item in home['period_chips']])
        self.assertEqual(
            [item['label'] for item in home['stadium_options']],
            ['All Stadiums', 'Arena One', 'Arena Two'],
        )
        self.assertNotIn('Arena Three', [item['label'] for item in home['stadium_options']])
        self.assertTrue(home['stadium_visible'])

    def test_unknown_opponent_falls_back_to_every_team(self):
        built = self._built(opponent='missing')
        self.assertEqual(built['opponent'], 'all')
        self.assertEqual(
            [row['Team']['text'] for row in built['cards']['team']['rows']],
            ['Aces', 'Braves', 'Clippers'],
        )
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'Team'), 'Opp')

    def test_one_named_team_hides_the_opponent_menu(self):
        built = build_team_cards(
            [_fixture('g1', 'REGULAR', 'CONFIRMED', venueId='v1', teamIdHome='a', teamIdAway='a')],
            pd.DataFrame([_total('g1', 'a', points=3)]),
            pd.DataFrame(),
            {},
            {'a': 'Aces', 'v1': 'Arena One'},
            48,
            'REGULAR',
            'all',
            opponent='a',
        )
        self.assertFalse(built['opponent_visible'])
        self.assertEqual(built['opponent'], 'all')
        self.assertFalse(built['team_visible'])
        self.assertFalse(built['stadium_visible'])
        self.assertEqual(_opp_text(built['cards'], 'team', 0, 'Team'), 'Opp')

    def test_one_team_pins_a_summary_then_each_opponent(self):
        built = self._built(team='a')
        rows = built['cards']['team']['rows']
        opp = built['cards']['team']['opp_rows']
        self.assertEqual([row['Team']['text'] for row in rows], [
            'Aces', 'Aces vs', 'Aces vs',
        ])
        self.assertEqual([row['Team']['text'] for row in opp], [
            'Opp', 'Braves', 'Clippers',
        ])
        self.assertTrue(rows[0]['summary'])
        self.assertFalse(rows[1].get('summary'))
        self.assertEqual(_text(built['cards'], 'team', 'Aces', 'GP'), '3')
        self.assertEqual(_text(built['cards'], 'team', 'Aces vs', 'GP'), '2')
        self.assertTrue(built['show_opp_locked'])
        self.assertNotIn('a', [item['value'] for item in built['opponent_options']])
        self.assertIn('vs Aces', built['opponent_width_labels'])
        self.assertIn('3', [item['value'] for item in built['period_chips']])

    def test_named_opponent_is_one_matchup_without_a_summary(self):
        built = self._built(team='a', opponent='b')
        rows = built['cards']['team']['rows']
        self.assertEqual([row['Team']['text'] for row in rows], ['Aces vs'])
        self.assertFalse(rows[0].get('summary'))
        self.assertEqual(built['cards']['team']['opp_rows'][0]['Team']['text'], 'Braves')
        self.assertEqual(_text(built['cards'], 'team', 'Aces vs', 'GP'), '2')

    def test_one_opponent_keeps_the_summary_beside_that_matchup(self):
        built = self._built(team='a', stadium='v2')
        rows = built['cards']['team']['rows']
        self.assertEqual([row['Team']['text'] for row in rows], ['Aces', 'Aces vs'])
        self.assertTrue(rows[0]['summary'])
        self.assertEqual(rows[0]['PTS']['text'], rows[1]['PTS']['text'])
        self.assertFalse(rows[0]['PTS']['winner'])
        self.assertFalse(rows[1]['PTS']['winner'])

    def test_summary_does_not_take_column_best(self):
        summary = {'PTS': {'text': '30.0', 'winner': False}, 'summary': True}
        low = {'PTS': {'text': '10.0', 'winner': False}}
        high = {'PTS': {'text': '12.0', 'winner': False}}
        _paint_pair([summary, low, high], [], ['PTS'])
        self.assertFalse(summary['PTS']['winner'])
        self.assertFalse(low['PTS']['winner'])
        self.assertTrue(high['PTS']['winner'])

    def test_team_chips_ignore_home_away(self):
        home = self._built(team='a', site='home')
        self.assertIn('3', [item['value'] for item in home['period_chips']])
        self.assertEqual(_text(home['cards'], 'team', 'Aces', 'GP'), '2')


class ColumnWinnerTests(unittest.TestCase):
    def test_shared_best_and_blanks(self):
        from synergy_reporter.column_winners import winning_indexes
        self.assertEqual(winning_indexes([20, 20, 20]), [])
        self.assertEqual(winning_indexes([20, 18, 20]), [0, 2])
        self.assertEqual(winning_indexes([None, 20, 20]), [])
        self.assertEqual(winning_indexes([None, 20, 18]), [1])
        self.assertEqual(winning_indexes([None, 20, None]), [])
        self.assertEqual(winning_indexes([20]), [])
        self.assertEqual(winning_indexes([4, 1, 1], lower=True), [1, 2])
        self.assertEqual(winning_indexes([None, 0.0, 1.0]), [2])


class PaceBaseTests(unittest.TestCase):
    def test_one_game_still_shares_the_mean_pace(self):
        source = pd.DataFrame([
            {
                'entityId': 'home', 'minutes': 'PT60M', 'points': 20,
                'fieldGoalsAttempted': 10, 'freeThrowsAttempted': 0, 'turnovers': 0,
                'reboundsOffensive': 0, 'reboundsDefensiveAgainst': 0,
                'fieldGoalsEffectivePercentage': None, 'assists': 0, 'fieldGoalsMade': 0,
                'pointsThreeAttempted': 0,
            },
            {
                'entityId': 'away', 'minutes': 'PT60M', 'points': 16,
                'fieldGoalsAttempted': 20, 'freeThrowsAttempted': 0, 'turnovers': 0,
                'reboundsOffensive': 0, 'reboundsDefensiveAgainst': 0,
                'fieldGoalsEffectivePercentage': None, 'assists': 0, 'fieldGoalsMade': 0,
                'pointsThreeAttempted': 0,
            },
        ])
        report = PostGameReport.__new__(PostGameReport)
        report.id_table = {'home': 'Home', 'away': 'Away'}
        report.team_stats_df = source
        report.playbyplay_df = pd.DataFrame()
        report.regulation_minutes = 48
        pace = set(report.get_team_advance_stats_df(source)['Pace'])
        self.assertEqual(pace, {'60.0'})
        report.regulation_minutes = 40
        pace = set(report.get_team_advance_stats_df(source)['Pace'])
        self.assertEqual(pace, {'50.0'})


class FrameStoreTests(unittest.TestCase):
    def setUp(self):
        clear_frames()

    def test_season_pin_keeps_the_open_game_and_home_prefetch(self):
        for fixture_id in ('g1', 'g2', 'g3', 'g4'):
            store('org', fixture_id, status='CONFIRMED', team_df=pd.DataFrame({'fixtureId': [fixture_id]}), touch=('team_df',))
        pin_open('org', 'g1')
        pin_home('org', ['g2'])
        pin_season('org', 'old', ['g3'])
        pin_season('org', 'new', ['g4'])
        self.assertIsNotNone(peek('org', 'g1'))
        self.assertIsNotNone(peek('org', 'g2'))
        self.assertIsNone(peek('org', 'g3'))
        self.assertIsNotNone(peek('org', 'g4'))

    def test_confirmed_stays_and_finished_expires(self):
        from inbound.cache.wall_clock import wall_now
        confirmed = store(
            'org', 'c', status='CONFIRMED',
            playbyplay_df=pd.DataFrame({'eventType': ['2pt']}),
            touch=('playbyplay_df',),
        )
        confirmed.times['playbyplay_df'] = wall_now() - 100
        self.assertTrue(piece_fresh(confirmed, 'playbyplay_df'))
        finished = store(
            'org', 'f', status='FINISHED',
            playbyplay_df=pd.DataFrame({'eventType': ['2pt']}),
            touch=('playbyplay_df',),
        )
        finished.times['playbyplay_df'] = wall_now() - (SHORT_CACHE_SECONDS + 1)
        self.assertFalse(piece_fresh(finished, 'playbyplay_df'))
        self.assertIn('CONFIRMED', FINISHED_STATUSES)

    def test_singleflight_runs_the_builder_once(self):
        calls = []

        def _build():
            calls.append(1)
            time.sleep(0.15)
            return 'ok'

        results = []

        def _run():
            results.append(singleflight('same', _build))

        threads = [threading.Thread(target=_run) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(calls, [1])
        self.assertEqual(results, ['ok', 'ok', 'ok', 'ok'])


class WaveTests(unittest.TestCase):
    def test_pool_size_matches_the_call_count(self):
        from synergy_inbounder.communicator import _wave_local

        def _grab():
            adapter = _wave_local.session.get_adapter('https://example.com')
            return adapter._pool_maxsize

        self.assertEqual(run_wave([_grab, _grab, _grab]), [3, 3, 3])

    def test_pool_size_caps_at_max_wave_workers(self):
        from synergy_inbounder.communicator import _wave_local
        from synergy_inbounder.http_wave import MAX_WAVE_WORKERS

        def _grab():
            adapter = _wave_local.session.get_adapter('https://example.com')
            return adapter._pool_maxsize

        calls = [_grab for _ in range(MAX_WAVE_WORKERS + 5)]
        self.assertEqual(run_wave(calls), [MAX_WAVE_WORKERS] * len(calls))

    def test_confirmed_body_gets_the_long_ttl(self):
        from synergy_inbounder.communicator import fixture_body_expire
        self.assertEqual(fixture_body_expire('CONFIRMED', False), LONG_CACHE_SECONDS)
        self.assertIsNone(fixture_body_expire('FINISHED', False))
        self.assertIsNone(fixture_body_expire('CONFIRMED', True))


class PayloadCacheTests(unittest.TestCase):
    def setUp(self):
        clear_runtime_caches()
        self.pbp_calls = []

    def _patches(self):
        season = pd.DataFrame([
            _fixture('g1', 'REGULAR', 'CONFIRMED'),
            _fixture('g2', 'PLAYOFF', 'CONFIRMED'),
        ])
        totals = [
            {'fixtureId': 'g1', 'entityId': 'a', 'statistics': _total('g1', 'a', points=10)},
            {'fixtureId': 'g2', 'entityId': 'a', 'statistics': _total('g2', 'a', points=4)},
        ]
        periods = [
            {'fixtureId': 'g1', 'entityId': 'a', 'periodId': 1, 'statistics': _period('g1', 'a', 1, points=3)},
        ]

        def _pbp(org_id, fixture_id, status):
            self.pbp_calls.append(fixture_id)
            return {'data': []}

        return patch.multiple(
            'synergy_reporter.team_season.Parser',
            parse_season_game_list_df=lambda org, season_id: season,
            parse_id_tables=lambda org: {'a': 'Aces'},
        ), patch(
            'synergy_reporter.team_season.Communicator_totals',
            return_value=totals,
        ), patch(
            'synergy_reporter.team_season.Communicator_periods',
            return_value=periods,
        ), patch(
            'synergy_reporter.team_season.Communicator_pbp',
            side_effect=_pbp,
        )

    def test_chip_does_not_refetch_or_move_the_stamp(self):
        season_patch, totals_patch, periods_patch, pbp_patch = self._patches()
        with season_patch, totals_patch, periods_patch, pbp_patch:
            first = team_stats_payload('PLG', dict(SYNERGY_SEASONS)['2025-26'], None, 'all', 'scope')
            stamp = first['stamp']
            self.assertEqual(self.pbp_calls, ['g1'])
            second = team_stats_payload(
                'PLG', dict(SYNERGY_SEASONS)['2025-26'], 'REGULAR', '1', 'chip',
            )
            third = team_stats_payload(
                'PLG', dict(SYNERGY_SEASONS)['2025-26'], 'REGULAR', '1', 'slice',
            )
        self.assertTrue(first['ok'])
        self.assertEqual(second['stamp'], stamp)
        self.assertEqual(second['period'], '1')
        self.assertEqual(third['stamp'], stamp)
        self.assertEqual(third['period'], '1')
        self.assertEqual(self.pbp_calls, ['g1'])
        self.assertEqual(_text(second['cards'], 'team', 'Aces', 'PTS'), '3.0')
        season_id = dict(SYNERGY_SEASONS)['2025-26']
        self.assertFalse(type_needs_download('PLG', season_id, 'REGULAR'))
        self.assertTrue(type_needs_download('PLG', season_id, 'PLAYOFF'))
        self.assertFalse(type_needs_download('PLG', season_id, None))
        self.assertFalse(type_needs_download('PLG', season_id, float('nan')))
        self.assertTrue(type_needs_download('PLG', 'missing-season', 'REGULAR'))
        self.assertTrue(type_needs_download('nope', season_id, 'REGULAR'))

    def test_error_hides_the_traceback(self):
        with patch(
            'synergy_reporter.team_season.Parser.parse_season_game_list_df',
            side_effect=RuntimeError('secret token'),
        ), patch(
            'synergy_reporter.team_season.Communicator_totals',
            return_value=[],
        ), patch(
            'synergy_reporter.team_season.Communicator_periods',
            return_value=[],
        ), patch(
            'synergy_reporter.team_season.Parser.parse_id_tables',
            return_value={},
        ):
            payload = team_stats_payload('PLG', None, None, 'all', 'scope')
        self.assertFalse(payload['ok'])
        self.assertEqual(payload['message'], ERROR_GAME)
        self.assertNotIn('secret', payload['message'])
        self.assertFalse(payload['period_visible'])
        clear_runtime_caches()

    def test_schedule_chrome_skips_totals_and_play_by_play(self):
        season_patch, totals_patch, periods_patch, pbp_patch = self._patches()
        season_id = dict(SYNERGY_SEASONS)['2025-26']
        with season_patch, totals_patch as totals, periods_patch as periods, pbp_patch:
            chrome = schedule_chrome('PLG', season_id, reset=True)
        self.assertTrue(chrome['ok'])
        self.assertTrue(chrome['needs_cards'])
        self.assertEqual(chrome['team'], 'all')
        self.assertEqual(self.pbp_calls, [])
        self.assertFalse(totals.called)
        self.assertFalse(periods.called)


def _sort_cell(text):
    return {'text': text, 'winner': False, 'opp_best': False}


def _sort_row(name, pts, minutes='10:00', summary=False, pace='70.0', ppp='1.00'):
    row = {
        'Team': _sort_cell(name),
        'GP': _sort_cell('' if name == 'Opp' else '2'),
        'Min': _sort_cell('' if name == 'Opp' else minutes),
        'PTS': _sort_cell(pts),
        'TO': _sort_cell('1.0'),
        'Pace': _sort_cell(pace),
        'PPP': _sort_cell(ppp),
    }
    if summary:
        row['summary'] = True
    if name == 'Opp':
        row['opp'] = True
    return row


class TeamCardSortTests(unittest.TestCase):
    def _cards(self):
        names = [('Aces', '10.0', '9:00', '60.0'), ('Braves', '20.0', '10:00', '80.0')]
        rows = [_sort_row(name, pts, minutes, pace=pace) for name, pts, minutes, pace in names]
        opp = [_sort_row('Opp', '4.0' if name == 'Aces' else '8.0') for name, _pts, _minutes, _pace in names]
        cards = {}
        for card_id, columns in (
            ('team', ['Team', 'GP', 'Min', 'PTS', 'TO']),
            ('key', ['Team', 'GP']),
            ('pace', ['Team', 'GP', 'Pace']),
            ('advanced', ['Team', 'GP', 'PPP']),
        ):
            cards[card_id] = {
                'id': card_id,
                'columns': columns,
                'rows': rows,
                'opp_rows': opp,
            }
        return cards

    def _names(self, cards, card_id='team'):
        return [row['Team']['text'] for row in cards[card_id]['rows']]

    def test_stat_cycle_and_team_cycle(self):
        from synergy_reporter.team_season import next_team_sort

        desc = next_team_sort(None, 'PTS')
        self.assertEqual(desc, {'column': 'PTS', 'direction': 'desc'})
        asc = next_team_sort(desc, 'PTS')
        self.assertEqual(asc['direction'], 'asc')
        self.assertIsNone(next_team_sort(asc, 'PTS'))
        team = next_team_sort(desc, 'Team')
        self.assertEqual(team, {'column': 'Team', 'direction': 'asc'})
        self.assertEqual(next_team_sort(team, 'Team')['direction'], 'desc')
        self.assertIsNone(next_team_sort(next_team_sort(team, 'Team'), 'Team'))

    def test_points_desc_keeps_opp_under_the_team_and_shares_the_order(self):
        from synergy_reporter.team_season import order_team_cards

        ordered = order_team_cards(self._cards(), {'column': 'PTS', 'direction': 'desc'})
        self.assertEqual(self._names(ordered), ['Braves', 'Aces'])
        self.assertEqual(
            [row['Team']['text'] for row in ordered['team']['opp_rows']],
            ['Opp', 'Opp'],
        )
        self.assertEqual(ordered['team']['opp_rows'][0]['PTS']['text'], '8.0')
        self.assertEqual(self._names(ordered, 'pace'), ['Braves', 'Aces'])
        self.assertEqual(ordered['pace']['rows'][0]['Pace']['text'], '80.0')
        self.assertEqual(self._names(ordered, 'advanced'), ['Braves', 'Aces'])

    def test_blank_ranks_below_zero_and_minutes_sort_as_seconds(self):
        from synergy_reporter.team_season import order_team_cards

        cards = self._cards()
        cards['team']['rows'] = [
            _sort_row('Aces', '0.0', '9:00'),
            _sort_row('Braves', '', '10:00'),
        ]
        desc = order_team_cards(cards, {'column': 'PTS', 'direction': 'desc'})
        asc = order_team_cards(cards, {'column': 'PTS', 'direction': 'asc'})
        self.assertEqual(self._names(desc), ['Aces', 'Braves'])
        self.assertEqual(self._names(asc), ['Braves', 'Aces'])
        minutes = order_team_cards(cards, {'column': 'Min', 'direction': 'desc'})
        self.assertEqual(self._names(minutes), ['Braves', 'Aces'])

    def test_turnovers_desc_puts_the_larger_number_first(self):
        from synergy_reporter.team_season import order_team_cards

        cards = self._cards()
        cards['team']['rows'][0]['TO'] = _sort_cell('16.0')
        cards['team']['rows'][1]['TO'] = _sort_cell('10.0')
        ordered = order_team_cards(cards, {'column': 'TO', 'direction': 'desc'})
        self.assertEqual(self._names(ordered), ['Aces', 'Braves'])

    def test_summary_stays_pinned(self):
        from synergy_reporter.team_season import order_team_cards

        cards = self._cards()
        cards['team']['rows'] = [
            _sort_row('Aces', '1.0', summary=True),
            _sort_row('Aces vs', '5.0'),
            _sort_row('Aces vs', '30.0'),
        ]
        cards['team']['opp_rows'] = [
            _sort_row('Opp', '1.0', summary=True),
            _sort_row('Opp', '2.0'),
            _sort_row('Opp', '9.0'),
        ]
        for name in ('key', 'pace', 'advanced'):
            cards[name]['rows'] = list(cards['team']['rows'])
            cards[name]['opp_rows'] = list(cards['team']['opp_rows'])
        ordered = order_team_cards(cards, {'column': 'PTS', 'direction': 'desc'})
        self.assertEqual(
            [row['PTS']['text'] for row in ordered['team']['rows']],
            ['1.0', '30.0', '5.0'],
        )
        self.assertTrue(ordered['team']['rows'][0].get('summary'))
        self.assertEqual(ordered['team']['opp_rows'][1]['PTS']['text'], '9.0')


class TeamGameLogsAndPbpCacheTests(unittest.TestCase):
    def setUp(self):
        clear_frames()
        clear_runtime_caches()

    def tearDown(self):
        clear_frames()
        clear_runtime_caches()

    def test_game_logs_single_game_rows_links_prefixes_sorting_and_slices(self):
        from synergy_reporter.team_season import (
            build_team_game_logs,
            next_team_sort,
            order_team_cards,
        )

        fixtures = [
            _fixture(
                'g1', 'REGULAR', 'CONFIRMED',
                teamIdHome='aces', teamIdAway='bears',
                startTimeLocal='2026-01-10T19:00:00',
            ),
            _fixture(
                'g2', 'REGULAR', 'FINISHED',
                teamIdHome='cubs', teamIdAway='aces',
                startTimeLocal='2026-02-15T17:00:00',
            ),
        ]
        id_table = {'aces': 'Aces', 'bears': 'Bears', 'cubs': 'Cubs'}
        totals = pd.DataFrame([
            _total('g1', 'aces', minutes='PT200M', points=88, pointsTwoMade=20, pointsTwoAttempted=40, assists=18, turnovers=10, pointsInThePaint=32, pointsFromBench=20),
            _total('g1', 'bears', minutes='PT200M', points=79, pointsTwoMade=18, pointsTwoAttempted=38, assists=14, turnovers=14, pointsInThePaint=28, pointsFromBench=15),
            _total('g2', 'aces', minutes='PT200M', points=96, pointsTwoMade=24, pointsTwoAttempted=42, assists=22, turnovers=8, pointsInThePaint=40, pointsFromBench=24),
            _total('g2', 'cubs', minutes='PT200M', points=90, pointsTwoMade=22, pointsTwoAttempted=44, assists=16, turnovers=12, pointsInThePaint=36, pointsFromBench=18),
        ])
        periods = pd.DataFrame([
            _period('g1', 'aces', 1, minutes='PT50M', points=22, pointsTwoMade=5, pointsTwoAttempted=10),
            _period('g1', 'bears', 1, minutes='PT50M', points=18, pointsTwoMade=4, pointsTwoAttempted=9),
            _period('g2', 'aces', 1, minutes='PT50M', points=26, pointsTwoMade=7, pointsTwoAttempted=11),
            _period('g2', 'cubs', 1, minutes='PT50M', points=24, pointsTwoMade=6, pointsTwoAttempted=12),
            _period('g2', 'aces', 11, minutes='PT25M', points=12, pointsTwoMade=3, pointsTwoAttempted=5),
            _period('g2', 'cubs', 11, minutes='PT25M', points=6, pointsTwoMade=1, pointsTwoAttempted=4),
        ])
        pbp = {
            'g1': pd.DataFrame([
                {'periodId': 1, 'entityId': 'aces', 'eventType': '2pt', 'success': True, 'options': {'fastBreak': True}},
                {'periodId': 1, 'entityId': 'bears', 'eventType': 'turnover', 'success': False, 'options': None},
            ]),
            'g2': pd.DataFrame([
                {'periodId': 1, 'entityId': 'aces', 'eventType': '3pt', 'success': True, 'options': {'secondChance': True}},
                {'periodId': 11, 'entityId': 'aces', 'eventType': '2pt', 'success': True, 'options': {'fromTurnover': True}},
                {'periodId': 1, 'entityId': 'cubs', 'eventType': 'turnover', 'success': False, 'options': None},
            ]),
        }

        all_teams = build_team_game_logs(
            fixtures, totals, periods, pbp, id_table, 48, 'REGULAR', 'all', team='all',
        )
        self.assertTrue(all_teams['select_team'])
        self.assertIsNone(all_teams['cards'])

        built = build_team_game_logs(
            fixtures, totals, periods, pbp, id_table, 48, 'REGULAR', 'all',
            team='aces', league='PLG', org_id='org-gl',
        )
        self.assertFalse(built['select_team'])
        self.assertFalse(built['empty'])
        cards = built['cards']
        self.assertEqual(cards['team']['columns'][:4], ['Date', 'Team', 'Opp', 'Min'])
        self.assertNotIn('GP', cards['team']['columns'])
        # Default order: newest game first (g2 on 2026-02-15 before g1 on 2026-01-10)
        rows = cards['team']['rows']
        opp_rows = cards['team']['opp_rows']
        self.assertEqual([r['Date']['text'] for r in rows], ['2026-02-15', '2026-01-10'])
        self.assertEqual([r['Date']['href'] for r in rows], ['/game/plg/g2', '/game/plg/g1'])
        self.assertEqual([r['Team']['text'] for r in rows], ['Aces', 'Aces'])
        self.assertEqual([r['Opp']['text'] for r in rows], ['@ Cubs', 'vs Bears'])
        self.assertEqual([r['Min']['text'] for r in rows], ['200:00', '200:00'])
        # Integer single-game counts (no decimal)
        self.assertEqual([r['PTS']['text'] for r in rows], ['96', '88'])
        self.assertEqual(cards['key']['rows'][0]['FBP2M']['text'], '0')
        self.assertEqual(cards['key']['rows'][1]['FBP2M']['text'], '1')
        # Opp rows
        self.assertEqual([r['Date']['text'] for r in opp_rows], ['', ''])
        self.assertEqual([r['Team']['text'] for r in opp_rows], ['Opp', 'Opp'])
        self.assertEqual([r['Opp']['text'] for r in opp_rows], ['', ''])
        self.assertEqual([r['Min']['text'] for r in opp_rows], ['', ''])
        self.assertEqual([r['PTS']['text'] for r in opp_rows], ['90', '79'])
        # Column-best coloring: Date, Team, Opp, Min uncolored; PTS team winner=96, opp_best=90; TO lower=8 team / 12 opp
        self.assertFalse(rows[0]['Date']['winner'])
        self.assertFalse(rows[0]['Opp']['winner'])
        self.assertFalse(rows[0]['Min']['winner'])
        self.assertTrue(rows[0]['PTS']['winner'])
        self.assertFalse(rows[1]['PTS']['winner'])
        self.assertTrue(opp_rows[0]['PTS']['opp_best'])
        self.assertFalse(opp_rows[1]['PTS']['opp_best'])
        self.assertTrue(rows[0]['TO']['winner'])
        self.assertTrue(opp_rows[0]['TO']['opp_best'])

        # Sort Date asc puts older game first and moves opp_rows along with it
        date_desc = next_team_sort(None, 'Date')
        self.assertEqual(date_desc, {'column': 'Date', 'direction': 'desc'})
        date_asc = next_team_sort(date_desc, 'Date')
        self.assertEqual(date_asc, {'column': 'Date', 'direction': 'asc'})
        self.assertIsNone(next_team_sort(date_asc, 'Date'))
        ordered_date = order_team_cards(cards, date_asc)
        self.assertEqual([r['Date']['text'] for r in ordered_date['team']['rows']], ['2026-01-10', '2026-02-15'])
        self.assertEqual([r['PTS']['text'] for r in ordered_date['team']['opp_rows']], ['79', '90'])

        # Sort Opp asc puts '@ Cubs' before 'vs Bears'
        opp_asc = next_team_sort(None, 'Opp')
        self.assertEqual(opp_asc, {'column': 'Opp', 'direction': 'asc'})
        ordered_opp = order_team_cards(cards, opp_asc)
        self.assertEqual([r['Opp']['text'] for r in ordered_opp['team']['rows']], ['@ Cubs', 'vs Bears'])

        # Overtime period filter keeps only OT game (g2)
        ot_logs = build_team_game_logs(
            fixtures, totals, periods, pbp, id_table, 48, 'REGULAR', '11',
            team='aces', league='PLG', org_id='org-gl',
        )
        self.assertEqual([r['Date']['text'] for r in ot_logs['cards']['team']['rows']], ['2026-02-15'])
        self.assertEqual(ot_logs['cards']['team']['rows'][0]['PTS']['text'], '12')
        self.assertEqual(ot_logs['cards']['key']['rows'][0]['POT2M']['text'], '1')

    def test_pbp_summary_cache_reuses_and_evicts_on_season_change(self):
        from inbound.cache import frame_store
        from synergy_reporter import team_season

        fixtures = [
            _fixture(
                'g1', 'REGULAR', 'CONFIRMED',
                teamIdHome='aces', teamIdAway='bears',
                startTimeLocal='2026-01-10T19:00:00',
            ),
        ]
        id_table = {'aces': 'Aces', 'bears': 'Bears'}
        totals = pd.DataFrame([
            _total('g1', 'aces', minutes='PT200M', points=80, pointsTwoMade=20, pointsTwoAttempted=40),
            _total('g1', 'bears', minutes='PT200M', points=70, pointsTwoMade=18, pointsTwoAttempted=38),
        ])
        periods = pd.DataFrame([
            _period('g1', 'aces', 1, minutes='PT50M', points=20),
            _period('g1', 'bears', 1, minutes='PT50M', points=18),
        ])
        pbp_df = pd.DataFrame([
            {'periodId': 1, 'entityId': 'aces', 'eventType': '2pt', 'success': True, 'options': {'fastBreak': True}},
            {'periodId': 1, 'entityId': 'bears', 'eventType': 'turnover', 'success': False, 'options': None},
        ])
        pbp = {'g1': pbp_df}
        frame_store.pin_season('org-cache', 's1', ['g1'])

        with patch.object(team_season, 'possession_counts', wraps=team_season.possession_counts) as poss_spy, \
                patch.object(team_season, '_flag_split_counts', wraps=team_season._flag_split_counts) as split_spy:
            team_season.build_team_cards(
                fixtures, totals, periods, pbp, id_table, 48, 'REGULAR', 'all',
                team='all', org_id='org-cache',
            )
            self.assertEqual(poss_spy.call_count, 1)
            self.assertEqual(split_spy.call_count, 1)
            self.assertIsNotNone(frame_store.get_pbp_summary('org-cache', 'g1', id(pbp_df)))

            # Game Logs and subsequent Box Score slices reuse the cached PBP summary without re-walking
            team_season.build_team_game_logs(
                fixtures, totals, periods, pbp, id_table, 48, 'REGULAR', 'all',
                team='aces', league='PLG', org_id='org-cache',
            )
            team_season.build_team_cards(
                fixtures, totals, periods, pbp, id_table, 48, 'REGULAR', 'all',
                team='aces', org_id='org-cache',
            )
            self.assertEqual(poss_spy.call_count, 1)
            self.assertEqual(split_spy.call_count, 1)

        # Switching pinned season evicts g1's cached PBP summary
        frame_store.pin_season('org-cache', 's2', ['other-game'])
        self.assertIsNone(frame_store.get_pbp_summary('org-cache', 'g1', id(pbp_df)))


class SummaryIdentityPurgeTests(unittest.TestCase):
    def setUp(self):
        from inbound.cache import frame_store as fs
        self.fs = fs
        fs.clear()

    def tearDown(self):
        self.fs.clear()

    def test_replacing_or_invalidating_pbp_purges_identity_keyed_summaries(self):
        fs = self.fs
        old = pd.DataFrame({'a': [1]})
        fs.store('org', 'f1', playbyplay_df=old)
        for setter in (fs.set_rotation_summary, fs.set_lineup_summary, fs.set_pbp_summary):
            setter('org', 'f1', id(old), {'v': 1})
        new = pd.DataFrame({'a': [2]})
        fs.store('org', 'f1', playbyplay_df=new)
        for getter in (fs.get_rotation_summary, fs.get_lineup_summary, fs.get_pbp_summary):
            self.assertIsNone(getter('org', 'f1', id(old)))
        fs.set_pbp_summary('org', 'f1', id(old), {'stale': True})
        self.assertIsNone(fs.get_pbp_summary('org', 'f1', id(old)))
        fs.set_pbp_summary('org', 'f1', id(new), {'v': 2})
        fs.invalidate_piece('org', 'f1', 'playbyplay_df')
        self.assertIsNone(fs.get_pbp_summary('org', 'f1', id(new)))
        fs.store('org', 'f1', playbyplay_df=new)
        fs.set_lineup_summary('org', 'f1', id(new), {'v': 3})
        fs.mark_stale('org', 'f1')
        self.assertIsNone(fs.get_lineup_summary('org', 'f1', id(new)))
        # Summary writes for an invalidated frame are dropped
        fs.set_rotation_summary('org', 'f1', id(new), {'stale': True})
        self.assertIsNone(fs.get_rotation_summary('org', 'f1', id(new)))
        # team_rotation._ensure_summary respects frame_store lock & superseded guard
        from synergy_reporter import team_rotation as tr
        game = {'fixture_id': 'f1', 'home': 'h', 'away': 'a', 'pbp': new}
        with patch.object(tr, 'infer_opening_five', return_value=['p1', 'p2', 'p3', 'p4', 'p5']), \
                patch.object(tr, '_walk_payload', return_value={'ok': True}), \
                patch.object(tr, 'team_on_court_seconds', return_value=10):
            # While f1 is marked stale (playbyplay_df=None), summary is NOT cached
            tr._ensure_summary('org', game, 'h')
            self.assertIsNone(fs.get_rotation_summary('org', 'f1', id(new)))
            fs.store('org', 'f1', playbyplay_df=new)
            tr._ensure_summary('org', game, 'h')
            self.assertIsNotNone(fs.get_rotation_summary('org', 'f1', id(new)))

    def test_pbp_missing_ignores_expired_finished_ttl_for_chip_slice(self):
        from synergy_reporter import team_season as ts
        fs = self.fs
        pbp = pd.DataFrame({'eventType': ['shot']})
        fs.store('org', 'f-done', status='FINISHED', playbyplay_df=pbp, touch=('playbyplay_df',))
        # Simulate TTL expiry (> 30s) on a FINISHED frame still present in memory
        frame = fs.peek('org', 'f-done')
        frame.times['playbyplay_df'] -= 60.0
        rows = [{'fixtureId': 'f-done', 'status': 'FINISHED'}]
        self.assertEqual(len(ts._pbp_pending('org', rows)), 1)
        self.assertEqual(ts._pbp_missing('org', rows), [])
        # When evicted (frame is None), _pbp_missing detects it
        fs.clear()
        self.assertEqual(len(ts._pbp_missing('org', rows)), 1)
