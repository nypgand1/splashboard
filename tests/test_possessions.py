import unittest

import pandas as pd

from synergy_inbounder.possessions import annotate_possessions, lineup_credit_moves, possession_counts
from synergy_inbounder.pre_processing_func import process_lineup_pbp, process_lineup_stats


def _row(**kwargs):
    base = {
        'eventType': '2pt',
        'subType': 'layup',
        'entityId': 'home',
        'periodId': 1,
        'clock': 'PT10M0S',
        'success': 0,
        'sequence': 1,
        'personId': None,
    }
    base.update(kwargs)
    return base


def _counts(rows):
    return possession_counts(pd.DataFrame(rows))


class PossessionWalkTests(unittest.TestCase):
    def test_made_field_goal_is_one_trip_and_api_possession_is_ignored(self):
        counts = _counts([
            _row(eventType='possession', subType=None, success=None, sequence=1),
            _row(eventType='2pt', success=1, sequence=2),
            _row(eventType='possession', subType=None, success=None, sequence=3),
        ])
        self.assertEqual(counts, {'home': 1})

    def test_and_one_free_throw_stays_in_the_field_goal_trip(self):
        counts = _counts([
            _row(eventType='2pt', success=1, sequence=1),
            _row(eventType='freeThrow', subType='1Of1', success=1, sequence=2),
        ])
        self.assertEqual(counts, {'home': 1})

    def test_offensive_rebound_does_not_start_a_new_trip(self):
        counts = _counts([
            _row(eventType='2pt', success=0, sequence=1),
            _row(eventType='rebound', subType='offensive', success=None, sequence=2),
            _row(eventType='2pt', success=1, sequence=3),
        ])
        self.assertEqual(counts, {'home': 1})

    def test_defensive_rebound_and_turnover_end_trips(self):
        counts = _counts([
            _row(eventType='2pt', success=0, sequence=1),
            _row(eventType='rebound', subType='defensive', entityId='away', success=None, sequence=2),
            _row(eventType='turnover', subType='badPass', entityId='away', success=None, sequence=3),
            _row(eventType='steal', subType=None, entityId='home', success=None, sequence=4),
        ])
        self.assertEqual(counts, {'home': 1, 'away': 1})

    def test_walks_frame_order_not_sequence(self):
        counts = _counts([
            _row(eventType='rebound', subType='defensive', entityId='away', success=None, sequence=20),
            _row(eventType='2pt', success=0, entityId='home', sequence=10),
        ])
        self.assertEqual(counts, {})

    def test_technical_free_throw_does_not_end_the_open_trip(self):
        counts = _counts([
            _row(eventType='2pt', success=0, sequence=1),
            _row(eventType='foul', subType='technical', entityId='away', success=None, sequence=2),
            _row(eventType='freeThrow', subType='1Of1', entityId='away', success=1, sequence=3),
            _row(eventType='2pt', success=1, sequence=4),
        ])
        self.assertEqual(counts, {'home': 1})

    def test_period_end_closes_a_used_trip(self):
        counts = _counts([
            _row(eventType='2pt', success=0, sequence=1),
            _row(eventType='period', subType='end', entityId=None, success=None, sequence=2, clock='PT0M0S'),
        ])
        self.assertEqual(counts, {'home': 1})

    def test_unused_trip_at_period_end_is_not_counted(self):
        counts = _counts([
            _row(eventType='rebound', subType='defensive', entityId='home', success=None, sequence=1),
            _row(eventType='period', subType='end', entityId=None, success=None, sequence=2, clock='PT0M0S'),
        ])
        self.assertEqual(counts, {})

    def test_same_team_defensive_rebound_keeps_the_used_trip(self):
        counts = _counts([
            _row(eventType='2pt', success=0, sequence=1),
            _row(eventType='rebound', subType='defensive', entityId='home', success=None, sequence=2),
            _row(eventType='period', subType='end', entityId=None, success=None, sequence=3, clock='PT0M0S'),
        ])
        self.assertEqual(counts, {'home': 1})

    def test_empty_frame_has_no_counts(self):
        self.assertEqual(possession_counts(pd.DataFrame()), {})

    def test_used_trip_without_a_rebound_counts_when_the_other_team_starts(self):
        rows = [
            _row(eventType='2pt', success=0, entityId='home', sequence=1),
            _row(eventType='block', entityId='away', success=None, sequence=2),
            _row(eventType='3pt', success=1, entityId='away', sequence=3),
        ]
        df = annotate_possessions(pd.DataFrame(rows))
        self.assertEqual(possession_counts(df), {'home': 1, 'away': 1})
        home_end = df[(df['poss_end']) & (df['poss_team_id'] == 'home')]
        self.assertEqual(len(home_end), 1)
        self.assertEqual(home_end.iloc[0]['eventType'], '2pt')

    def test_late_earlier_free_throw_stays_in_the_closed_trip(self):
        rows = [
            _row(eventType='foul', subType='personal', entityId='away', success=None, sequence=1),
            _row(eventType='freeThrow', subType='2Of2', success=1, entityId='home', sequence=2),
            _row(eventType='freeThrow', subType='1Of2', success=1, entityId='home', sequence=3),
            _row(eventType='2pt', success=1, entityId='away', sequence=4),
        ]
        df = annotate_possessions(pd.DataFrame(rows))
        self.assertEqual(possession_counts(df), {'home': 1, 'away': 1})
        self.assertEqual(df.iloc[1]['poss_id'], df.iloc[2]['poss_id'])
        self.assertTrue(bool(df.iloc[1]['poss_end']))
        self.assertFalse(bool(df.iloc[2]['poss_end']))
        poss_moves, ft_moves = lineup_credit_moves(df)
        self.assertEqual(poss_moves, [(1, 0)])
        self.assertEqual(sorted(ft_moves), [(1, 0), (2, 0)])

    def test_a_later_last_free_throw_starts_another_trip(self):
        counts = _counts([
            _row(eventType='freeThrow', subType='2Of2', success=1, sequence=1),
            _row(eventType='freeThrow', subType='2Of2', success=1, sequence=2),
        ])
        self.assertEqual(counts, {'home': 2})

    def test_missed_last_free_throw_keeps_the_next_free_throw_in_the_open_trip(self):
        df = annotate_possessions(pd.DataFrame([
            _row(eventType='freeThrow', subType='2Of2', success=0, sequence=1),
            _row(eventType='freeThrow', subType='1Of2', success=1, sequence=2),
            _row(eventType='period', subType='end', entityId=None, success=None, sequence=3, clock='PT0M0S'),
        ]))
        self.assertEqual(possession_counts(df), {'home': 1})
        self.assertEqual(df.iloc[0]['poss_id'], df.iloc[1]['poss_id'])
        self.assertFalse(bool(df.iloc[1]['poss_end']))

    def test_same_clock_def_reb_between_fts_is_normalized_without_reordering_rows(self):
        # Form 1 (PLG 072b26d3 3Q 11:21): foul -> 1Of2(made) -> opp def reb -> 2Of2(miss)
        rows = [
            _row(eventType='foul', subType='personal', entityId='away', clock='PT11M21S', success=None, sequence=1040),
            _row(eventType='freeThrow', subType='1Of2', entityId='home', clock='PT11M21S', success=1, sequence=1041),
            _row(eventType='rebound', subType='defensive', entityId='away', clock='PT11M21S', success=None, sequence=1043),
            _row(eventType='freeThrow', subType='2Of2', entityId='home', clock='PT11M21S', success=0, sequence=1042),
            _row(eventType='2pt', subType='layup', entityId='away', clock='PT11M00S', success=1, sequence=1044),
        ]
        with self.assertLogs('synergy.data', level='DEBUG') as caught:
            df = annotate_possessions(pd.DataFrame(rows))
        # Row order stays immutable
        self.assertEqual(list(df['sequence']), [1040, 1041, 1043, 1042, 1044])
        self.assertEqual(possession_counts(df), {'home': 1, 'away': 1})
        self.assertEqual(df.iloc[1]['poss_id'], df.iloc[2]['poss_id'])
        self.assertEqual(df.iloc[1]['poss_id'], df.iloc[3]['poss_id'])
        self.assertTrue(bool(df.iloc[2]['poss_end']))
        self.assertEqual(df.iloc[2]['poss_team_id'], 'home')
        self.assertFalse(bool(df.iloc[3]['poss_end']))
        self.assertTrue(any('normalized same-clock FT cluster' in line for line in caught.output))
        poss_moves, ft_moves = lineup_credit_moves(df)
        self.assertEqual(poss_moves, [(2, 0)])
        self.assertEqual(sorted(ft_moves), [(1, 0), (3, 0)])

    def test_same_clock_def_reb_before_reversed_missed_fts_and_lineup_credit(self):
        # Form 2: foul -> opp def reb -> 2Of2(miss) -> 1Of2(miss)
        rows = [
            _row(eventType='foul', subType='personal', entityId='away', clock='PT08M00S', success=None, sequence=1),
            _row(eventType='rebound', subType='defensive', entityId='away', clock='PT08M00S', success=None, sequence=4),
            _row(eventType='freeThrow', subType='2Of2', entityId='home', clock='PT08M00S', success=0, sequence=3),
            _row(eventType='freeThrow', subType='1Of2', entityId='home', clock='PT08M00S', success=0, sequence=2),
            _row(eventType='2pt', subType='layup', entityId='away', clock='PT07M40S', success=1, sequence=5),
        ]
        df = annotate_possessions(pd.DataFrame(rows))
        self.assertEqual(list(df['sequence']), [1, 4, 3, 2, 5])
        self.assertEqual(possession_counts(df), {'home': 1, 'away': 1})
        self.assertEqual(df.iloc[1]['poss_id'], df.iloc[2]['poss_id'])
        self.assertEqual(df.iloc[2]['poss_id'], df.iloc[3]['poss_id'])
        self.assertTrue(bool(df.iloc[1]['poss_end']))
        self.assertEqual(df.iloc[1]['poss_team_id'], 'home')
        poss_moves, ft_moves = lineup_credit_moves(df)
        self.assertEqual(poss_moves, [(1, 0)])
        self.assertEqual(sorted(ft_moves), [(2, 0), (3, 0)])

    def test_same_clock_reversed_fts_before_def_reb(self):
        # Form 3: foul -> 2Of2(miss) -> 1Of2(made) -> opp def reb
        rows = [
            _row(eventType='foul', subType='personal', entityId='away', clock='PT06M00S', success=None, sequence=1),
            _row(eventType='freeThrow', subType='2Of2', entityId='home', clock='PT06M00S', success=0, sequence=3),
            _row(eventType='freeThrow', subType='1Of2', entityId='home', clock='PT06M00S', success=1, sequence=2),
            _row(eventType='rebound', subType='defensive', entityId='away', clock='PT06M00S', success=None, sequence=4),
        ]
        df = annotate_possessions(pd.DataFrame(rows))
        self.assertEqual(possession_counts(df), {'home': 1})
        self.assertTrue(bool(df.iloc[3]['poss_end']))
        self.assertEqual(df.iloc[1]['poss_id'], df.iloc[2]['poss_id'])
        self.assertEqual(df.iloc[2]['poss_id'], df.iloc[3]['poss_id'])
        poss_moves, ft_moves = lineup_credit_moves(df)
        self.assertEqual(poss_moves, [(3, 0)])
        self.assertEqual(sorted(ft_moves), [(1, 0), (2, 0)])

    def test_post_foul_off_reb_guard_and_legitimate_oreb_before_foul(self):
        # Legitimate missed FG -> oreb -> foul -> 1Of2 -> 2Of2 stays untouched
        legit = annotate_possessions(pd.DataFrame([
            _row(eventType='2pt', entityId='home', clock='PT05M00S', success=0, sequence=1),
            _row(eventType='rebound', subType='offensive', entityId='home', clock='PT05M00S', success=None, sequence=2),
            _row(eventType='foul', subType='personal', entityId='away', clock='PT05M00S', success=None, sequence=3),
            _row(eventType='freeThrow', subType='1Of2', entityId='home', clock='PT05M00S', success=1, sequence=4),
            _row(eventType='freeThrow', subType='2Of2', entityId='home', clock='PT05M00S', success=0, sequence=5),
            _row(eventType='2pt', entityId='home', clock='PT04M50S', success=1, sequence=6),
        ]))
        self.assertEqual(possession_counts(legit), {'home': 1})
        self.assertEqual(legit.iloc[0]['poss_id'], legit.iloc[5]['poss_id'])

        # Post-foul scrambled oreb before missed 2Of2 moves after 2Of2
        post_foul = annotate_possessions(pd.DataFrame([
            _row(eventType='foul', subType='personal', entityId='away', clock='PT05M00S', success=None, sequence=1),
            _row(eventType='rebound', subType='offensive', entityId='home', clock='PT05M00S', success=None, sequence=4),
            _row(eventType='freeThrow', subType='2Of2', entityId='home', clock='PT05M00S', success=0, sequence=3),
            _row(eventType='freeThrow', subType='1Of2', entityId='home', clock='PT05M00S', success=1, sequence=2),
            _row(eventType='2pt', entityId='home', clock='PT04M50S', success=1, sequence=5),
        ]))
        self.assertEqual(possession_counts(post_foul), {'home': 1})
        self.assertEqual(post_foul.iloc[1]['poss_id'], post_foul.iloc[4]['poss_id'])

        # Missing-foul missed FG -> oreb -> 1Of2 -> 2Of2(miss) does NOT move oreb after 2Of2
        no_foul = annotate_possessions(pd.DataFrame([
            _row(eventType='2pt', entityId='home', clock='PT05M00S', success=0, sequence=1),
            _row(eventType='rebound', subType='offensive', entityId='home', clock='PT05M00S', success=None, sequence=2),
            _row(eventType='freeThrow', subType='1Of2', entityId='home', clock='PT05M00S', success=1, sequence=3),
            _row(eventType='freeThrow', subType='2Of2', entityId='home', clock='PT05M00S', success=0, sequence=4),
            _row(eventType='period', subType='end', entityId=None, clock='PT00M00S', success=None, sequence=5),
        ]))
        self.assertEqual(possession_counts(no_foul), {'home': 1})

    def test_and_one_with_scrambled_def_reb_stays_one_trip(self):
        df = annotate_possessions(pd.DataFrame([
            _row(eventType='2pt', entityId='home', clock='PT04M00S', success=1, sequence=1),
            _row(eventType='foul', subType='personal', entityId='away', clock='PT04M00S', success=None, sequence=2),
            _row(eventType='foul', subType='drawn', entityId='home', clock='PT04M00S', success=None, sequence=3),
            _row(eventType='rebound', subType='defensive', entityId='away', clock='PT04M00S', success=None, sequence=5),
            _row(eventType='freeThrow', subType='1Of1', entityId='home', clock='PT04M00S', success=0, sequence=4),
        ]))
        self.assertEqual(possession_counts(df), {'home': 1})
        self.assertFalse(bool(df.iloc[0]['poss_end']))
        self.assertTrue(bool(df.iloc[3]['poss_end']))
        self.assertEqual(df.iloc[0]['poss_id'], df.iloc[4]['poss_id'])
        self.assertEqual(df.iloc[0]['poss_id'], df.iloc[3]['poss_id'])

    def test_missing_clock_columns_are_noop(self):
        df = annotate_possessions(pd.DataFrame([
            {'eventType': '2pt', 'subType': 'layup', 'entityId': 'home', 'success': 1},
        ]))
        self.assertEqual(possession_counts(df), {'home': 1})


