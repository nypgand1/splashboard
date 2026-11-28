import json
import unittest

import pandas as pd

from synergy_reporter.rotation import (
    KILL_COLOR,
    KILL_ROW,
    LOWER_SEAM_INK,
    away_lane_height,
    build_rotation_figure,
    build_rotation_payload,
    report_rotation_figure,
    stop_seam_spacing,
    clock_to_seconds,
    contrast_text_color,
    detect_kills,
    detect_runs,
    format_kill_label,
    GAME_END_DESC,
    NOW_DESC,
    format_run_label,
    live_playhead_t,
    quarter_seconds_for_season,
    margin_tick_span,
    period_clock_label,
    period_label,
    player_on_court,
    possession_trips,
    relative_luminance,
    score_text_colors,
)


def _pbp(rows):
    return pd.DataFrame(rows)


def _kill_frame(home, away, rows):
    frame = []
    for row in rows:
        item = {
            'periodId': 1,
            'subType': None,
            'success': None,
            'entityId': home,
            'personId': None,
            'scores': None,
            home: ['p1'],
            away: ['p2'],
        }
        item.update(row)
        frame.append(item)
    return _pbp(frame)


def _kill_payload(home, away, rows):
    return build_rotation_payload(
        _kill_frame(home, away, rows),
        starter_dict={home: ['p1'], away: ['p2']},
        id_table={home: 'Home', away: 'Away', 'p1': 'A', 'p2': 'B'},
        home_team_id=home,
        away_team_id=away,
    )


class MarginTickTests(unittest.TestCase):
    def test_span_is_multiple_of_five(self):
        self.assertEqual(margin_tick_span([0]), 5)
        self.assertEqual(margin_tick_span([3, -2]), 5)
        self.assertEqual(margin_tick_span([19]), 20)
        self.assertEqual(margin_tick_span([-20, 11]), 20)
        self.assertEqual(margin_tick_span([21]), 25)


class PeriodLabelTests(unittest.TestCase):
    def test_regulation_and_official_overtime(self):
        self.assertEqual(period_label(1), '1Q')
        self.assertEqual(period_label(4), '4Q')
        self.assertEqual(period_label(11), 'OT')
        self.assertEqual(period_label(12), '2OT')

    def test_legacy_period_five_still_reads_as_ot(self):
        self.assertEqual(period_label(5), 'OT')


class ClockTests(unittest.TestCase):
    def test_parses_synergy_clock(self):
        self.assertEqual(clock_to_seconds('PT10M00S'), 600)
        self.assertEqual(clock_to_seconds('PT00M30S'), 30)
        self.assertEqual(clock_to_seconds('PT09M05S'), 545)


class RotationPayloadTests(unittest.TestCase):
    def test_full_and_partial_minute_play_time(self):
        home, away = 'home-id', 'away-id'
        p1 = 'p1'
        df = _pbp([
            {
                'periodId': 1,
                'clock': 'PT02M00S',
                'eventType': 'period',
                'subType': 'start',
                'entityId': home,
                'personId': None,
                'scores': None,
                home: [p1],
                away: [],
            },
            {
                'periodId': 1,
                'clock': 'PT00M30S',
                'eventType': 'substitution',
                'subType': 'out',
                'entityId': home,
                'personId': p1,
                'scores': None,
                home: [],
                away: [],
            },
        ])
        payload = build_rotation_payload(
            df,
            starter_dict={home: [p1], away: []},
            id_table={home: 'Home', away: 'Away', p1: 'Starter'},
            home_team_id=home,
            away_team_id=away,
        )

        home_player = payload['teams'][0]['players'][0]
        self.assertEqual(len(home_player['stints']), 1)
        self.assertEqual(home_player['stints'][0], {'start': 0.0, 'end': 90.0, 'pm': 0})
        self.assertEqual(home_player['seconds'], 90)


    def test_score_margin_and_run_detection(self):
        home, away = 'home-id', 'away-id'
        df = _pbp([
            {
                'periodId': 1,
                'clock': 'PT02M00S',
                'eventType': 'period',
                'subType': 'start',
                'entityId': home,
                'personId': None,
                'scores': json.dumps({home: 0, away: 0}),
                home: ['p1'],
                away: ['p2'],
            },
            {
                'periodId': 1,
                'clock': 'PT01M00S',
                'eventType': '3pt',
                'subType': None,
                'success': 1,
                'entityId': home,
                'personId': 'p1',
                'scores': json.dumps({home: 10, away: 2}),
                home: ['p1'],
                away: ['p2'],
            },
            {
                'periodId': 1,
                'clock': 'PT00M00S',
                'eventType': 'period',
                'subType': 'end',
                'entityId': None,
                'personId': None,
                'scores': json.dumps({home: 10, away: 2}),
                home: ['p1'],
                away: ['p2'],
            },
        ])
        payload = build_rotation_payload(
            df,
            starter_dict={home: ['p1'], away: ['p2']},
            id_table={home: 'Home', away: 'Away', 'p1': 'A', 'p2': 'B'},
            home_team_id=home,
            away_team_id=away,
        )
        margins = {(round(p['t']), p['margin']) for p in payload['margin']}
        self.assertIn((0, 0), margins)
        self.assertIn((60, 8), margins)
        self.assertTrue(len(payload['runs']) >= 1)
        self.assertEqual(payload['runs'][0]['side'], 'home')
        self.assertEqual(payload['runs'][0]['home_pts'], 10)
        self.assertEqual(payload['runs'][0]['away_pts'], 2)

    def test_score_label_uses_event_type_when_subtype_is_missing(self):
        home, away = 'home-id', 'away-id'
        df = _pbp([
            {
                'periodId': 1,
                'clock': 'PT02M00S',
                'eventType': 'period',
                'subType': 'start',
                'entityId': home,
                'personId': None,
                'scores': json.dumps({home: 0, away: 0}),
                home: ['p1'],
                away: ['p2'],
            },
            {
                'periodId': 1,
                'clock': 'PT01M30S',
                'eventType': '3pt',
                'success': 1,
                'entityId': home,
                'personId': 'p1',
                'scores': json.dumps({home: 3, away: 0}),
                home: ['p1'],
                away: ['p2'],
            },
            {
                'periodId': 1,
                'clock': 'PT01M00S',
                'eventType': 'freeThrow',
                'success': 1,
                'entityId': home,
                'personId': 'p1',
                'scores': json.dumps({home: 4, away: 0}),
                home: ['p1'],
                away: ['p2'],
            },
        ])
        missing = df.loc[df['eventType'].isin(['3pt', 'freeThrow']), 'subType']
        self.assertTrue(missing.map(lambda value: isinstance(value, float) and pd.isna(value)).all())
        payload = build_rotation_payload(
            df,
            starter_dict={home: ['p1'], away: ['p2']},
            id_table={home: 'Home', away: 'Away', 'p1': 'A', 'p2': 'B'},
            home_team_id=home,
            away_team_id=away,
        )
        descs = [point['desc'] for point in payload['margin']]
        self.assertIn('A 3PT', descs)
        self.assertIn('A FT', descs)

    def test_margin_hover_uses_event_type_and_lists_same_clock_scores(self):
        home, away = 'home-id', 'away-id'
        lineup = {home: ['p1'], away: ['p2']}
        df = _pbp([
            {
                'periodId': 1, 'clock': 'PT10M00S', 'eventType': 'period', 'subType': 'start',
                'entityId': home, 'personId': None, 'scores': json.dumps({home: 0, away: 0}),
                **lineup,
            },
            {
                'periodId': 1, 'clock': 'PT09M00S', 'eventType': '3pt', 'subType': 'jumpshot',
                'success': 1, 'entityId': home, 'personId': 'p1',
                'scores': json.dumps({home: 3, away: 0}), **lineup,
            },
            {
                'periodId': 1, 'clock': 'PT08M00S', 'eventType': '2pt', 'subType': 'layup',
                'success': 1, 'entityId': away, 'personId': 'p2',
                'scores': json.dumps({home: 3, away: 2}), **lineup,
            },
            {
                'periodId': 1, 'clock': 'PT07M00S', 'eventType': 'freeThrow', 'subType': '1Of2',
                'success': 1, 'entityId': home, 'personId': 'p1',
                'scores': json.dumps({home: 4, away: 2}), **lineup,
            },
            {
                'periodId': 1, 'clock': 'PT06M00S', 'eventType': '2pt', 'subType': 'layup',
                'success': 1, 'entityId': home, 'personId': 'p1',
                'scores': json.dumps({home: 6, away: 2}), **lineup,
            },
            {
                'periodId': 1, 'clock': 'PT06M00S', 'eventType': 'freeThrow', 'subType': '3Of3',
                'success': 1, 'entityId': home, 'personId': 'p1',
                'scores': json.dumps({home: 7, away: 2}), **lineup,
            },
            {
                'periodId': 1, 'clock': 'PT05M00S', 'eventType': 'foul', 'subType': 'personal',
                'entityId': home, 'personId': 'p1',
                'scores': json.dumps({home: 8, away: 2}), **lineup,
            },
        ])
        with self.assertLogs('synergy.unexpected', level='WARNING') as caught:
            payload = build_rotation_payload(
                df,
                starter_dict={home: ['p1'], away: ['p2']},
                id_table={home: 'Home', away: 'Away', 'p1': 'A', 'p2': 'B'},
                home_team_id=home,
                away_team_id=away,
            )
        by_score = {
            (point['home_score'], point['away_score']): point['desc']
            for point in payload['margin']
        }
        self.assertEqual(by_score[(3, 0)], 'A 3PT')
        self.assertEqual(by_score[(3, 2)], 'B 2PT')
        self.assertEqual(by_score[(4, 2)], 'A FT')
        self.assertEqual(by_score[(7, 2)], 'A 2PT\nA FT')
        self.assertNotIn((6, 2), by_score)
        foul = next(
            point for point in payload['margin']
            if point['home_score'] == 8 and point['desc'] != 'Game end'
        )
        self.assertEqual(foul['desc'], 'A')
        self.assertEqual(len(caught.output), 1)
        warning = caught.output[0]
        self.assertIn('eventType=foul', warning)
        self.assertIn('subType=personal', warning)
        self.assertIn('periodId=1', warning)
        self.assertIn('clock=PT05M00S', warning)
        self.assertIn('home=7->8', warning)
        self.assertIn('away=2->2', warning)
        fig = build_rotation_figure(payload)
        hover = next(trace.hovertext for trace in fig.data if trace.yaxis == 'y2' and trace.hovertext)
        combined = next(text for text in hover if 'A 2PT' in text)
        self.assertIn('A FT', combined)
        self.assertLess(combined.index('A 2PT'), combined.index('A FT'))
        unknown = next(text for text in hover if 'Away 2 - 8 Home' in text)
        self.assertEqual(unknown.split('<br>')[-1], 'A')

    def test_ot_appends_buckets_after_regulation(self):
        home, away = 'home-id', 'away-id'
        df = _pbp([
            {
                'periodId': 1,
                'clock': 'PT01M00S',
                'eventType': 'period',
                'subType': 'start',
                'entityId': home,
                'personId': None,
                'scores': None,
                home: ['p1'],
                away: [],
            },
            {
                'periodId': 5,
                'clock': 'PT01M00S',
                'eventType': 'period',
                'subType': 'start',
                'entityId': home,
                'personId': None,
                'scores': None,
                home: ['p1'],
                away: [],
            },
        ])
        payload = build_rotation_payload(
            df,
            starter_dict={home: ['p1'], away: []},
            id_table={home: 'Home', away: 'Away', 'p1': 'A'},
            home_team_id=home,
            away_team_id=away,
        )
        self.assertEqual([b['period_label'] for b in payload['buckets']], ['1Q', 'OT'])

    def test_official_overtime_period_eleven_is_ot(self):
        home, away = 'home-id', 'away-id'
        df = _pbp([
            {
                'periodId': 1,
                'clock': 'PT01M00S',
                'eventType': 'period',
                'subType': 'start',
                'entityId': home,
                'personId': None,
                'scores': None,
                home: ['p1'],
                away: [],
            },
            {
                'periodId': 11,
                'clock': 'PT01M00S',
                'eventType': 'period',
                'subType': 'start',
                'entityId': home,
                'personId': None,
                'scores': None,
                home: ['p1'],
                away: [],
            },
        ])
        payload = build_rotation_payload(
            df,
            starter_dict={home: ['p1'], away: []},
            id_table={home: 'Home', away: 'Away', 'p1': 'A'},
            home_team_id=home,
            away_team_id=away,
        )
        self.assertEqual([b['period_label'] for b in payload['buckets']], ['1Q', 'OT'])
        self.assertEqual(payload['teams'][0]['side'], 'home')
        self.assertEqual(payload['teams'][1]['side'], 'away')

    def test_players_sorted_by_first_on_then_jersey(self):
        home, away = 'home-id', 'away-id'
        df = _pbp([
            {
                'periodId': 1,
                'clock': 'PT10M00S',
                'eventType': 'period',
                'subType': 'start',
                'entityId': None,
                'personId': None,
                'scores': None,
                home: ['p1', 'p2'],
                away: [],
            },
            {
                'periodId': 1,
                'clock': 'PT06M00S',
                'eventType': 'substitution',
                'subType': 'in',
                'entityId': home,
                'personId': 'p3',
                'scores': None,
                home: ['p1', 'p3'],
                away: [],
            },
        ])
        payload = build_rotation_payload(
            df,
            starter_dict={home: ['p1', 'p2'], away: []},
            id_table={home: 'Home', away: 'Away', 'p1': 'Late', 'p2': 'Early', 'p3': 'Bench'},
            home_team_id=home,
            away_team_id=away,
            roster=[
                {'entityId': home, 'personId': 'p1', 'shirtNumber': 23, 'starter': True},
                {'entityId': home, 'personId': 'p2', 'shirtNumber': 5, 'starter': True},
                {'entityId': home, 'personId': 'p3', 'shirtNumber': 1, 'starter': False},
            ],
        )
        labels = [p['label'] for p in payload['teams'][0]['players']]
        self.assertEqual(labels, ['#5 Early', '#23 Late', '#1 Bench'])

    def test_dnp_sorted_last_and_jersey_label(self):
        home, away = 'home-id', 'away-id'
        df = _pbp([
            {
                'periodId': 1,
                'clock': 'PT10M00S',
                'eventType': 'period',
                'subType': 'start',
                'entityId': None,
                'personId': None,
                'scores': None,
                home: ['p1'],
                away: [],
            },
        ])
        payload = build_rotation_payload(
            df,
            starter_dict={home: ['p1'], away: []},
            id_table={home: 'Home', away: 'Away', 'p1': 'Active', 'p2': 'DNP'},
            home_team_id=home,
            away_team_id=away,
            roster=[
                {'entityId': home, 'personId': 'p1', 'shirtNumber': 10, 'starter': True},
                {'entityId': home, 'personId': 'p2', 'shirtNumber': 2, 'starter': False},
            ],
        )
        players = payload['teams'][0]['players']
        self.assertEqual([p['label'] for p in players], ['#10 Active', '#2 DNP'])
        self.assertFalse(players[0]['dnp'])
        self.assertTrue(players[1]['dnp'])


