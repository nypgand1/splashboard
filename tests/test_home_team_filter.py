import unittest
from unittest.mock import patch

from dash import no_update
import dash_mantine_components as dmc
import pandas as pd

import app  # noqa: F401
from pages import home as home_page
from ui_kit import (
    EMPTY_HOME_FILTER,
    EMPTY_HOME_FILTER_NEXT,
    EMPTY_HOME_FILTER_TEAM_NEXT,
)


def _walk(node):
    yield node
    children = getattr(node, 'children', None)
    if children is None:
        return
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _walk(child)
    else:
        yield from _walk(children)


def _node_id(node):
    return getattr(node, 'id', None)


def _game(
    fixture_id,
    home_id,
    away_id,
    home_name,
    away_name,
    status='SCHEDULED',
    fixture_type='REGULAR',
    start='2026-05-01T19:00:00',
):
    return {
        'fixtureId': fixture_id,
        'status': status,
        'fixtureType': fixture_type,
        'startTimeLocal': start,
        'homeTeam': home_name,
        'awayTeam': away_name,
        'teamIdHome': home_id,
        'teamIdAway': away_id,
        'league': 'PLG',
        'venue': 'Arena',
        'homeScore': None,
        'awayScore': None,
    }


def _season():
    return [
        _game('reg-live', 'braves', 'dreamers', 'Braves', 'Dreamers',
              status='IN_PROGRESS', start='2026-05-20T19:00:00'),
        _game('po-up', 'kings', 'dreamers', 'Kings', 'Dreamers',
              fixture_type='PLAYOFF', start='2026-05-22T19:00:00'),
        _game('po-done', 'kings', 'braves', 'Kings', 'Braves',
              status='FINISHED', fixture_type='PLAYOFF', start='2026-05-10T19:00:00'),
        _game('tbd', '', 'dreamers', 'TBD', 'Dreamers',
              fixture_type='FINAL', start='2026-06-01T19:00:00'),
    ]