class LineupPossessionCreditTests(unittest.TestCase):
    def test_poss_is_credited_to_the_lineup_on_the_end_row(self):
        home = 'home'
        rows = [
            _row(eventType='period', subType='start', entityId=home, clock='PT12M0S', sequence=1),
            _row(eventType='possession', subType=None, success=None, clock='PT11M0S', sequence=2),
            _row(eventType='substitution', subType='out', personId='p1', clock='PT11M0S', sequence=3),
            _row(eventType='substitution', subType='in', personId='p6', clock='PT11M0S', sequence=4),
            _row(eventType='2pt', success=1, clock='PT10M0S', sequence=5),
            _row(eventType='period', subType='end', entityId=None, clock='PT9M0S', sequence=6),
        ]
        df = pd.DataFrame(rows)
        process_lineup_pbp(df, {home: ['p1', 'p2', 'p3', 'p4', 'p5']})
        stats = process_lineup_stats(df)[home]
        ended = stats[stats['POSS'] > 0]
        self.assertEqual(len(ended), 1)
        self.assertEqual(ended.iloc[0]['POSS'], 1)
        self.assertIn('p6', ended.iloc[0][home])
        self.assertNotIn('p1', ended.iloc[0][home])

    def _stats(self, rows):
        home = 'home'
        away = 'away'
        df = pd.DataFrame(rows)
        process_lineup_pbp(df, {
            home: ['p1', 'p2', 'p3', 'p4', 'p5'],
            away: ['d1', 'd2', 'd3', 'd4', 'd5'],
        })
        stats = process_lineup_stats(df)[home]
        pre = stats[stats[home].apply(lambda players: 'p5' in players and 'p6' not in players)]
        post = stats[stats[home].apply(lambda players: 'p6' in players and 'p5' not in players)]
        return pre, post

    def test_and_one_without_a_sub_keeps_the_free_throw_on_that_lineup(self):
        home = 'home'
        away = 'away'
        rows = [
            _row(eventType='period', subType='start', entityId=home, clock='PT12M0S', sequence=1),
            _row(eventType='2pt', success=1, entityId=home, personId='p1', clock='PT10M0S', sequence=2),
            _row(eventType='foul', subType='personal', entityId=away, personId='d1', clock='PT10M0S', sequence=3),
            _row(eventType='foul', subType='drawn', entityId=home, personId='p1', clock='PT10M0S', sequence=4),
            _row(eventType='freeThrow', subType='1Of1', success=1, entityId=home, personId='p1', clock='PT10M0S', sequence=5),
            _row(eventType='period', subType='end', entityId=None, clock='PT9M0S', sequence=6),
        ]
        df = pd.DataFrame(rows)
        process_lineup_pbp(df, {home: ['p1', 'p2', 'p3', 'p4', 'p5'], away: ['d1', 'd2', 'd3', 'd4', 'd5']})
        stats = process_lineup_stats(df)[home]
        self.assertEqual(len(stats), 1)
        row = stats.iloc[0]
        self.assertEqual(row['POSS'], 1)
        self.assertEqual(row['PTS'], 3)
        self.assertEqual(row['1M'], 1)
        self.assertEqual(row['1A'], 1)

    def test_and_one_after_a_sub_keeps_the_possession_with_the_foul_lineup(self):
        home = 'home'
        away = 'away'
        rows = [
            _row(eventType='period', subType='start', entityId=home, clock='PT12M0S', sequence=1),
            _row(eventType='2pt', success=0, entityId=home, personId='p1', clock='PT11M0S', sequence=2),
            _row(eventType='rebound', subType='offensive', entityId=home, success=None, clock='PT11M0S', sequence=3),
            _row(eventType='2pt', success=0, entityId=home, personId='p1', clock='PT10M40S', sequence=4),
            _row(eventType='rebound', subType='offensive', entityId=home, success=None, clock='PT10M40S', sequence=5),
            _row(eventType='2pt', success=1, entityId=home, personId='p2', clock='PT10M20S', sequence=6),
            _row(eventType='3pt', success=1, entityId=home, personId='p1', clock='PT09M40S', sequence=7),
            _row(eventType='2pt', success=0, entityId=home, personId='p1', clock='PT09M0S', sequence=8),
            _row(eventType='rebound', subType='offensive', entityId=home, success=None, clock='PT09M0S', sequence=9),
            _row(eventType='2pt', success=1, entityId=home, personId='p2', clock='PT08M40S', sequence=10),
            _row(eventType='foul', subType='personal', entityId=away, personId='d1', clock='PT08M40S', sequence=11),
            _row(eventType='foul', subType='drawn', entityId=home, personId='p2', clock='PT08M40S', sequence=12),
            _row(eventType='substitution', subType='out', entityId=home, personId='p5', clock='PT08M20S', sequence=13),
            _row(eventType='substitution', subType='in', entityId=home, personId='p6', clock='PT08M20S', sequence=14),
            _row(eventType='freeThrow', subType='1Of1', success=1, entityId=home, personId='p2', clock='PT08M0S', sequence=15),
            _row(eventType='period', subType='end', entityId=None, clock='PT07M0S', sequence=16),
        ]
        pre, post = self._stats(rows)
        self.assertEqual(len(pre), 1)
        self.assertEqual(len(post), 1)
        self.assertEqual(pre.iloc[0]['POSS'], 3)
        self.assertEqual(pre.iloc[0]['PTS'], 8)
        self.assertEqual(pre.iloc[0]['2A'] + pre.iloc[0]['3A'], 6)
        self.assertEqual(pre.iloc[0]['1M'], 1)
        self.assertEqual(pre.iloc[0]['1A'], 1)
        self.assertEqual(pre.iloc[0]['OR'], 3)
        self.assertEqual(post.iloc[0]['POSS'], 0)
        self.assertEqual(post.iloc[0]['PTS'], 0)
        self.assertEqual(post.iloc[0]['1M'], 0)
        self.assertEqual(post.iloc[0]['1A'], 0)

    def test_missed_last_free_throw_keeps_the_possession_and_leaves_the_extra_shot(self):
        home = 'home'
        away = 'away'
        rows = [
            _row(eventType='period', subType='start', entityId=home, clock='PT12M0S', sequence=1),
            _row(eventType='foul', subType='personal', entityId=away, personId='d1', clock='PT11M0S', sequence=2),
            _row(eventType='foul', subType='drawn', entityId=home, personId='p1', clock='PT11M0S', sequence=3),
            _row(eventType='freeThrow', subType='1Of2', success=1, entityId=home, personId='p1', clock='PT11M0S', sequence=4),
            _row(eventType='substitution', subType='out', entityId=home, personId='p5', clock='PT10M30S', sequence=5),
            _row(eventType='substitution', subType='in', entityId=home, personId='p6', clock='PT10M30S', sequence=6),
            _row(eventType='freeThrow', subType='2Of2', success=0, entityId=home, personId='p1', clock='PT10M0S', sequence=7),
            _row(eventType='rebound', subType='offensive', entityId=home, success=None, clock='PT09M40S', sequence=8),
            _row(eventType='2pt', success=0, entityId=home, personId='p6', clock='PT09M20S', sequence=9),
            _row(eventType='rebound', subType='defensive', entityId=away, success=None, clock='PT09M0S', sequence=10),
            _row(eventType='period', subType='end', entityId=None, clock='PT08M0S', sequence=11),
        ]
        pre, post = self._stats(rows)
        self.assertEqual(pre.iloc[0]['POSS'], 1)
        self.assertEqual(pre.iloc[0]['PTS'], 1)
        self.assertEqual(pre.iloc[0]['1M'], 1)
        self.assertEqual(pre.iloc[0]['1A'], 2)
        self.assertEqual(pre.iloc[0]['2A'], 0)
        self.assertEqual(post.iloc[0]['POSS'], 0)
        self.assertEqual(post.iloc[0]['PTS'], 0)
        self.assertEqual(post.iloc[0]['1A'], 0)
        self.assertEqual(post.iloc[0]['2A'], 1)
        self.assertEqual(post.iloc[0]['OR'], 1)

    def test_missed_last_free_throw_then_a_defensive_rebound_gives_the_new_five_nothing(self):
        home = 'home'
        away = 'away'
        rows = [
            _row(eventType='period', subType='start', entityId=home, clock='PT12M0S', sequence=1),
            _row(eventType='foul', subType='personal', entityId=away, personId='d1', clock='PT11M0S', sequence=2),
            _row(eventType='foul', subType='drawn', entityId=home, personId='p1', clock='PT11M0S', sequence=3),
            _row(eventType='substitution', subType='out', entityId=home, personId='p5', clock='PT10M30S', sequence=4),
            _row(eventType='substitution', subType='in', entityId=home, personId='p6', clock='PT10M30S', sequence=5),
            _row(eventType='freeThrow', subType='2Of2', success=0, entityId=home, personId='p1', clock='PT10M0S', sequence=6),
            _row(eventType='rebound', subType='defensive', entityId=away, success=None, clock='PT09M0S', sequence=7),
            _row(eventType='period', subType='end', entityId=None, clock='PT08M0S', sequence=8),
        ]
        pre, post = self._stats(rows)
        self.assertEqual(pre.iloc[0]['POSS'], 1)
        self.assertEqual(pre.iloc[0]['PTS'], 0)
        self.assertEqual(pre.iloc[0]['1M'], 0)
        self.assertEqual(pre.iloc[0]['1A'], 1)
        self.assertEqual(post.iloc[0]['POSS'], 0)
        self.assertEqual(post.iloc[0]['PTS'], 0)
        self.assertEqual(post.iloc[0]['1A'], 0)
        self.assertEqual(post.iloc[0]['2A'], 0)


class PossessionColumnTests(unittest.TestCase):
    def test_end_row_records_the_offense_not_the_rebounder(self):
        df = annotate_possessions(pd.DataFrame([
            _row(eventType='2pt', success=0, sequence=1),
            _row(eventType='rebound', subType='defensive', entityId='away', success=None, sequence=2),
        ]))
        end = df[df['poss_end']]
        self.assertEqual(len(end), 1)
        self.assertEqual(end.iloc[0]['poss_team_id'], 'home')
        self.assertEqual(end.iloc[0]['entityId'], 'away')