class KillDetectionTests(unittest.TestCase):
    def test_three_empty_opponent_trips_are_one_kill_when_we_score(self):
        home, away = 'home-id', 'away-id'
        payload = _kill_payload(home, away, [
            {'clock': 'PT02M00S', 'eventType': 'period', 'subType': 'start'},
            {'clock': 'PT01M40S', 'eventType': '2pt', 'success': 0, 'entityId': away},
            {'clock': 'PT01M30S', 'eventType': 'rebound', 'subType': 'defensive', 'entityId': home},
            {'clock': 'PT01M10S', 'eventType': '2pt', 'success': 1, 'entityId': home},
            {'clock': 'PT00M50S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'clock': 'PT00M30S', 'eventType': '2pt', 'success': 0, 'entityId': away},
            {'clock': 'PT00M10S', 'eventType': 'rebound', 'subType': 'defensive', 'entityId': home},
            {'clock': 'PT00M00S', 'eventType': 'period', 'subType': 'end', 'entityId': None},
        ])
        self.assertEqual(len(payload['kills']), 1)
        kill = payload['kills'][0]
        self.assertEqual(kill['side'], 'home')
        self.assertEqual(kill['stops'], 3)
        self.assertAlmostEqual(kill['start'], 0.0)
        self.assertAlmostEqual(kill['end'], 110.0)

    def test_one_made_free_throw_breaks_the_streak(self):
        home, away = 'home-id', 'away-id'
        payload = _kill_payload(home, away, [
            {'clock': 'PT02M00S', 'eventType': 'period', 'subType': 'start'},
            {'clock': 'PT01M50S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'clock': 'PT01M40S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'clock': 'PT01M20S', 'eventType': 'freeThrow', 'subType': '1Of1', 'success': 1, 'entityId': away},
            {'clock': 'PT01M00S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'clock': 'PT00M40S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
        ])
        self.assertEqual(payload['kills'], [])

    def test_five_stops_stay_one_kill_across_the_quarter(self):
        home, away = 'home-id', 'away-id'
        payload = _kill_payload(home, away, [
            {'periodId': 1, 'clock': 'PT01M00S', 'eventType': 'period', 'subType': 'start'},
            {'periodId': 1, 'clock': 'PT00M40S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 1, 'clock': 'PT00M20S', 'eventType': '2pt', 'success': 1, 'entityId': home},
            {'periodId': 1, 'clock': 'PT00M05S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 1, 'clock': 'PT00M00S', 'eventType': 'period', 'subType': 'end', 'entityId': None},
            {'periodId': 2, 'clock': 'PT01M00S', 'eventType': 'period', 'subType': 'start'},
            {'periodId': 2, 'clock': 'PT00M50S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 2, 'clock': 'PT00M40S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 2, 'clock': 'PT00M20S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
        ])
        self.assertEqual(len(payload['kills']), 1)
        kill = payload['kills'][0]
        self.assertEqual(kill['side'], 'home')
        self.assertEqual(kill['stops'], 5)
        self.assertAlmostEqual(kill['start'], 0.0)
        self.assertAlmostEqual(kill['end'], 100.0)

    def test_halftime_splits_a_stop_streak_and_overtime_does_not(self):
        home, away = 'home-id', 'away-id'
        before = [
            {'offense': away, 'points': 0, 'start': 10, 'end': 20},
            {'offense': away, 'points': 0, 'start': 30, 'end': 40},
        ]
        after = [
            {'offense': away, 'points': 0, 'start': 70, 'end': 80},
        ]
        self.assertEqual(detect_kills(before + after, home, away, halftime=65), [])
        self.assertEqual(detect_kills(before + after, home, away)[0]['stops'], 3)
        both = before + [
            {'offense': away, 'points': 0, 'start': 50, 'end': 60},
        ] + [
            {'offense': away, 'points': 0, 'start': 80, 'end': 90},
            {'offense': away, 'points': 0, 'start': 100, 'end': 110},
            {'offense': away, 'points': 0, 'start': 120, 'end': 130},
        ]
        kills = detect_kills(both, home, away, halftime=65)
        self.assertEqual([kill['stops'] for kill in kills], [3, 3])
        self.assertLess(kills[0]['end'], 65)
        self.assertGreaterEqual(kills[1]['start'], 65)
        late = [
            {'offense': away, 'points': 0, 'start': 2700, 'end': 2710},
            {'offense': away, 'points': 0, 'start': 2720, 'end': 2730},
            {'offense': away, 'points': 0, 'start': 2800, 'end': 2810},
        ]
        self.assertEqual(detect_kills(late, home, away, halftime=1440)[0]['stops'], 3)

    def test_payload_splits_stops_across_halftime(self):
        home, away = 'home-id', 'away-id'
        payload = _kill_payload(home, away, [
            {'periodId': 2, 'clock': 'PT01M00S', 'eventType': 'period', 'subType': 'start'},
            {'periodId': 2, 'clock': 'PT00M40S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 2, 'clock': 'PT00M20S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 2, 'clock': 'PT00M05S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 3, 'clock': 'PT01M00S', 'eventType': 'period', 'subType': 'start'},
            {'periodId': 3, 'clock': 'PT00M40S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 3, 'clock': 'PT00M20S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 3, 'clock': 'PT00M05S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
        ])
        self.assertEqual([kill['stops'] for kill in payload['kills']], [3, 3])
        self.assertLess(payload['kills'][0]['end'], payload['kills'][1]['start'])

    def test_technical_free_throw_does_not_break_or_count(self):
        home, away = 'home-id', 'away-id'
        payload = _kill_payload(home, away, [
            {'clock': 'PT02M00S', 'eventType': 'period', 'subType': 'start'},
            {'clock': 'PT01M40S', 'eventType': '2pt', 'success': 0, 'entityId': away},
            {'clock': 'PT01M30S', 'eventType': 'rebound', 'subType': 'defensive', 'entityId': home},
            {'clock': 'PT01M10S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'clock': 'PT01M00S', 'eventType': 'foul', 'subType': 'technical', 'entityId': home},
            {'clock': 'PT00M55S', 'eventType': 'freeThrow', 'subType': '1Of1', 'success': 1, 'entityId': away},
            {'clock': 'PT00M40S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
        ])
        self.assertEqual(len(payload['kills']), 1)
        self.assertEqual(payload['kills'][0]['stops'], 3)
        self.assertEqual(payload['kills'][0]['side'], 'home')

    def test_scrambled_ft_rebound_does_not_inflate_kill_stops(self):
        # PLG 072b26d3 3Q 11:21 pattern: 1Of2(made) -> opp def reb -> 2Of2(miss)
        home, away = 'home-id', 'away-id'
        payload = _kill_payload(home, away, [
            {'periodId': 3, 'clock': 'PT12M00S', 'eventType': 'period', 'subType': 'start'},
            {'periodId': 3, 'clock': 'PT11M21S', 'eventType': 'foul', 'subType': 'personal', 'entityId': away},
            {'periodId': 3, 'clock': 'PT11M21S', 'eventType': 'freeThrow', 'subType': '1Of2', 'success': 1, 'entityId': home},
            {'periodId': 3, 'clock': 'PT11M21S', 'eventType': 'rebound', 'subType': 'defensive', 'entityId': away},
            {'periodId': 3, 'clock': 'PT11M21S', 'eventType': 'freeThrow', 'subType': '2Of2', 'success': 0, 'entityId': home},
            {'periodId': 3, 'clock': 'PT11M00S', 'eventType': '2pt', 'success': 1, 'entityId': away},
            {'periodId': 3, 'clock': 'PT10M40S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': home},
            {'periodId': 3, 'clock': 'PT10M20S', 'eventType': '2pt', 'success': 1, 'entityId': away},
            {'periodId': 3, 'clock': 'PT10M00S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': home},
            {'periodId': 3, 'clock': 'PT09M40S', 'eventType': '2pt', 'success': 1, 'entityId': away},
            {'periodId': 3, 'clock': 'PT09M20S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': home},
        ])
        self.assertEqual(len(payload['kills']), 1)
        kill = payload['kills'][0]
        self.assertEqual(kill['side'], 'away')
        self.assertEqual(kill['stops'], 3)
        # First stop aligns to prior Away make (PT11M00S => t=60.0), not the 11:21 FT trip
        self.assertAlmostEqual(kill['start'], 60.0)
        self.assertAlmostEqual(kill['end'], 160.0)

    def test_2q_buzzer_stop_stays_in_1h_and_3q_starts_new_kill(self):
        home, away = 'home-id', 'away-id'
        payload = _kill_payload(home, away, [
            {'periodId': 2, 'clock': 'PT01M00S', 'eventType': 'period', 'subType': 'start'},
            {'periodId': 2, 'clock': 'PT00M45S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 2, 'clock': 'PT00M25S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 2, 'clock': 'PT00M05S', 'eventType': '2pt', 'success': 0, 'entityId': away},
            {'periodId': 2, 'clock': 'PT00M00S', 'eventType': 'period', 'subType': 'end', 'entityId': None},
            {'periodId': 3, 'clock': 'PT01M00S', 'eventType': 'period', 'subType': 'start'},
            {'periodId': 3, 'clock': 'PT00M40S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 3, 'clock': 'PT00M20S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
            {'periodId': 3, 'clock': 'PT00M05S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': away},
        ])
        self.assertEqual([kill['stops'] for kill in payload['kills']], [3, 3])
        self.assertAlmostEqual(payload['kills'][0]['end'], 60.0)
        self.assertAlmostEqual(payload['kills'][1]['start'], 60.0)

    def test_unended_trip_advances_prev_boundary_watermark(self):
        home, away = 'home-id', 'away-id'
        periods = [{'id': 1, 'label': '1Q', 'seconds': 120, 'start': 0.0, 'end': 120.0}]
        # Manually annotated frame with an unended middle trip (poss_end=False)
        df = pd.DataFrame([
            {'periodId': 1, 'clock': 'PT01M40S', 'eventType': 'turnover', 'success': None, 'entityId': away, 'poss_id': 1, 'poss_end': True, 'poss_team_id': away},
            {'periodId': 1, 'clock': 'PT01M10S', 'eventType': 'rebound', 'subType': 'defensive', 'success': None, 'entityId': home, 'poss_id': 2, 'poss_end': False, 'poss_team_id': home},
            {'periodId': 1, 'clock': 'PT00M40S', 'eventType': 'turnover', 'success': None, 'entityId': away, 'poss_id': 3, 'poss_end': True, 'poss_team_id': away},
        ])
        trips = possession_trips(df, periods)
        self.assertEqual(len(trips), 2)
        self.assertAlmostEqual(trips[0]['start'], 0.0)
        self.assertAlmostEqual(trips[0]['end'], 20.0)
        # Trip 3 aligns to skipped Trip 2's timestamp (50.0), not Trip 1's end (20.0)
        self.assertAlmostEqual(trips[1]['start'], 50.0)
        self.assertAlmostEqual(trips[1]['end'], 80.0)


class ContrastTextTests(unittest.TestCase):
    def test_luminance_black_is_zero_white_is_one(self):
        self.assertAlmostEqual(relative_luminance('#000000'), 0.0, places=4)
        self.assertAlmostEqual(relative_luminance('#ffffff'), 1.0, places=4)

    def test_dark_fill_uses_white_text(self):
        self.assertEqual(contrast_text_color('rgb(8,48,107)'), '#ffffff')
        self.assertEqual(contrast_text_color('#1e293b'), '#ffffff')

    def test_light_fill_uses_dark_text(self):
        self.assertEqual(contrast_text_color('rgb(255,247,251)'), '#1e293b')
        self.assertEqual(contrast_text_color('#f8fafc'), '#1e293b')


class RotationFigureTests(unittest.TestCase):
    def _payload(self):
        return {
            'periods': [{'id': 1, 'label': '1Q', 'seconds': 120, 'start': 0.0, 'end': 120.0}],
            'buckets': [
                {'periodId': 1, 'period_label': '1Q', 'minute': 0, 'label': '1Q', 'start': 0.0, 'end': 60.0},
                {'periodId': 1, 'period_label': '1Q', 'minute': 1, 'label': '1Q', 'start': 60.0, 'end': 120.0},
            ],
            'teams': [
                {
                    'team_id': 'h',
                    'team_name': 'Home',
                    'side': 'home',
                    'players': [{'label': 'A', 'stints': [{'start': 0.0, 'end': 60.0}]}],
                },
                {
                    'team_id': 'a',
                    'team_name': 'Away',
                    'side': 'away',
                    'players': [{'label': 'B', 'stints': [{'start': 60.0, 'end': 120.0}]}],
                },
            ],
            'margin': [{'t': 0.0, 'margin': 0}, {'t': 120.0, 'margin': 4}],
            'runs': [{'side': 'home', 'home_pts': 10, 'away_pts': 2, 'start': 0.0, 'end': 60.0, 'delta': 8}],
        }

    def test_figure_structure_is_3_subpanels(self):
        payload = self._payload()
        payload['runs'] = [
            {'side': 'home', 'home_pts': 10, 'away_pts': 2, 'start': 0.0, 'end': 60.0, 'delta': 8},
            {'side': 'away', 'home_pts': 0, 'away_pts': 8, 'start': 60.0, 'end': 120.0, 'delta': 8},
        ]
        fig = build_rotation_figure(payload)
        # Y-axes: y (away gantt), y2 (margin), y3 (home gantt)
        margin_traces = [trace for trace in fig.data if trace.type == 'scatter' and trace.yaxis == 'y2']
        self.assertTrue(len(margin_traces) >= 3)  # positive fill, negative fill, and main step-line
        self.assertEqual(list(fig.layout.yaxis2.range), [-5, 5])
        bars = [trace for trace in fig.data if trace.type == 'bar']
        self.assertTrue(len(bars) >= 2)
        
        # Away run grows up from the top of the margin. Home run grows down.
        annotations = [ann for ann in fig.layout.annotations if ann.text in ('<b>10-2</b>', '<b>8-0</b>')]
        self.assertEqual(len(annotations), 2)
        home_ann = next(ann for ann in annotations if ann.text == '<b>10-2</b>')
        away_ann = next(ann for ann in annotations if ann.text == '<b>8-0</b>')
        self.assertEqual(away_ann.y, 5)
        self.assertEqual(away_ann.yanchor, 'bottom')
        self.assertEqual(away_ann.yshift, 2)
        self.assertEqual(home_ann.y, -5)
        self.assertEqual(home_ann.yanchor, 'top')
        self.assertEqual(home_ann.yshift, -2)
        self.assertEqual(home_ann.font.size, 11)
        self.assertEqual(home_ann.font.color, '#0077b6')
        self.assertEqual(away_ann.font.size, 11)
        self.assertEqual(away_ann.font.color, '#475569')
        for name in ('Home', 'Away'):
            title = next(ann for ann in fig.layout.annotations if ann.text == name)
            self.assertEqual(title.font.size, 14)
            self.assertEqual(title.font.color, '#1e293b')

    def test_margin_grows_toward_the_leading_team(self):
        payload = self._payload()
        payload['margin'] = [
            {
                't': 0.0,
                'margin': 0,
                'home_score': 0,
                'away_score': 0,
                'clock_label': '1Q 02:00',
            },
            {
                't': 60.0,
                'margin': 4,
                'home_score': 10,
                'away_score': 6,
                'clock_label': '1Q 01:00',
                'desc': 'A 2PT',
            },
            {
                't': 120.0,
                'margin': -3,
                'home_score': 10,
                'away_score': 13,
                'clock_label': '1Q 00:00',
                'desc': 'B 3PT',
            },
        ]
        tab = build_rotation_figure(payload)
        report = report_rotation_figure(payload)

        def step(fig):
            return next(trace for trace in fig.data if trace.yaxis == 'y2' and trace.hovertext)

        def fill(fig, color):
            return next(
                trace for trace in fig.data
                if trace.yaxis == 'y2' and trace.fillcolor == color
            )

        for fig in (tab, report):
            self.assertEqual(list(step(fig).y), [0, -4, 3])
            self.assertEqual(list(fill(fig, 'rgba(0, 119, 182, 0.20)').y), [0, -4, 0])
            self.assertEqual(list(fill(fig, 'rgba(148, 163, 184, 0.25)').y), [0, 0, 3])
            self.assertEqual(list(fig.layout.yaxis2.range), [-5, 5])
        hovers = list(step(tab).hovertext)
        self.assertIn('Away 6 - 10 Home (-4)', hovers[1])
        self.assertIn('A 2PT', hovers[1])
        self.assertIn('Away 13 - 10 Home (+3)', hovers[2])

    def test_momentum_run_breaks_when_opponent_answers_with_4_pts(self):
        home, away = 'home-id', 'away-id'
        # Home goes on 8-0 run, then away scores 4 consecutive points
        events = [
            (0.0, 0, 0),
            (30.0, 3, 0),
            (60.0, 6, 0),
            (90.0, 8, 0),    # Home 8-0 run (delta=8)
            (120.0, 8, 2),   # Away +2
            (150.0, 8, 5),   # Away +3 (total 5 consecutive -> momentum broken!)
            (180.0, 11, 5),
        ]
        runs = detect_runs(events, min_delta=8)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]['side'], 'home')
        self.assertEqual(runs[0]['home_pts'], 8)
        self.assertEqual(runs[0]['away_pts'], 0)
        self.assertEqual(runs[0]['end'], 90.0)

    def test_run_end_is_max_delta_not_trailing_opponent_points(self):
        events = [
            (0.0, 0, 0),
            (30.0, 8, 0),
            (60.0, 8, 2),
            (90.0, 8, 4),
        ]
        runs = detect_runs(events, min_delta=8)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]['home_pts'], 8)
        self.assertEqual(runs[0]['away_pts'], 0)
        self.assertEqual(runs[0]['end'], 30.0)
        self.assertEqual(runs[0]['start'], 30.0)

    def test_run_start_drops_a_basket_after_a_two_minute_gap(self):
        events = [
            (0.0, 0, 0),
            (30.0, 3, 0),
            (230.0, 6, 0),
            (260.0, 11, 0),
        ]
        runs = detect_runs(events, min_delta=8)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]['home_pts'], 8)
        self.assertEqual(runs[0]['away_pts'], 0)
        self.assertEqual(runs[0]['start'], 230.0)
        self.assertEqual(runs[0]['end'], 260.0)

    def test_run_keeps_the_wide_stretch_when_the_net_dips(self):
        events = [
            (0.0, 0, 0),
            (10.0, 0, 3),
            (20.0, 0, 5),
            (30.0, 2, 5),
            (40.0, 2, 8),
            (50.0, 2, 10),
            (60.0, 4, 10),
            (70.0, 4, 13),
            (80.0, 4, 16),
            (90.0, 4, 18),
        ]
        runs = detect_runs(events, min_delta=8)
        self.assertEqual(
            [(run['side'], run['home_pts'], run['away_pts'], run['start'], run['end']) for run in runs],
            [('away', 4, 18, 10.0, 90.0)],
        )

    def test_run_end_stops_at_the_first_tied_net(self):
        events = [
            (0.0, 0, 0),
            (30.0, 8, 0),
            (50.0, 8, 2),
            (70.0, 10, 2),
        ]
        runs = detect_runs(events, min_delta=8)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]['home_pts'], 8)
        self.assertEqual(runs[0]['away_pts'], 0)
        self.assertEqual(runs[0]['end'], 30.0)

    def test_four_unanswered_points_split_two_surges(self):
        events = [
            (0.0, 0, 0),
            (10.0, 10, 0),
            (20.0, 10, 4),
            (30.0, 20, 4),
        ]
        runs = detect_runs(events, min_delta=8)
        self.assertEqual(
            [(run['home_pts'], run['away_pts'], run['start']) for run in runs],
            [(10, 0, 10.0), (10, 0, 30.0)],
        )

    def test_run_does_not_cross_halftime(self):
        events = [
            (0.0, 0, 0),
            (10.0, 0, 5),
            (40.0, 0, 10),
        ]
        self.assertEqual(detect_runs(events, min_delta=8, halftime=25), [])
        self.assertEqual(detect_runs(events, min_delta=8)[0]['away_pts'], 10)

    def test_run_excludes_slow_blowout_with_high_opponent_scoring(self):
        # 27-18 (delta=9, but opponent scored 18 points) should NOT be considered a Run
        events = [
            (0.0, 0, 0),
            (60.0, 3, 2),
            (120.0, 6, 4),
            (180.0, 9, 6),
            (240.0, 12, 8),
            (300.0, 15, 10),
            (360.0, 18, 12),
            (420.0, 21, 14),
            (480.0, 24, 16),
            (540.0, 27, 18),
        ]
        runs = detect_runs(events, min_delta=8)
        self.assertEqual(len(runs), 0)

    def test_opening_game_runs_use_the_wide_stretch(self):
        # Collapsed scoreboard for PLG 51b84508, home-away. Halftime is elapsed 1440.
        events = [
            (0.0, 0, 0), (30.0, 3, 0), (55.0, 3, 2), (108.0, 3, 4), (127.0, 3, 7),
            (144.0, 5, 7), (175.0, 5, 9), (195.0, 5, 11), (275.0, 5, 14), (318.0, 5, 17),
            (359.0, 5, 20), (417.0, 6, 20), (462.0, 6, 22), (479.0, 8, 22), (508.0, 10, 22),
            (536.0, 12, 22), (557.0, 12, 24), (613.0, 14, 24), (635.0, 14, 27), (691.0, 15, 27),
            (728.0, 17, 27), (803.0, 17, 29), (840.0, 19, 29), (872.0, 19, 31), (920.0, 21, 31),
            (956.0, 23, 31), (1013.0, 23, 33), (1038.0, 25, 33), (1079.0, 27, 33), (1100.0, 27, 36),
            (1133.0, 27, 37), (1152.0, 27, 40), (1162.0, 28, 40), (1181.0, 28, 43), (1230.0, 28, 45),
            (1268.0, 28, 48), (1288.0, 30, 48), (1330.0, 30, 51), (1344.0, 32, 51), (1373.0, 34, 51),
            (1399.0, 36, 51), (1421.0, 37, 51), (1450.0, 37, 52), (1509.0, 37, 55), (1536.0, 38, 55),
            (1571.0, 38, 57), (1608.0, 41, 57), (1618.0, 41, 59), (1710.0, 41, 61), (1734.0, 43, 61),
            (1759.0, 43, 64), (1791.0, 43, 66), (1811.0, 45, 66), (1825.0, 45, 69), (1843.0, 45, 71),
            (1893.0, 47, 71), (1924.0, 47, 73), (1955.0, 47, 76), (1981.0, 47, 79), (1991.0, 49, 79),
            (2031.0, 52, 79), (2049.0, 52, 81), (2080.0, 52, 84), (2106.0, 54, 84), (2125.0, 56, 84),
            (2135.0, 57, 84), (2241.0, 60, 84), (2323.0, 60, 86), (2336.0, 62, 86), (2356.0, 62, 88),
            (2412.0, 64, 88), (2437.0, 64, 90), (2485.0, 66, 90), (2527.0, 67, 90), (2544.0, 67, 92),
            (2600.0, 70, 92), (2625.0, 70, 94), (2632.0, 70, 96), (2663.0, 70, 98), (2688.0, 73, 98),
            (2707.0, 73, 100), (2742.0, 73, 102), (2776.0, 73, 103), (2791.0, 75, 103), (2810.0, 75, 105),
            (2819.0, 77, 105), (2844.0, 79, 105),
        ]
        runs = detect_runs(events, min_delta=8, halftime=1440.0)
        self.assertEqual(
            [
                (run['side'], run['home_pts'], run['away_pts'], run['start'], run['end'])
                for run in runs
            ],
            [
                ('away', 3, 22, 55.0, 462.0),
                ('away', 3, 18, 1100.0, 1330.0),
                ('away', 4, 18, 1759.0, 1981.0),
                ('home', 8, 0, 2106.0, 2241.0),
                ('away', 3, 11, 2625.0, 2776.0),
            ],
        )

    def test_run_does_not_swallow_pre_run_opponent_basket(self):
        # PLG 072b26d3 2Q pattern: Home scores 31->33 at 992s, then Away scores 14-0 (36->50)
        events = [
            (962.0, 31, 36, 2),
            (992.0, 33, 36, 2),
            (1007.0, 33, 39, 2),
            (1050.0, 33, 42, 2),
            (1110.0, 33, 45, 2),
            (1180.0, 33, 48, 2),
            (1251.0, 33, 50, 2),
        ]
        runs = detect_runs(events, min_delta=8, halftime=1440.0)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]['side'], 'away')
        self.assertEqual((runs[0]['away_pts'], runs[0]['home_pts']), (14, 0))
        self.assertEqual(runs[0]['delta'], 14)
        self.assertEqual((runs[0]['start'], runs[0]['end']), (1007.0, 1251.0))

    def test_run_prefers_10_0_over_12_2_on_equal_net(self):
        events = [
            (0.0, 0, 0),
            (10.0, 2, 0),
            (20.0, 2, 2),
            (30.0, 5, 2),
            (40.0, 8, 2),
            (50.0, 12, 2),
        ]
        runs = detect_runs(events, min_delta=8)
        self.assertEqual(len(runs), 1)
        self.assertEqual((runs[0]['home_pts'], runs[0]['away_pts']), (10, 0))
        self.assertEqual((runs[0]['start'], runs[0]['end']), (30.0, 50.0))

    def test_earlier_peak_baseline_does_not_mask_later_valid_baseline(self):
        # Baseline i=0 peaks at j=1 (10-0, delta=10). After opp +2, i=0 at j=3 is 10-2 (delta=8 < 10),
        # while i=2 at j=3 is 8-0 (delta=8) with first_peak=3; both share no events and both stay valid.
        events = [
            (0.0, 0, 0),
            (10.0, 10, 0),
            (20.0, 10, 2),
            (30.0, 18, 2),
        ]
        runs = detect_runs(events, min_delta=8)
        self.assertEqual(len(runs), 1)
        self.assertEqual((runs[0]['home_pts'], runs[0]['away_pts']), (18, 2))

        # Construct case where i=0 peaks earlier (delta=10 at t=10), opp scores +2, then Home scores +8 at t=30
        # AFTER a >120s gap from t=10? No, with opp +3 at t=20 and Home +8 at t=30:
        # i=0 peaks at t=30 (18-3, delta=15). Instead make i=0 peak at t=10 (10-0), opp +3 at t=20,
        # Home +2 at t=30 (12-3, delta=9 < 10 -> i=0 first_peak=10), then Home +6 at t=40 (18-3)...
        # Specifically: i=0: (0,0)->(10,10,0) [delta=10]->(20,10,3)->(30,18,3) [delta=15].
        # Better: (0,0)->(10,10,0)->(20,10,3)->(30,12,3)->(40,12,5) [opp_tot=5>4 stops i=0]
        # While from i=2 (10,3)->(30,12,3)->... Or score drop case:
        events_mask = [
            (0.0, 0, 0),
            (10.0, 9, 0),
            (20.0, 9, 2),
            (30.0, 11, 2),   # i=0: 11-2=9 (tied peak at 10); i=2: 2-0
            (40.0, 11, 5),   # opp streak=3 from i=2 (total opp=3)
            (50.0, 19, 5),   # i=0 fails opp_tot=5>4; i=4: 8-0 peaks at 50!
        ]
        runs_mask = detect_runs(events_mask, min_delta=8)
        self.assertEqual(
            [(r['home_pts'], r['away_pts'], r['start'], r['end']) for r in runs_mask],
            [(9, 0, 10.0, 10.0), (8, 0, 50.0, 50.0)],
        )

    def test_run_guards_negative_opp_points_from_score_deduction(self):
        events = [
            (0.0, 0, 5),
            (10.0, 8, 4),  # video-review deduction on away (-1)
        ]
        self.assertEqual(detect_runs(events, min_delta=8), [])

    def test_2q_buzzer_run_and_opening_3q_run_respect_period_halves(self):
        events = [
            (0.0, 0, 0, 1),
            (1380.0, 0, 0, 2),
            (1400.0, 3, 0, 2),
            (1420.0, 6, 0, 2),
            (1440.0, 9, 0, 2),   # 2Q 00:00 buzzer-beater stays in 1H
            (1455.0, 9, 3, 3),   # Opening 3Q 9-0 run by Away
            (1480.0, 9, 6, 3),
            (1510.0, 9, 9, 3),
        ]
        runs = detect_runs(events, min_delta=8, halftime=1440.0)
        self.assertEqual(
            [(r['side'], r['home_pts'], r['away_pts'], r['start'], r['end']) for r in runs],
            [
                ('home', 9, 0, 1400.0, 1440.0),
                ('away', 0, 9, 1455.0, 1510.0),
            ],
        )

    def test_transient_scoreboard_spikes_are_suppressed_while_permanent_edits_stay(self):
        home, away = 'home-id', 'away-id'
        lineup = {home: ['p1'], away: ['p2']}
        df = _pbp([
            {'periodId': 1, 'clock': 'PT10M00S', 'eventType': 'period', 'subType': 'start',
             'entityId': home, 'personId': None, 'scores': json.dumps({home: 0, away: 0}), **lineup},
            {'periodId': 1, 'clock': 'PT09M00S', 'eventType': '2pt', 'success': 1,
             'entityId': home, 'personId': 'p1', 'scores': json.dumps({home: 20, away: 10}), **lineup},
            # Transient jumpBall spike 20 -> 50 -> 20
            {'periodId': 1, 'clock': 'PT08M30S', 'eventType': 'jumpBall', 'subType': 'won',
             'entityId': home, 'personId': 'p1', 'scores': json.dumps({home: 50, away: 10}), **lineup},
            {'periodId': 1, 'clock': 'PT08M20S', 'eventType': 'rebound', 'subType': 'defensive',
             'entityId': away, 'personId': 'p2', 'scores': json.dumps({home: 20, away: 10}), **lineup},
            # Transient plateau videoReview spike 10 -> 13 -> 13 -> 10 on away
            {'periodId': 1, 'clock': 'PT07M30S', 'eventType': 'videoReview', 'subType': None,
             'entityId': away, 'personId': None, 'scores': json.dumps({home: 20, away: 13}), **lineup},
            {'periodId': 1, 'clock': 'PT07M20S', 'eventType': 'substitution', 'subType': 'in',
             'entityId': away, 'personId': 'p2', 'scores': json.dumps({home: 20, away: 13}), **lineup},
            {'periodId': 1, 'clock': 'PT07M10S', 'eventType': 'rebound', 'subType': 'defensive',
             'entityId': home, 'personId': 'p1', 'scores': json.dumps({home: 20, away: 10}), **lineup},
            # Spike immediately before made 2pt (20 -> 50 -> 22)
            {'periodId': 1, 'clock': 'PT06M30S', 'eventType': 'main', 'subType': None,
             'entityId': home, 'personId': None, 'scores': json.dumps({home: 50, away: 10}), **lineup},
            {'periodId': 1, 'clock': 'PT06M00S', 'eventType': '2pt', 'success': 1,
             'entityId': home, 'personId': 'p1', 'scores': json.dumps({home: 22, away: 10}), **lineup},
            # Permanent videoReview downgrade 22 -> 21 followed by made 2pt -> 23
            {'periodId': 1, 'clock': 'PT05M00S', 'eventType': 'videoReview', 'subType': None,
             'entityId': home, 'personId': None, 'scores': json.dumps({home: 21, away: 10}), **lineup},
            {'periodId': 1, 'clock': 'PT04M00S', 'eventType': '2pt', 'success': 1,
             'entityId': home, 'personId': 'p1', 'scores': json.dumps({home: 23, away: 10}), **lineup},
        ])
        with self.assertLogs('synergy.data', level='INFO') as data_logs, \
             self.assertLogs('synergy.unexpected', level='WARNING') as unexpected_logs:
            payload = build_rotation_payload(
                df,
                starter_dict={home: ['p1'], away: ['p2']},
                id_table={home: 'Home', away: 'Away', 'p1': 'A', 'p2': 'B'},
                home_team_id=home,
                away_team_id=away,
            )
        scores = [(p['home_score'], p['away_score']) for p in payload['margin']]
        self.assertNotIn((50, 10), scores)
        self.assertNotIn((20, 13), scores)
        self.assertIn((21, 10), scores)
        self.assertIn((23, 10), scores)
        self.assertEqual(len(data_logs.output), 3)
        self.assertEqual(len(unexpected_logs.output), 1)
        self.assertIn('home=22->21', unexpected_logs.output[0])


    def test_figure_autosizes_without_fixed_width(self):
        fig = build_rotation_figure(self._payload())
        self.assertTrue(fig.layout.autosize)
        self.assertNotEqual(fig.layout.width, 1220)
        self.assertTrue(fig.layout.width in (None, 0) or fig.layout.width is False)
        self.assertIs(fig.layout.dragmode, False)
        self.assertEqual(fig.layout.uirevision, 'full')
        for name in (
            'xaxis', 'xaxis2', 'xaxis3',
            'yaxis', 'yaxis2', 'yaxis3', 'yaxis4', 'yaxis5', 'yaxis6',
        ):
            self.assertIs(fig.layout[name].fixedrange, True)
        self.assertIsNone(fig.layout.xaxis.minallowed)
        self.assertIsNone(fig.layout.xaxis.maxallowed)

    def test_report_rotation_figure_has_no_playhead(self):
        fig = report_rotation_figure(self._payload())
        bar_y = [trace.y[0] for trace in fig.data if trace.type == 'bar']
        self.assertFalse(any(str(label).startswith('● ') for label in bar_y))
        vlines = [
            shape for shape in (fig.layout.shapes or [])
            if abs(float(getattr(shape, 'x0', -1)) - float(getattr(shape, 'x1', -2))) < 1e-6
        ]
        playhead_lines = [
            shape for shape in vlines
            if shape.line.color == '#0077b6' or shape.line.width == 2
        ]
        self.assertEqual(playhead_lines, [])
        opacities = [
            trace.marker.opacity for trace in fig.data
            if trace.type == 'bar' and getattr(trace, 'marker', None)
        ]
        self.assertTrue(opacities)
        self.assertTrue(all(opacity == 1.0 for opacity in opacities))
        self.assertEqual(fig.layout.font.size, 12)
        self.assertEqual(fig.layout.yaxis2.tickfont.size, 10)
        run = next(ann for ann in fig.layout.annotations if ann.text == '<b>10-2</b>')
        self.assertEqual(run.font.size, 11)
        self.assertEqual(run.font.color, '#0077b6')
        for name in ('Home', 'Away'):
            title = next(ann for ann in fig.layout.annotations if ann.text == name)
            self.assertEqual(title.font.size, 14)
            self.assertEqual(title.font.color, '#1e293b')

    def test_report_rotation_right_margin_matches_name_lane(self):
        report = report_rotation_figure(self._payload())
        tab = build_rotation_figure(self._payload())
        self.assertEqual(report.layout.margin.l, 112)
        self.assertEqual(report.layout.margin.r, 112)
        self.assertEqual(report.layout.margin.t, 40)
        self.assertEqual(report.layout.margin.b, 48)
        self.assertEqual(list(report.layout.xaxis.range), [0, 120])
        self.assertEqual(tab.layout.margin.l, 112)
        self.assertEqual(tab.layout.margin.r, 112)

    def test_row_labels_repeat_on_the_right(self):
        fig = build_rotation_figure(self._payload(), playhead=30)
        report = report_rotation_figure(self._payload())

        def categories(axis):
            return list(axis.categoryarray or [])

        def numbers(axis):
            return [str(item) for item in (axis.ticktext or [])]

        self.assertEqual(fig.layout.yaxis4.side, 'right')
        self.assertEqual(fig.layout.yaxis4.overlaying, 'y')
        self.assertEqual(categories(fig.layout.yaxis4), ['3+ STOPS', '  B'])
        self.assertEqual(fig.layout.yaxis6.side, 'right')
        self.assertEqual(fig.layout.yaxis6.overlaying, 'y3')
        self.assertEqual(categories(fig.layout.yaxis6), ['● A', '3+ STOPS'])
        self.assertEqual(numbers(fig.layout.yaxis5), numbers(fig.layout.yaxis2))
        self.assertEqual(fig.layout.yaxis5.side, 'right')
        self.assertEqual(fig.layout.yaxis5.overlaying, 'y2')
        self.assertTrue(any(getattr(trace, 'yaxis', None) == 'y5' for trace in fig.data))
        self.assertTrue(any(getattr(trace, 'yaxis', None) == 'y5' for trace in report.data))
        self.assertEqual(categories(report.layout.yaxis4), ['3+ STOPS', 'B'])
        self.assertEqual(categories(report.layout.yaxis6), ['A', '3+ STOPS'])
        self.assertFalse(any('●' in label for label in categories(report.layout.yaxis4)))
        self.assertEqual(numbers(report.layout.yaxis5), numbers(report.layout.yaxis2))
        self.assertEqual(report.layout.yaxis2.tickfont.size, 10)
        self.assertEqual(report.layout.yaxis5.tickfont.size, 10)
        self.assertEqual(fig.layout.yaxis5.tickfont.size, 10)

    def test_playhead_dims_bench_and_marks_on_court(self):
        payload = self._payload()
        fig = build_rotation_figure(payload, playhead=30.0)
        shapes = list(fig.layout.shapes or [])
        self.assertTrue(any(
            abs(getattr(shape, 'x0', -1) - 30.0) < 1e-6
            and abs(getattr(shape, 'x1', -1) - 30.0) < 1e-6
            for shape in shapes
        ))
        bar_y = [trace.y[0] for trace in fig.data if trace.type == 'bar']
        self.assertTrue(any(str(label).startswith('● ') for label in bar_y))

    def test_hides_dnp_rows_unless_requested(self):
        payload = self._payload()
        payload['teams'][0]['players'].append({
            'label': '#2 Sit',
            'dnp': True,
            'stints': [],
        })
        hidden = build_rotation_figure(payload, show_dnp=False)
        shown = build_rotation_figure(payload, show_dnp=True)
        def labels(fig):
            found = []
            for trace in fig.data:
                if getattr(trace, 'y', None):
                    found.extend(str(item) for item in trace.y)
            return found

        self.assertFalse(any('Sit' in label for label in labels(hidden)))
        self.assertTrue(any('Sit' in label for label in labels(shown)))

    def test_x_range_is_always_the_full_game(self):
        fig = build_rotation_figure(self._payload())
        report = report_rotation_figure(self._payload())
        for figure in (fig, report):
            self.assertIs(figure.layout.dragmode, False)
            for name in ('xaxis', 'xaxis2', 'xaxis3'):
                axis = figure.layout[name]
                self.assertEqual(list(axis.range), [0, 120])
                self.assertIs(axis.fixedrange, True)

    def test_game_end_line_matches_quarter_dividers(self):
        payload = self._payload()
        payload['periods'] = [
            {'id': 1, 'label': '1Q', 'seconds': 120, 'start': 0.0, 'end': 120.0},
            {'id': 2, 'label': '2Q', 'seconds': 120, 'start': 120.0, 'end': 240.0},
        ]
        fig = build_rotation_figure(payload)
        report = report_rotation_figure(payload)

        def marks(figure):
            found = []
            for shape in figure.layout.shapes or []:
                x0 = float(getattr(shape, 'x0', -1))
                x1 = float(getattr(shape, 'x1', -2))
                if abs(x0 - x1) >= 1e-6:
                    continue
                found.append((
                    round(x0, 3),
                    shape.line.color,
                    shape.line.width,
                ))
            return found

        def at(figure, x):
            return [
                (color, width)
                for xpos, color, width in marks(figure)
                if xpos == x
            ]

        for figure in (fig, report):
            quarter = at(figure, 120.0)
            end = at(figure, 240.0)
            self.assertTrue(quarter)
            self.assertEqual(end, quarter)
            self.assertEqual(list(figure.layout.xaxis.range), [0, 240])