class HomeTeamFilterTests(unittest.TestCase):
    def test_menu_uses_entity_ids_and_skips_tbd(self):
        options, visible = home_page.team_menu([
            _game('a', 'kings', 'braves', 'Kings', 'Braves'),
            _game('b', 'other', 'braves', 'Braves', 'Braves'),
            _game('c', '', 'dreamers', 'TBD', 'Dreamers'),
            _game('d', 'blank', 'dreamers', '  ', 'Dreamers'),
        ])
        self.assertTrue(visible)
        self.assertEqual(
            [(item['label'], item['value']) for item in options],
            [
                ('All Teams', 'all'),
                ('Braves', 'braves'),
                ('Braves', 'other'),
                ('Dreamers', 'dreamers'),
                ('Kings', 'kings'),
            ],
        )

    def test_menu_hides_when_fewer_than_two_named_teams(self):
        _options, visible = home_page.team_menu([
            _game('a', 'braves', '', 'Braves', 'TBD'),
        ])
        self.assertFalse(visible)
        self.assertEqual(home_page.coerce_team([
            _game('a', 'braves', '', 'Braves', 'TBD'),
        ], 'braves'), 'all')

    def test_either_side_keeps_one_row(self):
        rows = home_page.candidates_for_team(_season(), 'kings')
        self.assertEqual([row['fixtureId'] for row in rows], ['po-up', 'po-done'])

    def test_team_choice_jumps_only_when_the_stage_has_no_game(self):
        stored = home_page.initial_home_filters()
        stored['show'] = 'upcoming'
        stored['game_type'] = 'REGULAR'
        data, scope = home_page.apply_home_filters(
            'upcoming', 'REGULAR', 'PLG', stored['seasons']['PLG'], stored,
            'home-team', _season(), team='kings',
        )
        self.assertIsNone(scope)
        self.assertEqual(data['show'], 'upcoming')
        self.assertEqual(data['team'], 'kings')
        self.assertEqual(data['game_type'], 'PLAYOFF')

        stayed, _scope = home_page.apply_home_filters(
            'upcoming', 'REGULAR', 'PLG', stored['seasons']['PLG'], stored,
            'home-team', _season(), team='dreamers',
        )
        self.assertEqual(stayed['game_type'], 'REGULAR')
        self.assertEqual(stayed['team'], 'dreamers')

    def test_show_click_uses_the_selected_team(self):
        stored = home_page.initial_home_filters()
        stored['show'] = 'upcoming'
        stored['game_type'] = 'REGULAR'
        stored['team'] = 'kings'
        data, _scope = home_page.apply_home_filters(
            'results', 'REGULAR', 'PLG', stored['seasons']['PLG'], stored,
            'home-show', _season(), team='kings',
        )
        self.assertEqual(data['show'], 'results')
        self.assertEqual(data['team'], 'kings')
        self.assertEqual(data['game_type'], 'PLAYOFF')

    def test_game_type_click_does_not_jump(self):
        stored = home_page.initial_home_filters()
        stored['show'] = 'upcoming'
        stored['game_type'] = 'PLAYOFF'
        stored['team'] = 'kings'
        data, _scope = home_page.apply_home_filters(
            'upcoming', 'REGULAR', 'PLG', stored['seasons']['PLG'], stored,
            'home-game-type', _season(), team='kings',
        )
        self.assertEqual(data['show'], 'upcoming')
        self.assertEqual(data['game_type'], 'REGULAR')
        self.assertEqual(data['team'], 'kings')

    def test_all_teams_keeps_a_stage_that_still_has_a_game(self):
        stored = home_page.initial_home_filters()
        stored['show'] = 'upcoming'
        stored['game_type'] = 'PLAYOFF'
        stored['team'] = 'kings'
        data, _scope = home_page.apply_home_filters(
            'upcoming', 'PLAYOFF', 'PLG', stored['seasons']['PLG'], stored,
            'home-team', _season(), team='all',
        )
        self.assertEqual(data['team'], 'all')
        self.assertEqual(data['show'], 'upcoming')
        self.assertEqual(data['game_type'], 'PLAYOFF')

    def test_all_teams_jumps_when_the_stage_is_empty(self):
        stored = home_page.initial_home_filters()
        stored['show'] = 'upcoming'
        stored['game_type'] = 'FINAL'
        rows = [row for row in _season() if row['fixtureType'] != 'FINAL']
        data, _scope = home_page.apply_home_filters(
            'upcoming', 'FINAL', 'PLG', stored['seasons']['PLG'], stored,
            'home-team', rows, team='all',
        )
        self.assertEqual(data['show'], 'upcoming')
        self.assertEqual(data['game_type'], 'REGULAR')

    def test_league_change_clears_the_team(self):
        stored = home_page.initial_home_filters()
        stored['show'] = 'results'
        stored['team'] = 'kings'
        data, scope = home_page.apply_home_filters(
            'results', 'PLAYOFF', 'EASL', stored['seasons']['PLG'], stored,
            'home-league', team='kings',
        )
        self.assertEqual(data['team'], 'all')
        self.assertIsNotNone(scope)
        self.assertEqual(data['show'], 'results')

    def test_same_league_or_season_trigger_preserves_loaded_and_filters(self):
        stored = home_page.initial_home_filters()
        stored['loaded'] = True
        stored['show'] = 'all'
        stored['game_type'] = 'REGULAR'
        stored['team'] = 'kings'

        data, scope = home_page.apply_home_filters(
            'all', 'REGULAR', 'PLG', stored['seasons']['PLG'], stored,
            'home-league', team='all',
        )
        self.assertIsNone(scope)
        self.assertTrue(data['loaded'])
        self.assertEqual(data['show'], 'all')
        self.assertEqual(data['game_type'], 'REGULAR')
        self.assertEqual(data['team'], 'kings')

        data, scope = home_page.apply_home_filters(
            'all', 'REGULAR', 'PLG', stored['seasons']['PLG'], stored,
            'home-season', team='all',
        )
        self.assertIsNone(scope)
        self.assertTrue(data['loaded'])
        self.assertEqual(data['game_type'], 'REGULAR')
        self.assertEqual(data['team'], 'kings')

        data, scope = home_page.apply_home_filters(
            'all', 'REGULAR', 'EASL', stored['seasons']['PLG'], stored,
            'home-league', team='kings',
        )
        self.assertIsNotNone(scope)
        self.assertFalse(data['loaded'])
        self.assertIsNone(data['game_type'])
        self.assertEqual(data['team'], 'all')

    def test_reload_keeps_a_live_team_and_drops_a_missing_one(self):
        filters = home_page.initial_home_filters()
        filters['loaded'] = True
        filters['show'] = 'upcoming'
        filters['game_type'] = 'REGULAR'
        filters['team'] = 'kings'
        frame = home_page._decorate_schedule(pd.DataFrame([
            {
                'startTimeLocal': '2026-05-22T19:00:00',
                'status': 'SCHEDULED',
                'fixtureType': 'PLAYOFF',
                'fixtureId': 'po-up',
                'venueId': 'v',
                'teamIdHome': 'kings',
                'teamIdAway': 'dreamers',
                'teamScoreHome': None,
                'teamScoreAway': None,
                'Home Team': 'Kings',
                'Away Team': 'Dreamers',
                'Venue': 'Arena',
            },
        ]))
        with patch.object(home_page, 'df_data', return_value=frame), \
                patch.object(home_page, 'refresh_summaries') as refresh:
            page, stored, _poll_disabled = home_page.load_home_game_list(3, None, filters)
        self.assertIs(stored, no_update)
        self.assertEqual(_select(page).value, 'kings')
        self.assertEqual(_segmented(page, 'home-game-type').value, 'REGULAR')
        listed = str(_by_class(page, 'home-schedule-list')[0])
        self.assertIn(EMPTY_HOME_FILTER_TEAM_NEXT, listed)
        self.assertEqual(refresh.call_args[0][1], [])

        filters['team'] = 'gone'
        with patch.object(home_page, 'df_data', return_value=frame):
            page, stored, _poll_disabled = home_page.load_home_game_list(4, None, filters)
        self.assertEqual(stored['team'], 'all')
        self.assertEqual(stored['game_type'], 'REGULAR')
        self.assertEqual(stored['show'], 'upcoming')
        self.assertEqual(_select(page).value, 'all')
        listed = str(_by_class(page, 'home-schedule-list')[0])
        self.assertIn(EMPTY_HOME_FILTER_NEXT, listed)
        self.assertNotIn('Kings', listed)

    def test_empty_copy_and_results_label(self):
        tree = home_page.render_home_page(_season(), show='results', game_type='REGULAR', team='kings')
        listed = str(_by_class(tree, 'home-schedule-list')[0])
        self.assertIn(EMPTY_HOME_FILTER, listed)
        self.assertIn(EMPTY_HOME_FILTER_TEAM_NEXT, listed)
        show = _segmented(tree, 'home-show')
        self.assertEqual(
            [(item['label'], item['value']) for item in show.data],
            [('Upcoming', 'upcoming'), ('Results', 'results'), ('All', 'all')],
        )
        probes = [
            node.children for node in _walk(tree)
            if getattr(node, 'className', None) == 'select-sizer-probe'
        ]
        self.assertIn('All Teams', probes)
        self.assertIn('Kings', probes)
        self.assertIn('Dreamers', probes)
        self.assertNotIn('TBD', probes)

    def test_all_teams_empty_copy_omits_team(self):
        tree = home_page.render_home_page(
            _season(), show='results', game_type='REGULAR', team='all',
        )
        listed = str(_by_class(tree, 'home-schedule-list')[0])
        self.assertIn(EMPTY_HOME_FILTER_NEXT, listed)
        self.assertNotIn(EMPTY_HOME_FILTER_TEAM_NEXT, listed)

    def test_hidden_live_game_is_not_fetched(self):
        with patch.object(home_page, 'refresh_summaries') as refresh:
            home_page._apply_live_clocks(_season(), 'upcoming', 'REGULAR', 'PLG', 'kings')
        self.assertEqual(refresh.call_args[0][1], [])
        with patch.object(home_page, 'refresh_summaries') as refresh:
            home_page._apply_live_clocks(_season(), 'upcoming', 'REGULAR', 'PLG', 'all')
        visible = refresh.call_args[0][1]
        self.assertEqual([row['fixtureId'] for row in visible], ['reg-live'])

    def test_should_poll_home_uses_utc_window_for_easl_and_skips_if_needed(self):
        import datetime
        now_utc = datetime.datetime(2026, 5, 1, 10, 0, tzinfo=datetime.timezone.utc)
        # EASL game at 19:30 JST (UTC+9) = 10:30 UTC -> 30 min ahead -> inside [-30m, +60m]
        easl_imminent = dict(
            _game('e1', 'braves', 'jets', 'Braves', 'Jets', status='SCHEDULED', start='2026-05-01T19:30:00'),
            league='EASL',
            startTimeUTC='2026-05-01T10:30:00Z',
        )
        self.assertTrue(home_page.should_poll_home([easl_imminent], now_utc=now_utc))
        # EASL game at 20:30 JST (UTC+9) = 11:30 UTC -> 90 min ahead -> outside [+60m]
        easl_far = dict(
            _game('e2', 'braves', 'jets', 'Braves', 'Jets', status='SCHEDULED', start='2026-05-01T20:30:00'),
            league='EASL',
            startTimeUTC='2026-05-01T11:30:00Z',
        )
        self.assertFalse(home_page.should_poll_home([easl_far], now_utc=now_utc))
        # IF_NEEDED inside window still does not poll
        if_needed = dict(easl_imminent, status='IF_NEEDED')
        self.assertFalse(home_page.should_poll_home([if_needed], now_utc=now_utc))
        # Finished-only season disables polling
        finished = dict(easl_imminent, status='CONFIRMED')
        self.assertFalse(home_page.should_poll_home([finished], now_utc=now_utc))
        # Any live/pre-tipoff game polls regardless of UTC timestamp
        pending = dict(easl_far, status='PENDING')
        self.assertTrue(home_page.should_poll_home([pending], now_utc=now_utc))

    def test_empty_df_data_unmapped_ids_and_parsed_utc_schedule_polling(self):
        import datetime

        empty_cols = [
            'startTimeLocal', 'startTimeUTC', 'fixtureId', 'fixtureType',
            'venueId', 'status', 'teamIdHome', 'teamScoreHome',
            'teamIdAway', 'teamScoreAway',
        ]
        with patch.object(home_page.Parser, 'parse_season_game_list_df', return_value=pd.DataFrame(columns=empty_cols)), \
                patch.object(home_page.Parser, 'parse_id_tables', return_value={}):
            empty_out = home_page.df_data(prefetch=False)
        self.assertTrue(empty_out.empty)
        self.assertIn('startTimeUTC', empty_out.columns)

        now_utc = datetime.datetime(2026, 5, 1, 10, 0, tzinfo=datetime.timezone.utc)
        parsed = pd.DataFrame([{
            'startTimeLocal': '2026-05-01T18:45:00',
            'startTimeUTC': '2026-05-01T10:45:00Z',
            'fixtureId': 'g-utc',
            'fixtureType': 'REGULAR',
            'venueId': 'v-unmapped',
            'status': 'SCHEDULED',
            'teamIdHome': 'h-unmapped',
            'teamScoreHome': None,
            'teamIdAway': 'a-unmapped',
            'teamScoreAway': None,
        }])
        with patch.object(home_page.Parser, 'parse_season_game_list_df', return_value=parsed), \
                patch.object(home_page.Parser, 'parse_id_tables', return_value={'h-unmapped': 'Braves'}):
            decorated = home_page.df_data(prefetch=False)
        self.assertEqual(decorated.iloc[0]['Venue'], 'TBD')
        self.assertEqual(decorated.iloc[0]['Home Team'], 'Braves')
        self.assertEqual(decorated.iloc[0]['Away Team'], 'TBD')
        self.assertEqual(decorated.iloc[0]['teamIdAway'], 'a-unmapped')
        records = home_page.schedule_records(decorated)
        self.assertTrue(home_page.should_poll_home(records, now_utc=now_utc))

    def test_df_data_sets_timings_and_load_home_game_list_logs_season_metrics(self):
        empty_cols = [
            'startTimeLocal', 'startTimeUTC', 'fixtureId', 'fixtureType',
            'venueId', 'status', 'teamIdHome', 'teamScoreHome',
            'teamIdAway', 'teamScoreAway',
        ]
        with patch.object(home_page.Parser, 'parse_season_game_list_df', return_value=pd.DataFrame(columns=empty_cols)), \
                patch.object(home_page.Parser, 'parse_id_tables', return_value={}):
            empty_out = home_page.df_data(prefetch=False)
        self.assertIn('timings', empty_out.attrs)
        self.assertEqual(set(empty_out.attrs['timings'].keys()), {'season_ms', 'id_table_ms'})

        row_df = pd.DataFrame([{
            'startTimeLocal': '2026-05-01T18:45:00',
            'startTimeUTC': '2026-05-01T10:45:00Z',
            'fixtureId': 'g-1',
            'fixtureType': 'REGULAR',
            'venueId': 'v1',
            'status': 'CONFIRMED',
            'teamIdHome': 'h1',
            'teamScoreHome': 90,
            'teamIdAway': 'a1',
            'teamScoreAway': 80,
        }])
        with patch.object(home_page.Parser, 'parse_season_game_list_df', return_value=row_df), \
                patch.object(home_page.Parser, 'parse_id_tables', return_value={'h1': 'Braves', 'a1': 'Kings'}), \
                patch.object(home_page, 'season_refresh_state', return_value={'label': 'Last Update: 12:00', 'delayed': False}), \
                patch.object(home_page, 'id_refresh_state', return_value={'delayed': False}), \
                patch.object(home_page, '_apply_live_clocks', side_effect=lambda recs, *_args: recs):
            with self.assertLogs('synergy.season', level='INFO') as cm:
                home_page.load_home_game_list(0, None, None)
        self.assertTrue(any(
            'season_ms=' in msg and 'id_table_ms=' in msg and 'clocks_ms=' in msg
            and 'total_ms=' in msg and 'rows=1' in msg
            for msg in cm.output
        ))

        plain_decorated = home_page._decorate_schedule(row_df.assign(Venue='Arena', **{'Home Team': 'Braves', 'Away Team': 'Kings'}))
        self.assertNotIn('timings', plain_decorated.attrs)
        with patch.object(home_page, 'df_data', return_value=plain_decorated), \
                patch.object(home_page, 'season_refresh_state', return_value={'label': 'Last Update: 12:00', 'delayed': False}), \
                patch.object(home_page, 'id_refresh_state', return_value={'delayed': False}), \
                patch.object(home_page, '_apply_live_clocks', side_effect=lambda recs, *_args: recs):
            with self.assertLogs('synergy.season', level='INFO') as cm2:
                home_page.load_home_game_list(0, None, None)
        self.assertTrue(any('season_ms=0 id_table_ms=0' in msg and 'rows=1' in msg for msg in cm2.output))

    def test_df_data_uses_wave_when_id_table_cold_and_defers_prefetch(self):
        from synergy_inbounder import http_wave

        row_df = pd.DataFrame([{
            'startTimeLocal': '2026-05-01T18:45:00',
            'startTimeUTC': '2026-05-01T10:45:00Z',
            'fixtureId': 'g-1',
            'fixtureType': 'REGULAR',
            'venueId': 'v1',
            'status': 'CONFIRMED',
            'teamIdHome': 'h1',
            'teamScoreHome': 90,
            'teamIdAway': 'a1',
            'teamScoreAway': 80,
        }])
        with patch.object(home_page, 'cached_id_table', return_value=None), \
                patch.object(home_page, 'run_wave', wraps=http_wave.run_wave) as wave_spy, \
                patch.object(home_page.Parser, 'parse_season_game_list_df', return_value=row_df), \
                patch.object(home_page.Parser, 'parse_id_tables', return_value={'h1': 'Braves', 'a1': 'Kings'}), \
                patch('synergy_inbounder.runtime_cache.prefetch_latest_games') as prefetch_mock:
            out = home_page.df_data(prefetch=True)
        self.assertEqual(wave_spy.call_count, 1)
        self.assertEqual(prefetch_mock.call_args.kwargs.get('defer_seconds'), 2.0)
        self.assertEqual(set(out.attrs['timings'].keys()), {'season_ms', 'id_table_ms'})


def _by_class(node, class_name):
    found = []
    for item in _walk(node):
        classes = getattr(item, 'className', None) or ''
        if class_name in str(classes).split():
            found.append(item)
    return found


def _segmented(node, node_id):
    for item in _walk(node):
        if _node_id(item) == node_id and isinstance(item, dmc.SegmentedControl):
            return item
    return None


def _select(node):
    for item in _walk(node):
        if _node_id(item) == 'home-team' and isinstance(item, dmc.Select):
            return item
    return None