class KillFigureTests(unittest.TestCase):
    def _payload(self):
        return {
            'periods': [{'id': 1, 'label': '1Q', 'seconds': 120, 'start': 0.0, 'end': 120.0}],
            'teams': [
                {
                    'team_id': 'h',
                    'team_name': 'Home',
                    'side': 'home',
                    'players': [
                        {'label': 'A', 'stints': [{'start': 0.0, 'end': 40.0, 'pm': 2}]},
                        {'label': '#2 Sit', 'dnp': True, 'stints': []},
                    ],
                },
                {
                    'team_id': 'a',
                    'team_name': 'Away',
                    'side': 'away',
                    'players': [
                        {'label': 'B', 'stints': [{'start': 40.0, 'end': 120.0, 'pm': -2}]},
                        {'label': '#3 Sit', 'dnp': True, 'stints': []},
                    ],
                },
            ],
            'margin': [{'t': 0.0, 'margin': 0}, {'t': 120.0, 'margin': 4}],
            'runs': [{'side': 'home', 'home_pts': 10, 'away_pts': 0, 'start': 10.0, 'end': 100.0, 'delta': 10}],
            'kills': [
                {'side': 'home', 'stops': 3, 'start': 10.0, 'end': 50.0},
                {'side': 'home', 'stops': 4, 'start': 60.0, 'end': 80.0},
                {'side': 'away', 'stops': 3, 'start': 20.0, 'end': 70.0},
            ],
        }

    def _categories(self, fig, axis):
        return list(getattr(fig.layout[axis], 'categoryarray', None) or [])

    def _kill_bars(self, fig):
        return [
            trace for trace in fig.data
            if trace.type == 'bar' and trace.marker.color == KILL_COLOR
        ]

    def test_kill_rows_face_the_margin_and_keep_dnp_on_the_player_side(self):
        fig = build_rotation_figure(self._payload(), show_dnp=True, playhead=100.0)
        away = self._categories(fig, 'yaxis')
        home = self._categories(fig, 'yaxis3')
        self.assertEqual(away[0], KILL_ROW)
        self.assertIn('Sit', away[1])
        self.assertNotIn('●', away[0])
        self.assertEqual(home[-1], KILL_ROW)
        self.assertIn('Sit', home[0])
        self.assertEqual(self._categories(fig, 'yaxis4')[0], KILL_ROW)
        self.assertEqual(self._categories(fig, 'yaxis6')[-1], KILL_ROW)

    def test_kill_bars_are_red_above_the_run_and_do_not_dim(self):
        payload = self._payload()
        fig = build_rotation_figure(payload, playhead=100.0)
        bars = self._kill_bars(fig)
        self.assertEqual(len(bars), 3)
        for bar in bars:
            self.assertEqual(bar.marker.opacity, 1.0)
            self.assertEqual(bar.marker.line.width, 1)
            self.assertEqual(bar.marker.line.color, 'rgba(255, 255, 255, 0.8)')
        for bar in bars:
            self.assertFalse(bar.text)
        away_bar = next(bar for bar in bars if bar.yaxis == 'y')
        self.assertIn('3 STOPS', away_bar.hovertext)
        counts = {
            round(float(ann.x), 5): ann
            for ann in fig.layout.annotations or []
            if ann.yref == 'paper' and str(ann.text or '').isdigit()
        }
        self.assertEqual(counts[30.0].text, '3')
        self.assertEqual(counts[70.0].text, '4')
        self.assertEqual(counts[45.0].text, '3')
        self.assertEqual(counts[30.0].font.color, KILL_COLOR)
        self.assertEqual(counts[30.0].font.size, 11)
        self.assertEqual(counts[45.0].yanchor, 'top')
        self.assertAlmostEqual(float(counts[45.0].y), fig.layout.yaxis.domain[0])
        self.assertEqual(counts[30.0].yanchor, 'bottom')
        self.assertAlmostEqual(float(counts[30.0].y), fig.layout.yaxis3.domain[1])
        run_labels = [
            ann for ann in fig.layout.annotations or []
            if ann.yref == 'y2' and ann.text and '10' in str(ann.text)
        ]
        self.assertEqual(run_labels[0].yanchor, 'top')
        self.assertEqual(run_labels[0].yshift, -2)
        washes = [
            shape for shape in fig.layout.shapes or []
            if getattr(shape, 'fillcolor', None) and shape.fillcolor.startswith('rgba(0, 119, 182')
        ]
        self.assertTrue(washes)
        player_bars = [
            trace for trace in fig.data
            if trace.type == 'bar' and trace.marker.color != KILL_COLOR and trace.y and 'A' in str(trace.y[0])
        ]
        self.assertTrue(player_bars)
        self.assertEqual(player_bars[0].marker.opacity, 0.32)

    def test_report_keeps_red_kill_labels_on_both_sides(self):
        fig = report_rotation_figure(self._payload())
        labels = [ann for ann in fig.layout.annotations or [] if ann.text == KILL_ROW]
        self.assertEqual(len(labels), 4)
        for ann in labels:
            self.assertEqual(ann.font.color, KILL_COLOR)
        self.assertEqual(list(fig.layout.yaxis.ticktext)[0], '')
        self.assertEqual(list(fig.layout.yaxis3.ticktext)[-1], '')
        counts = [
            ann for ann in fig.layout.annotations or []
            if ann.yref == 'paper' and str(ann.text or '').isdigit()
        ]
        self.assertEqual(len(counts), 3)
        for ann in counts:
            self.assertEqual(ann.font.color, KILL_COLOR)
            self.assertEqual(ann.font.size, 11)

    def test_a_team_with_no_kill_still_has_the_stops_row(self):
        payload = self._payload()
        payload['kills'] = []
        fig = build_rotation_figure(payload, show_dnp=True)
        self.assertEqual(self._categories(fig, 'yaxis')[0], KILL_ROW)
        self.assertEqual(self._categories(fig, 'yaxis3')[-1], KILL_ROW)
        self.assertEqual(KILL_ROW, '3+ STOPS')
        self.assertFalse(self._kill_bars(fig))
        labels = [ann for ann in fig.layout.annotations or [] if ann.text == KILL_ROW]
        self.assertEqual(len(labels), 4)

    def test_short_seam_grows_by_one_count_line(self):
        self.assertAlmostEqual(stop_seam_spacing(520), 0.06)
        plot_h = 400 - 40 - 48
        self.assertAlmostEqual(stop_seam_spacing(400) * plot_h, 0.06 * plot_h + 11)

    def _seam_px(self, fig, top_domain, bottom_domain):
        plot_h = float(fig.layout.height) - 40 - 48
        return (float(top_domain[0]) - float(bottom_domain[1])) * plot_h

    def test_away_title_sits_above_the_stop_count(self):
        fig = build_rotation_figure(self._payload(), playhead=100.0)
        base_plot = 520 - 40 - 48
        upper = self._seam_px(fig, fig.layout.yaxis.domain, fig.layout.yaxis2.domain)
        lower = self._seam_px(fig, fig.layout.yaxis2.domain, fig.layout.yaxis3.domain)
        self.assertAlmostEqual(upper, 0.06 * base_plot)
        self.assertAlmostEqual(lower, LOWER_SEAM_INK)
        self.assertAlmostEqual(fig.layout.height, away_lane_height(520))
        self.assertGreater(fig.layout.height, 520)
        away_title = next(ann for ann in fig.layout.annotations if ann.text == 'Away')
        home_title = next(ann for ann in fig.layout.annotations if ann.text == 'Home')
        self.assertFalse(away_title.yshift)
        self.assertEqual(home_title.yshift, 11)
        self.assertAlmostEqual(float(home_title.y), float(fig.layout.yaxis3.domain[1]))
        home_count = next(
            ann for ann in fig.layout.annotations
            if ann.text == '3' and ann.yanchor == 'bottom'
        )
        self.assertFalse(home_count.yshift)
        self.assertAlmostEqual(float(home_count.y), float(fig.layout.yaxis3.domain[1]))
        self.assertEqual(
            [round(float(value), 6) for value in fig.layout.yaxis6.domain],
            [round(float(value), 6) for value in fig.layout.yaxis3.domain],
        )

        bare_payload = self._payload()
        bare_payload['kills'] = []
        bare = build_rotation_figure(bare_payload)
        bare_title = next(ann for ann in bare.layout.annotations if ann.text == 'Home')
        self.assertEqual(bare_title.yshift, 11)
        self.assertAlmostEqual(bare.layout.height, fig.layout.height)

        report = report_rotation_figure(self._payload())
        report_title = next(ann for ann in report.layout.annotations if ann.text == 'Home')
        self.assertEqual(report_title.yshift, 11)
        self.assertEqual(report_title.font.size, 14)
        self.assertEqual(report_title.font.color, '#1e293b')
        self.assertAlmostEqual(report.layout.height, fig.layout.height)

    def test_tall_figure_keeps_its_height_and_still_raises_the_bottom_title(self):
        payload = self._payload()
        players = [
            {'label': f'P{index}', 'stints': [{'start': 0.0, 'end': 60.0, 'pm': 0}]}
            for index in range(18)
        ]
        payload['teams'][0]['players'] = players
        payload['teams'][1]['players'] = list(players)
        fig = build_rotation_figure(payload)
        base = 19 * 22 + 19 * 22 + 200
        self.assertAlmostEqual(fig.layout.height, base)
        self.assertAlmostEqual(away_lane_height(base), base)
        home_title = next(ann for ann in fig.layout.annotations if ann.text == 'Home')
        self.assertEqual(home_title.yshift, 11)
        upper = self._seam_px(fig, fig.layout.yaxis.domain, fig.layout.yaxis2.domain)
        lower = self._seam_px(fig, fig.layout.yaxis2.domain, fig.layout.yaxis3.domain)
        self.assertAlmostEqual(lower, upper)
        self.assertGreaterEqual(lower, LOWER_SEAM_INK)


class RunLabelTests(unittest.TestCase):
    def test_same_period_omits_repeated_quarter(self):
        periods = [{'id': 1, 'label': '1Q', 'seconds': 720, 'start': 0.0, 'end': 720.0}]
        label = format_run_label(
            {'side': 'home', 'home_pts': 10, 'away_pts': 2, 'start': 96.0, 'end': 216.0},
            periods,
        )
        self.assertEqual(label, '1Q 10:24–08:24  10–2')

    def test_cross_period_keeps_both_quarter_labels(self):
        periods = [
            {'id': 1, 'label': '1Q', 'seconds': 120, 'start': 0.0, 'end': 120.0},
            {'id': 2, 'label': '2Q', 'seconds': 120, 'start': 120.0, 'end': 240.0},
        ]
        label = format_run_label(
            {'side': 'away', 'home_pts': 0, 'away_pts': 8, 'start': 90.0, 'end': 150.0},
            periods,
        )
        self.assertEqual(label, '1Q 00:30–2Q 01:30  8–0')

    def test_kill_label_counts_stops(self):
        periods = [{'id': 1, 'label': '1Q', 'seconds': 600, 'start': 0.0, 'end': 600.0}]
        label = format_kill_label(
            {'side': 'home', 'stops': 4, 'start': 96.0, 'end': 216.0},
            periods,
        )
        self.assertEqual(label, '1Q 08:24–06:24  4 STOPS')

    def test_boundary_clock_formatting_at_quarter_seams(self):
        periods = [
            {'id': 1, 'label': '1Q', 'seconds': 720, 'start': 0.0, 'end': 720.0},
            {'id': 2, 'label': '2Q', 'seconds': 720, 'start': 720.0, 'end': 1440.0},
            {'id': 3, 'label': '3Q', 'seconds': 720, 'start': 1440.0, 'end': 2160.0},
        ]
        self.assertEqual(period_clock_label(720.0, periods, boundary='start'), '2Q 12:00')
        self.assertEqual(period_clock_label(720.0, periods, boundary='end'), '1Q 00:00')
        self.assertEqual(period_clock_label(1440.0, periods, boundary='start'), '3Q 12:00')
        self.assertEqual(period_clock_label(1440.0, periods, boundary='end'), '2Q 00:00')
        self.assertEqual(
            format_kill_label({'side': 'home', 'stops': 3, 'start': 720.0, 'end': 800.0}, periods),
            '2Q 12:00–10:40  3 STOPS',
        )
        self.assertEqual(
            format_run_label(
                {'side': 'home', 'home_pts': 8, 'away_pts': 0, 'start': 1440.0, 'end': 1440.0},
                periods,
            ),
            '2Q 00:00–00:00  8–0',
        )

    def test_player_on_court_half_open_and_terminal_fallback(self):
        p_out = {'label': 'Out', 'stints': [{'start': 0.0, 'end': 60.0}]}
        p_in = {'label': 'In', 'stints': [{'start': 60.0, 'end': 120.0}]}
        p_zero = {'label': 'Zero', 'stints': [{'start': 60.0, 'end': 60.0}]}
        self.assertTrue(player_on_court(p_out, 0.0, terminal_t=120.0))
        self.assertFalse(player_on_court(p_out, 60.0, terminal_t=120.0))
        self.assertTrue(player_on_court(p_in, 60.0, terminal_t=120.0))
        self.assertFalse(player_on_court(p_zero, 60.0, terminal_t=120.0))
        self.assertTrue(player_on_court(p_in, 120.0, terminal_t=120.0))
        self.assertFalse(player_on_court(p_out, 120.0, terminal_t=120.0))

        payload = {
            'periods': [
                {'id': 1, 'label': '1Q', 'seconds': 60, 'start': 0.0, 'end': 60.0},
                {'id': 2, 'label': '2Q', 'seconds': 60, 'start': 60.0, 'end': 120.0},
            ],
            'teams': [
                {'team_id': 'h', 'team_name': 'Home', 'side': 'home', 'players': [p_out, p_in]},
                {'team_id': 'a', 'team_name': 'Away', 'side': 'away', 'players': [{'label': 'Opp', 'stints': [{'start': 0.0, 'end': 120.0}]}]},
            ],
            'margin': [{'t': 0.0, 'margin': 0}, {'t': 120.0, 'margin': 0}],
            'runs': [],
            'kills': [],
        }
        mid = build_rotation_figure(payload, playhead=60.0)
        home_cats = list(mid.layout.yaxis3.categoryarray)
        self.assertIn('● In', home_cats)
        self.assertIn('  Out', home_cats)
        # Stint starting at 2Q 01:00 (t=60.0) formats as 2Q 01:00, not 1Q 00:00
        in_bar = next(t for t in mid.data if t.type == 'bar' and t.y and 'In' in str(t.y[0]))
        self.assertIn('2Q 01:00 – 2Q 00:00', in_bar.hovertext)

        end_fig = build_rotation_figure(payload, playhead=120.0)
        end_cats = list(end_fig.layout.yaxis3.categoryarray)
        self.assertIn('● In', end_cats)
        self.assertIn('  Out', end_cats)

        # Custom 2-arg player_on_court_fn remains backward-compatible
        from ui.charts.rotation_fig import build_rotation_figure as build_fig_raw
        custom = build_fig_raw(payload, playhead=60.0, player_on_court_fn=lambda p, t: p['label'] == 'Out')
        self.assertIn('● Out', list(custom.layout.yaxis3.categoryarray))


def _clock_row(period, clock, home, away, scores=None):
    return {
        'periodId': period,
        'clock': clock,
        'eventType': '2pt' if scores else 'clock',
        'subType': None,
        'entityId': home,
        'personId': 'p1',
        'scores': None if scores is None else json.dumps(scores),
        home: ['p1'],
        away: ['p2'],
    }


def _scale_payload(rows, live=False, quarter_seconds=720):
    home, away = 'home-id', 'away-id'
    kwargs = {
        'starter_dict': {home: ['p1'], away: ['p2']},
        'id_table': {home: 'Home', away: 'Away', 'p1': 'A', 'p2': 'B'},
        'home_team_id': home,
        'away_team_id': away,
        'live': live,
    }
    if quarter_seconds is not None:
        kwargs['quarter_seconds'] = quarter_seconds
    return build_rotation_payload(_pbp(rows), **kwargs)


def _stint_ends(payload):
    ends = []
    for team in payload['teams']:
        for player in team['players']:
            for stint in player.get('stints') or []:
                ends.append(float(stint['end']))
    return ends


class LivePeriodScaleTests(unittest.TestCase):
    def test_finished_game_still_pads_the_open_looking_quarter(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(1, 'PT12M00S', home, away),
            _clock_row(1, 'PT00M00S', home, away),
            _clock_row(2, 'PT12M00S', home, away),
            _clock_row(2, 'PT06M00S', home, away),
        ]
        payload = _scale_payload(rows, live=False, quarter_seconds=720)
        self.assertEqual([period['seconds'] for period in payload['periods']], [720, 720])
        self.assertEqual(payload['periods'][1]['end'], 1440)
        self.assertEqual(payload['periods'][1]['drawn_end'], 1440)
        self.assertEqual(payload['margin'][0]['clock_label'], '1Q 12:00')
        self.assertEqual(payload['margin'][-1]['desc'], GAME_END_DESC)
        self.assertEqual(payload['margin'][-1]['clock_label'], '2Q 00:00')
        self.assertEqual(payload['margin'][-1]['t'], 1440)
        self.assertIn(1440.0, _stint_ends(payload))

    def test_live_q2_keeps_the_quarter_and_stops_at_six_minutes(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(1, 'PT12M00S', home, away),
            _clock_row(1, 'PT00M00S', home, away),
            _clock_row(2, 'PT12M00S', home, away),
            _clock_row(2, 'PT06M00S', home, away),
        ]
        payload = _scale_payload(rows, live=True, quarter_seconds=720)
        q2 = payload['periods'][1]
        self.assertEqual(q2['seconds'], 720)
        self.assertEqual(q2['end'], 1440)
        self.assertEqual(q2['drawn_end'], 1080)
        self.assertEqual(payload['margin'][-1]['t'], 1080)
        self.assertEqual(payload['margin'][-1]['desc'], NOW_DESC)
        self.assertEqual(payload['margin'][-1]['clock_label'], '2Q 06:00')
        self.assertNotIn(GAME_END_DESC, {point['desc'] for point in payload['margin']})
        self.assertEqual(live_playhead_t(payload), 1080)
        self.assertNotIn(1440.0, _stint_ends(payload))
        self.assertIn(1080.0, _stint_ends(payload))
        for figure in (build_rotation_figure(payload), report_rotation_figure(payload)):
            self.assertEqual(list(figure.layout.xaxis.range), [0, 1440])

    def test_live_q2_lone_six_minute_clock_uses_q1(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(1, 'PT12M00S', home, away),
            _clock_row(1, 'PT00M00S', home, away),
            _clock_row(2, 'PT06M00S', home, away),
        ]
        q2 = _scale_payload(rows, live=True, quarter_seconds=720)['periods'][1]
        self.assertEqual(q2['seconds'], 720)
        self.assertEqual(q2['drawn_end'], 1080)
        self.assertEqual(q2['end'], 1440)

    def test_live_q2_mid_clock_does_not_shrink_the_ruler(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(1, 'PT12M00S', home, away),
            _clock_row(1, 'PT00M00S', home, away),
            _clock_row(2, 'PT09M30S', home, away),
            _clock_row(2, 'PT06M00S', home, away),
        ]
        q2 = _scale_payload(rows, live=True, quarter_seconds=720)['periods'][1]
        self.assertEqual(q2['seconds'], 720)
        self.assertEqual(q2['drawn_end'], 1080)

    def test_live_q2_tip_reserves_the_quarter_without_a_stint(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(1, 'PT12M00S', home, away),
            _clock_row(1, 'PT00M00S', home, away),
            _clock_row(2, 'PT12M00S', home, away),
        ]
        payload = _scale_payload(rows, live=True, quarter_seconds=720)
        q2 = payload['periods'][1]
        self.assertEqual(q2['drawn_end'], 720)
        self.assertEqual(q2['end'], 1440)
        self.assertTrue(all(end <= 720 for end in _stint_ends(payload)))
        self.assertEqual(payload['margin'][-1]['desc'], NOW_DESC)
        self.assertEqual(payload['margin'][-1]['clock_label'], '2Q 12:00')

    def test_live_q1_uses_the_nominal_quarter(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(1, 'PT12M00S', home, away),
            _clock_row(1, 'PT06M00S', home, away),
        ]
        payload = _scale_payload(rows, live=True, quarter_seconds=720)
        q1 = payload['periods'][0]
        self.assertEqual(q1['seconds'], 720)
        self.assertEqual(q1['drawn_end'], 360)
        self.assertEqual(q1['end'], 720)
        self.assertEqual(payload['margin'][0]['clock_label'], '1Q 12:00')
        self.assertEqual(payload['margin'][-1]['desc'], NOW_DESC)
        self.assertEqual(payload['margin'][-1]['clock_label'], '1Q 06:00')

    def test_ten_minute_quarter_scales_the_open_period(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(1, 'PT10M00S', home, away),
            _clock_row(1, 'PT00M00S', home, away),
            _clock_row(2, 'PT10M00S', home, away),
            _clock_row(2, 'PT05M00S', home, away),
        ]
        q2 = _scale_payload(rows, live=True, quarter_seconds=600)['periods'][1]
        self.assertEqual(q2['seconds'], 600)
        self.assertEqual(q2['drawn_end'], 900)
        self.assertEqual(q2['end'], 1200)

    def test_first_overtime_is_five_minutes(self):
        home, away = 'home-id', 'away-id'
        rows = []
        for period in (1, 2, 3, 4):
            rows.append(_clock_row(period, 'PT12M00S', home, away))
            rows.append(_clock_row(period, 'PT00M00S', home, away))
        rows.append(_clock_row(11, 'PT02M30S', home, away))
        ot = _scale_payload(rows, live=True, quarter_seconds=720)['periods'][-1]
        self.assertEqual(ot['seconds'], 300)
        self.assertEqual(ot['start'], 2880)
        self.assertEqual(ot['drawn_end'], 3030)
        self.assertEqual(ot['end'], 3180)

    def test_overtime_elapsed_uses_the_five_minute_slot(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(11, 'PT05M00S', home, away),
            _clock_row(11, 'PT03M00S', home, away),
        ]
        payload = _scale_payload(rows, live=True, quarter_seconds=720)
        ot = payload['periods'][0]
        self.assertEqual(ot['seconds'], 300)
        self.assertEqual(ot['drawn_end'], 120)
        self.assertEqual(payload['margin'][-1]['clock_label'], 'OT 03:00')

    def test_later_overtime_keeps_the_previous_length(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(11, 'PT06M00S', home, away),
            _clock_row(11, 'PT00M00S', home, away),
            _clock_row(12, 'PT02M00S', home, away),
        ]
        ot2 = _scale_payload(rows, live=True, quarter_seconds=720)['periods'][1]
        self.assertEqual(ot2['seconds'], 360)
        self.assertEqual(ot2['drawn_end'], 600)

    def test_a_later_clock_in_feed_order_is_now(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(1, 'PT12M00S', home, away),
            _clock_row(1, 'PT06M00S', home, away, scores={home: 2, away: 0}),
            _clock_row(1, 'PT07M10S', home, away),
        ]
        payload = _scale_payload(rows, live=True, quarter_seconds=720)
        q1 = payload['periods'][0]
        self.assertEqual(q1['drawn_end'], 290)
        point = payload['margin'][-1]
        self.assertEqual(point['t'], 290)
        self.assertEqual(point['home_score'], 2)
        self.assertEqual(point['clock_label'], '1Q 07:10')
        self.assertNotEqual(point['desc'], NOW_DESC)
        self.assertNotIn(GAME_END_DESC, {item['desc'] for item in payload['margin']})

    def test_live_buzzer_is_now_not_game_end(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(1, 'PT12M00S', home, away),
            _clock_row(1, 'PT00M00S', home, away),
            _clock_row(2, 'PT12M00S', home, away),
            _clock_row(2, 'PT00M00S', home, away),
        ]
        payload = _scale_payload(rows, live=True, quarter_seconds=720)
        q2 = payload['periods'][1]
        self.assertEqual(q2['drawn_end'], q2['end'])
        self.assertEqual(payload['margin'][-1]['desc'], NOW_DESC)
        self.assertEqual(payload['margin'][-1]['clock_label'], '2Q 00:00')

    def test_a_finished_earlier_period_still_pads(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(1, 'PT12M00S', home, away),
            _clock_row(1, 'PT00M40S', home, away),
            _clock_row(2, 'PT12M00S', home, away),
            _clock_row(2, 'PT06M00S', home, away),
        ]
        payload = _scale_payload(rows, live=True, quarter_seconds=720)
        q1 = payload['periods'][0]
        self.assertEqual(q1['seconds'], 720)
        self.assertEqual(q1['drawn_end'], 720)
        stints = [
            stint
            for team in payload['teams']
            for player in team['players']
            for stint in player.get('stints') or []
        ]
        self.assertTrue(any(stint['start'] <= 680 and stint['end'] >= 720 for stint in stints))
        self.assertTrue(all(stint['end'] <= 1080 for stint in stints))

    def test_finished_ten_minute_quarter_opens_at_its_own_clock(self):
        home, away = 'home-id', 'away-id'
        rows = [
            _clock_row(1, 'PT10M00S', home, away),
            _clock_row(1, 'PT00M00S', home, away),
        ]
        payload = _scale_payload(rows, live=False, quarter_seconds=720)
        self.assertEqual(payload['margin'][0]['clock_label'], '1Q 10:00')
        self.assertEqual(payload['margin'][-1]['desc'], GAME_END_DESC)

    def test_missing_quarter_length_falls_back_to_ten_minutes(self):
        home, away = 'home-id', 'away-id'
        payload = _scale_payload(
            [_clock_row(1, 'PT06M00S', home, away)],
            live=True,
            quarter_seconds=None,
        )
        q1 = payload['periods'][0]
        self.assertEqual(q1['seconds'], 600)
        self.assertEqual(q1['drawn_end'], 240)
        self.assertEqual(q1['end'], 600)
        self.assertEqual(payload['margin'][-1]['clock_label'], '1Q 06:00')

    def test_season_table_picks_the_quarter(self):
        from synergy_inbounder.settings import EASL_SEASONS, SYNERGY_SEASONS
        self.assertEqual(quarter_seconds_for_season(SYNERGY_SEASONS[0][1]), 720)
        self.assertEqual(quarter_seconds_for_season(EASL_SEASONS[0][1]), 600)
        self.assertEqual(quarter_seconds_for_season(None), 600)
        self.assertEqual(quarter_seconds_for_season('missing'), 600)

    def test_live_and_finished_payloads_stay_cached_apart(self):
        from synergy_inbounder.settings import SYNERGY_SEASONS
        from synergy_reporter.post_game_report import PostGameReport
        home, away = 'home-id', 'away-id'
        report = PostGameReport.__new__(PostGameReport)
        report._lineup_frame_df = _pbp([_clock_row(1, 'PT06M00S', home, away)])
        report.starter_dict = {home: ['p1'], away: ['p2']}
        report.id_table = {home: 'Home', away: 'Away', 'p1': 'A', 'p2': 'B'}
        report.roster = []
        live = report.get_rotation_payload(home, away, live=True, season_id='missing')
        self.assertIs(report.get_rotation_payload(home, away, live=True, season_id='missing'), live)
        self.assertEqual(live['periods'][0]['end'], 600)
        self.assertEqual(live['periods'][0]['drawn_end'], 240)
        finished = report.get_rotation_payload(home, away, live=False, season_id='missing')
        self.assertIsNot(finished, live)
        self.assertEqual(finished['periods'][0]['drawn_end'], finished['periods'][0]['end'])
        self.assertIs(report.get_rotation_payload(home, away, live=False, season_id='missing'), finished)
        plg = report.get_rotation_payload(home, away, live=True, season_id=SYNERGY_SEASONS[0][1])
        self.assertEqual(plg['periods'][0]['end'], 720)
        self.assertIsNot(plg, live)
        self.assertIs(report.get_rotation_payload(home, away, live=True, season_id=SYNERGY_SEASONS[0][1]), plg)


class LivePlayheadTests(unittest.TestCase):
    def test_skips_synthetic_game_end(self):
        t = live_playhead_t({
            'margin': [
                {'t': 0.0, 'desc': 'Game start'},
                {'t': 80.0, 'desc': 'Lin 3PT'},
                {'t': 120.0, 'desc': 'Game end'},
            ],
            'teams': [],
        })
        self.assertEqual(t, 80.0)


if __name__ == '__main__':
    unittest.main()


