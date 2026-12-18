import json
import threading
import time
import unittest
from unittest.mock import patch

import pandas as pd

from synergy_inbounder.communicator import (
    Communicator,
    LiveBudgetExhaustedError,
    LiveBudgetWait,
    SynergyApiError,
    SynergyAuthError,
    drop_cached_live_urls,
)
from synergy_inbounder.live_budget import BUDGET, parse_retry_after
from synergy_inbounder.runtime_cache import (
    clear_runtime_caches,
    get_cached_id_table,
    get_cached_report,
    get_cached_season_df,
    id_refresh_state,
    report_refresh_state,
    season_refresh_state,
)
from synergy_inbounder.settings import SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID
from ui_kit import ERROR_HOME, REFRESH_DELAYED


LIVE_PBP = 'https://example.test/o/org/fixtures/g/playbyplay/live'
OFFICIAL_PBP = 'https://example.test/o/org/fixtures/g/playbyplay'


class FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {'data': {}}
        self.headers = {}
        self.from_cache = False

    def json(self):
        return self._payload


def _clock(start=1000.0):
    state = {'now': start}

    def monotonic():
        return state['now']

    return state, monotonic


class LiveBudgetTests(unittest.TestCase):
    def setUp(self):
        clear_runtime_caches()

    def tearDown(self):
        clear_runtime_caches()

    def test_retry_after_falls_back_to_sixty_seconds(self):
        self.assertEqual(parse_retry_after('12'), 12.0)
        self.assertEqual(parse_retry_after('nope'), 60.0)
        self.assertEqual(parse_retry_after(-3), 60.0)
        self.assertEqual(parse_retry_after('86400'), 300.0)
        self.assertEqual(parse_retry_after('nan'), 60.0)
        self.assertEqual(parse_retry_after(0), 60.0)
        self.assertEqual(parse_retry_after('0'), 60.0)
        self.assertEqual(parse_retry_after(True), 60.0)
        self.assertEqual(parse_retry_after(False), 60.0)

    def test_note_429_returns_the_parsed_pause(self):
        self.assertEqual(BUDGET.note_429('p429', '12', now=0), 12.0)
        self.assertEqual(BUDGET.note_429('p429', None, now=0), 60.0)

    def test_a_two_page_game_waits_for_two_pbp_slots(self):
        self.assertEqual(BUDGET.acquire('pp', 'g', False, 0, 0), 'fetch')
        BUDGET.release('pp')
        BUDGET.note_pbp_pages('pp', 'g', 2)
        self.assertEqual(BUDGET.acquire('pp', 'g', True, 40, 40), 'serve')
        self.assertEqual(BUDGET.acquire('pp', 'g', True, 40, 61), 'fetch')
        BUDGET.release('pp')
        BUDGET.note_pbp_pages('pp', 'g', 1)
        self.assertEqual(BUDGET.acquire('pp', 'g', True, 40, 100), 'fetch')

    def test_forget_clears_expected_pages(self):
        BUDGET.note_pbp_pages('fp', 'g', 2)
        BUDGET.forget('fp', 'g')
        self.assertNotIn('g', BUDGET._expected_pbp_pages.get('fp', {}))

    def test_is_cooling_separates_summary(self):
        BUDGET.note_429('ic', '30', now=0, route='summary')
        self.assertTrue(BUDGET.is_cooling('ic', 'summary', 10))
        self.assertFalse(BUDGET.is_cooling('ic', 'pbp', 10))
        BUDGET.note_429('ic', '30', now=0)
        self.assertTrue(BUDGET.is_cooling('ic', 'pbp', 10))

    def test_route_count_reports_the_window(self):
        self.assertTrue(BUDGET.try_spend('rc', 'pbp', 0))
        self.assertEqual(BUDGET.route_count('rc', 'pbp', 10), 1)
        self.assertEqual(BUDGET.route_count('rc', 'pbp', 61), 0)

    def test_in_hold_scopes_to_five_bundle_routes_only(self):
        self.assertEqual(BUDGET.acquire('hold', 'a', False, 0, 0), 'fetch')
        self.assertTrue(BUDGET.in_hold('hold', 'pbp'))
        self.assertFalse(BUDGET.in_hold('hold', 'live'))
        BUDGET.release('hold')

    def test_two_games_burst_then_take_turns(self):
        self.assertEqual(BUDGET.acquire('rot', 'b', False, 0, 0), 'fetch')
        self.assertEqual(BUDGET.acquire('rot', 'a', False, 0, 0), 'fetch')
        self.assertEqual(BUDGET.acquire('rot', 'b', True, 40, 10), 'serve')
        self.assertEqual(BUDGET.acquire('rot', 'a', True, 40, 40), 'serve')
        self.assertEqual(BUDGET.acquire('rot', 'b', True, 40, 60), 'serve')
        self.assertEqual(BUDGET.acquire('rot', 'a', True, 40, 60), 'fetch')
        self.assertEqual(BUDGET.acquire('rot', 'a', True, 40, 95), 'serve')
        self.assertEqual(BUDGET.acquire('rot', 'b', True, 40, 95), 'fetch')

    def test_single_game_waits_for_short_ttl_then_skips_a_full_budget(self):
        self.assertEqual(BUDGET.acquire('one', 'a', False, 0, 0), 'fetch')
        self.assertEqual(BUDGET.acquire('one', 'a', True, 10, 10), 'serve')
        self.assertEqual(BUDGET.acquire('one', 'a', True, 30, 30), 'fetch')
        self.assertEqual(BUDGET.acquire('one', 'a', True, 35, 50), 'serve')

    def test_cooldown_delays_our_turn_and_fails_without_a_snapshot(self):
        self.assertEqual(BUDGET.acquire('cool', 'a', False, 0, 0), 'fetch')
        BUDGET.note_429('cool', None, now=0)
        self.assertEqual(BUDGET.acquire('cool', 'a', True, 30, 10), 'delay')
        self.assertEqual(BUDGET.acquire('cool', 'a', False, 30, 10), 'fail')

    def test_a_full_route_refuses_the_extra_retry(self):
        self.assertEqual(BUDGET.acquire('retry', 'a', False, 0, 0), 'fetch')
        self.assertTrue(BUDGET.in_hold('retry'))
        self.assertTrue(BUDGET.allow_retry('retry', 'pbp', 0))
        self.assertFalse(BUDGET.allow_retry('retry', 'pbp', 0))
        self.assertTrue(BUDGET.allow_retry('retry', 'team', 0))
        BUDGET.release('retry')
        self.assertFalse(BUDGET.in_hold('retry'))

    def test_forget_drops_a_game_from_the_rotation(self):
        self.assertEqual(BUDGET.acquire('gone', 'a', False, 0, 0), 'fetch')
        self.assertEqual(BUDGET.acquire('gone', 'b', False, 0, 0), 'fetch')
        BUDGET.forget('gone', 'a')
        self.assertEqual(BUDGET.acquire('gone', 'b', True, 40, 60), 'fetch')

    def test_a_reserved_game_without_a_snapshot_does_not_jump(self):
        self.assertEqual(BUDGET.acquire('slot', 'a', False, 0, 0), 'fetch')
        self.assertEqual(BUDGET.acquire('slot', 'b', False, 0, 50), 'fetch')
        self.assertEqual(BUDGET.acquire('slot', 'a', False, 61, 61), 'fail')
        self.assertEqual(BUDGET.acquire('slot', 'b', True, 11, 61), 'serve')

    def test_a_quiet_game_leaves_after_seventy_seconds(self):
        self.assertEqual(BUDGET.acquire('watch', 'old', False, 0, 0), 'fetch')
        self.assertEqual(BUDGET.acquire('watch', 'new', False, 0, 0), 'fetch')
        self.assertEqual(BUDGET.acquire('watch', 'new', True, 40, 70), 'fetch')

    def test_organizations_do_not_share_a_budget(self):
        self.assertEqual(BUDGET.acquire('plg', 'g', False, 0, 0), 'fetch')
        self.assertEqual(BUDGET.acquire('easl', 'g', False, 0, 0), 'fetch')


class LiveReportFailureTests(unittest.TestCase):
    def setUp(self):
        clear_runtime_caches()
        get_cached_report.factory = None

    def tearDown(self):
        get_cached_report.factory = None
        clear_runtime_caches()

    def test_a_failed_turn_keeps_the_snapshot_until_the_next_success(self):
        import app  # noqa: F401
        from pages import game as game_page

        clock, monotonic = _clock()

        class Scripted:
            mode = 'ok'

            def __init__(self, game_id, organization_id=None):
                if Scripted.mode == 'boom':
                    raise SynergyApiError('500')
                self.game_id = game_id

        with patch('synergy_reporter.post_game_report.PostGameReport', Scripted), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='IN_PROGRESS'), \
                patch('synergy_inbounder.runtime_cache.wall_now', side_effect=monotonic):
            first = get_cached_report('g', 'org-budget')
            label = report_refresh_state('g', 'org-budget')['label']
            Scripted.mode = 'boom'
            clock['now'] = 1030.0
            second = get_cached_report('g', 'org-budget')
            delayed = report_refresh_state('g', 'org-budget')
            self.assertIs(second, first)
            self.assertTrue(delayed['delayed'])
            self.assertEqual(delayed['generation'], 1)
            self.assertEqual(delayed['label'], label)
            self.assertIn(REFRESH_DELAYED, str(game_page._last_update_span('g', 'org-budget')))
            Scripted.mode = 'ok'
            clock['now'] = 1090.0
            third = get_cached_report('g', 'org-budget')
        self.assertIsNot(third, first)
        self.assertEqual(report_refresh_state('g', 'org-budget')['generation'], 2)
        self.assertFalse(report_refresh_state('g', 'org-budget')['delayed'])
        self.assertNotIn(REFRESH_DELAYED, str(game_page._last_update_span('g', 'org-budget')))

    def test_auth_failure_drops_the_snapshot(self):
        clock, monotonic = _clock()

        class Scripted:
            mode = 'ok'

            def __init__(self, game_id, organization_id=None):
                if Scripted.mode == 'auth':
                    raise SynergyAuthError('401')
                self.game_id = game_id

        with patch('synergy_reporter.post_game_report.PostGameReport', Scripted), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='IN_PROGRESS'), \
                patch('synergy_inbounder.runtime_cache.wall_now', side_effect=monotonic):
            get_cached_report('g', 'org-auth')
            Scripted.mode = 'auth'
            clock['now'] = 1030.0
            with self.assertRaises(SynergyAuthError):
                get_cached_report('g', 'org-auth')
        self.assertIsNone(report_refresh_state('g', 'org-auth')['label'])

    def test_a_first_failure_does_not_store_a_snapshot(self):
        class Boom:
            def __init__(self, game_id, organization_id=None):
                raise SynergyApiError('down')

        with patch('synergy_reporter.post_game_report.PostGameReport', Boom), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='IN_PROGRESS'):
            with self.assertRaises(SynergyApiError):
                get_cached_report('missing', 'org-cold')
        self.assertIsNone(report_refresh_state('missing', 'org-cold')['label'])

    def test_siblings_build_once_and_share_the_failure(self):
        builds = []
        lock = threading.Lock()

        class Boom:
            def __init__(self, game_id, organization_id=None):
                time.sleep(0.05)
                with lock:
                    builds.append(game_id)
                raise SynergyApiError('down')

        errors = []

        def run():
            try:
                get_cached_report('same', 'org-sib')
            except SynergyApiError:
                errors.append(1)

        with patch('synergy_reporter.post_game_report.PostGameReport', Boom), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='IN_PROGRESS'):
            threads = [threading.Thread(target=run) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(builds, ['same'])
        self.assertEqual(len(errors), 8)

    def test_a_failed_build_drops_partial_live_http_cache(self):
        seen = []

        class Boom:
            def __init__(self, game_id, organization_id=None):
                raise SynergyApiError('down')

        with patch('synergy_inbounder.communicator.drop_cached_live_urls', side_effect=seen.append), \
                patch('synergy_reporter.post_game_report.PostGameReport', Boom), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='IN_PROGRESS'):
            with self.assertRaises(SynergyApiError):
                get_cached_report('gid-9', 'org-drop')
        self.assertEqual(seen, ['gid-9'])

    def test_stats_failure_keeps_starters_and_the_box_stamp(self):
        import app  # noqa: F401
        from pages import game as game_page

        clock, monotonic = _clock()

        class Scripted:
            mode = 'ok'

            def __init__(self, game_id, organization_id=None):
                self.stats_failed = Scripted.mode == 'stats'
                self.starter_dict = {} if self.stats_failed else {'home': ['p1']}
                self.playbyplay_df = pd.DataFrame()

        with patch('synergy_reporter.post_game_report.PostGameReport', Scripted), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='IN_PROGRESS'), \
                patch('synergy_inbounder.runtime_cache.wall_now', side_effect=monotonic):
            get_cached_report('g', 'org-stats')
            first = report_refresh_state('g', 'org-stats')
            Scripted.mode = 'stats'
            clock['now'] = 1030.0
            second = get_cached_report('g', 'org-stats')
        self.assertEqual(second.starter_dict, {'home': ['p1']})
        state = report_refresh_state('g', 'org-stats')
        self.assertTrue(state['stats_delayed'])
        self.assertFalse(state['delayed'])
        self.assertEqual(state['stats_label'], first['label'])
        self.assertEqual(state['generation'], 2)
        box_line = str(game_page._last_update_span('g', 'org-stats', box=True))
        pbp_line = str(game_page._last_update_span('g', 'org-stats'))
        self.assertIn(REFRESH_DELAYED, box_line)
        self.assertIn(first['label'], box_line)
        self.assertNotIn(REFRESH_DELAYED, pbp_line)

    def test_leaving_live_builds_an_official_report_immediately(self):
        clock, monotonic = _clock()
        phase = {'status': 'IN_PROGRESS'}
        built = []

        class Scripted:
            def __init__(self, game_id, organization_id=None):
                built.append(phase['status'])
                self.stats_failed = False
                self.starter_dict = {}
                self.playbyplay_df = pd.DataFrame()

        def lookup(game_id, organization_id=None):
            return phase['status']

        with patch('synergy_reporter.post_game_report.PostGameReport', Scripted), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', side_effect=lookup), \
                patch('synergy_inbounder.runtime_cache.wall_now', side_effect=monotonic):
            get_cached_report('g', 'org-finish')
            phase['status'] = 'FINISHED'
            clock['now'] = 1001.0
            get_cached_report('g', 'org-finish')
        self.assertEqual(built, ['IN_PROGRESS', 'FINISHED'])
        state = report_refresh_state('g', 'org-finish')
        self.assertEqual(state['generation'], 2)
        self.assertFalse(state['delayed'])
        self.assertFalse(state['stats_delayed'])

    def test_a_failed_official_build_keeps_the_live_snapshot(self):
        clock, monotonic = _clock()
        phase = {'status': 'IN_PROGRESS'}

        class Scripted:
            def __init__(self, game_id, organization_id=None):
                if phase['status'] != 'IN_PROGRESS':
                    raise SynergyApiError('official')
                self.stats_failed = False
                self.starter_dict = {'home': ['p1']}
                self.playbyplay_df = pd.DataFrame()

        with patch('synergy_reporter.post_game_report.PostGameReport', Scripted), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', side_effect=lambda *_a, **_k: phase['status']), \
                patch('synergy_inbounder.runtime_cache.wall_now', side_effect=monotonic):
            first = get_cached_report('g', 'org-official-fail')
            phase['status'] = 'FINISHED'
            clock['now'] = 1001.0
            with self.assertRaises(SynergyApiError):
                get_cached_report('g', 'org-official-fail')
        state = report_refresh_state('g', 'org-official-fail')
        self.assertEqual(state['generation'], 1)
        self.assertTrue(state['delayed'])
        self.assertEqual(first.starter_dict, {'home': ['p1']})

    def test_a_delayed_snapshot_paints_once_and_generation_zero_does_not_stick(self):
        from synergy_inbounder.runtime_cache import (
            applied_generation,
            note_applied,
            report_generation,
            take_delay_paint,
        )

        clock, monotonic = _clock()

        class Scripted:
            mode = 'ok'

            def __init__(self, game_id, organization_id=None):
                if Scripted.mode == 'boom':
                    raise SynergyApiError('500')
                self.game_id = game_id

        with patch('synergy_reporter.post_game_report.PostGameReport', Scripted), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='IN_PROGRESS'), \
                patch('synergy_inbounder.runtime_cache.wall_now', side_effect=monotonic):
            get_cached_report('g', 'org-paint')
            Scripted.mode = 'boom'
            clock['now'] = 1030.0
            get_cached_report('g', 'org-paint')
        self.assertEqual(report_generation('g', 'org-paint'), 1)
        self.assertTrue(take_delay_paint('g', 'org-paint', 'pbp'))
        self.assertFalse(take_delay_paint('g', 'org-paint', 'pbp'))
        self.assertTrue(take_delay_paint('g', 'org-paint', 'bs'))
        note_applied('g', 'org-paint', 'pbp', 0)
        self.assertEqual(applied_generation('g', 'org-paint', 'pbp'), 0)
        note_applied('g', 'org-paint', 'pbp', 1)
        self.assertEqual(applied_generation('g', 'org-paint', 'pbp'), 1)

    def test_a_warm_budget_block_keeps_the_snapshot_without_delay(self):
        clock, monotonic = _clock()

        class Scripted:
            mode = 'ok'

            def __init__(self, game_id, organization_id=None):
                if Scripted.mode == 'block':
                    raise LiveBudgetExhaustedError('Live budget exhausted for x')
                self.game_id = game_id

        with patch('synergy_reporter.post_game_report.PostGameReport', Scripted), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='IN_PROGRESS'), \
                patch('synergy_inbounder.runtime_cache.wall_now', side_effect=monotonic), \
                patch('synergy_inbounder.logs.build.exception') as logged:
            first = get_cached_report('g', 'org-block')
            Scripted.mode = 'block'
            clock['now'] = 1030.0
            with self.assertLogs('synergy.live.budget', level='INFO') as budget_logs:
                second = get_cached_report('g', 'org-block')
        self.assertIs(second, first)
        self.assertFalse(report_refresh_state('g', 'org-block')['delayed'])
        logged.assert_not_called()
        self.assertTrue(any(line.startswith('INFO:') for line in budget_logs.output))

    def test_a_cold_budget_block_settles_the_future_with_wait(self):
        import concurrent.futures

        from synergy_inbounder import runtime_cache

        class Scripted:
            def __init__(self, game_id, organization_id=None):
                raise LiveBudgetExhaustedError('Live budget exhausted for x')

        org = 'org-cold-block'
        key = runtime_cache._report_key('g', org)
        fut = concurrent.futures.Future()
        with patch('synergy_reporter.post_game_report.PostGameReport', Scripted):
            with self.assertRaises(LiveBudgetWait):
                runtime_cache._build_report(key, 'g', org, 0, live=True, future=fut)
        self.assertIsInstance(fut.exception(), LiveBudgetWait)

    def test_a_non_live_budget_block_uses_the_generic_path(self):
        import concurrent.futures

        from synergy_inbounder import runtime_cache

        class Scripted:
            def __init__(self, game_id, organization_id=None):
                raise LiveBudgetExhaustedError('Live budget exhausted for x')

        org = 'org-official-block'
        key = runtime_cache._report_key('g', org)
        fut = concurrent.futures.Future()
        with patch('synergy_reporter.post_game_report.PostGameReport', Scripted):
            with self.assertRaises(LiveBudgetExhaustedError) as caught:
                runtime_cache._build_report(key, 'g', org, 0, live=False, future=fut)
        self.assertNotIsInstance(caught.exception, LiveBudgetWait)


class SeasonMetaTests(unittest.TestCase):
    def setUp(self):
        clear_runtime_caches()

    def tearDown(self):
        clear_runtime_caches()

    def test_a_failed_refresh_keeps_the_previous_season_and_the_stamp(self):
        clock, monotonic = _clock()

        def boom():
            raise RuntimeError('down')

        with patch('inbound.cache.catalog_cache.wall_now', side_effect=monotonic):
            self.assertEqual(get_cached_season_df('org-s', 'season', lambda: 'v1'), 'v1')
            label = season_refresh_state('org-s', 'season')['label']
            clock['now'] = 1031.0
            self.assertEqual(get_cached_season_df('org-s', 'season', boom), 'v1')
        state = season_refresh_state('org-s', 'season')
        self.assertEqual(state['label'], label)
        self.assertTrue(state['delayed'])

    def test_auth_failure_does_not_serve_a_stale_season(self):
        clock, monotonic = _clock()

        def boom():
            raise SynergyAuthError('401')

        with patch('inbound.cache.catalog_cache.wall_now', side_effect=monotonic):
            get_cached_season_df('org-s', 'season', lambda: 'v1')
            clock['now'] = 1031.0
            with self.assertRaises(SynergyAuthError):
                get_cached_season_df('org-s', 'season', boom)
        state = season_refresh_state('org-s', 'season')
        self.assertFalse(state['delayed'])
        self.assertTrue(state['label'])

    def test_id_table_failure_marks_delay_without_replacing_the_table(self):
        clock, monotonic = _clock()

        def boom():
            raise RuntimeError('down')

        with patch('inbound.cache.catalog_cache.wall_now', side_effect=monotonic):
            self.assertEqual(get_cached_id_table('org-id', lambda: {'p': 'A'}), {'p': 'A'})
            clock['now'] = 1000.0 + (2 * 60 * 60) + 1
            self.assertEqual(get_cached_id_table('org-id', boom), {'p': 'A'})
        self.assertTrue(id_refresh_state('org-id')['delayed'])


class HomeDelayTests(unittest.TestCase):
    def setUp(self):
        clear_runtime_caches()

    def tearDown(self):
        clear_runtime_caches()

    def _page(self, n_intervals, df_side_effect=None, df_value=None):
        import app  # noqa: F401
        from pages import home as home_page

        scope = {'league': 'PLG', 'season_id': SYNERGY_SEASON_ID}
        filters = {'show': 'upcoming', 'league': 'PLG', 'seasons': {'PLG': SYNERGY_SEASON_ID}}
        kwargs = {}
        if df_side_effect is not None:
            kwargs['side_effect'] = df_side_effect
        else:
            kwargs['return_value'] = pd.DataFrame() if df_value is None else df_value
        with patch.object(home_page, 'df_data', **kwargs):
            return home_page.load_home_game_list(n_intervals, scope, filters)

    def test_stale_season_renders_the_old_stamp_and_the_delay_line(self):
        clock, monotonic = _clock()
        with patch('inbound.cache.catalog_cache.wall_now', side_effect=monotonic):
            get_cached_season_df(SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID, lambda: 'rows')
            label = season_refresh_state(SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID)['label']
            clock['now'] = 1031.0

            def boom():
                raise RuntimeError('down')

            get_cached_season_df(SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID, boom)
        page, _store, _disabled = self._page(1)
        text = str(page)
        self.assertIn(label, text)
        self.assertIn(REFRESH_DELAYED, text)
        self.assertNotIn('Last Update: —', text)

    def test_only_a_stale_id_table_still_shows_the_delay_line(self):
        clock, monotonic = _clock()

        def boom():
            raise RuntimeError('down')

        with patch('inbound.cache.catalog_cache.wall_now', side_effect=monotonic):
            get_cached_season_df(SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID, lambda: 'rows')
            get_cached_id_table(SYNERGY_ORGANIZATION_ID, lambda: {'p': 'A'})
            clock['now'] = 1000.0 + (2 * 60 * 60) + 1
            get_cached_id_table(SYNERGY_ORGANIZATION_ID, boom)
        self.assertFalse(season_refresh_state(SYNERGY_ORGANIZATION_ID, SYNERGY_SEASON_ID)['delayed'])
        page, _store, _disabled = self._page(1)
        self.assertIn(REFRESH_DELAYED, str(page))

    def test_auth_on_a_later_tick_is_the_red_alert(self):
        page, _store, disabled = self._page(2, df_side_effect=SynergyAuthError('401'))
        self.assertFalse(disabled)
        text = str(page)
        self.assertIn(ERROR_HOME, text)
        self.assertIn('Last Update: —', text)
        self.assertNotIn(REFRESH_DELAYED, text)

    def test_a_later_tick_with_no_snapshot_leaves_the_page(self):
        from dash import no_update
        page, store, disabled = self._page(3, df_side_effect=RuntimeError('down'))
        self.assertIs(page, no_update)
        self.assertIs(store, no_update)
        self.assertIs(disabled, no_update)


class GameFailureSurfaceTests(unittest.TestCase):
    def test_auth_clears_match_info_and_other_failures_keep_it(self):
        import app  # noqa: F401
        from pages import game as game_page
        from synergy_inbounder.parser import Parser

        previous = json.dumps({
            'status': 'IN_PROGRESS',
            'home_team': 'Home',
            'away_team': 'Away',
        })
        with patch.object(Parser, 'find_game_row', side_effect=SynergyAuthError('401')):
            auth = game_page.update_match_info_store(1, 'g1', 'plg', previous)
        self.assertEqual(json.loads(auth)['_ui'], 'error')
        self.assertFalse(game_page.set_interval_disabled(auth))

        with patch.object(Parser, 'find_game_row', side_effect=RuntimeError('down')):
            kept = game_page.update_match_info_store(1, 'g1', 'plg', previous)
        self.assertIn('IN_PROGRESS', kept)
        self.assertFalse(game_page.set_interval_disabled(kept))

    def test_an_error_store_keeps_the_interval_armed(self):
        import app  # noqa: F401
        from pages import game as game_page
        self.assertFalse(game_page.set_interval_disabled(json.dumps({'_ui': 'error'})))


class LiveHttpBudgetTests(unittest.TestCase):
    def setUp(self):
        clear_runtime_caches()
        Communicator.reset_token_state()

    def tearDown(self):
        clear_runtime_caches()
        Communicator.reset_token_state()

    def _token(self):
        return patch.object(
            Communicator,
            'post_synergy_for_token',
            return_value=FakeResponse(200, {'data': {'token': 'abc', 'expiresIn': 3600}}),
        )

    def test_a_full_live_route_does_not_send_the_5xx_retry(self):
        from inbound.cache.wall_clock import wall_now
        now = wall_now()
        self.assertTrue(BUDGET.try_spend('org-http', 'pbp', now))
        calls = []

        def get(url, params=None, headers=None, **kwargs):
            calls.append(url)
            return FakeResponse(500)

        with self._token(), patch.object(Communicator, 'get', side_effect=get):
            response = Communicator.get_synergy(LIVE_PBP, organization_id='org-http')
        self.assertEqual(len(calls), 1)
        self.assertEqual(response.status_code, 500)

    def test_an_open_live_route_does_not_retry_a_5xx(self):
        calls = {'n': 0}

        def get(url, params=None, headers=None, **kwargs):
            calls['n'] += 1
            return FakeResponse(500 if calls['n'] == 1 else 200)

        with self._token(), patch.object(Communicator, 'get', side_effect=get):
            response = Communicator.get_synergy(LIVE_PBP, organization_id='org-retry')
        self.assertEqual(calls['n'], 1)
        self.assertEqual(response.status_code, 500)

    def test_a_non_live_5xx_retries_once(self):
        calls = {'n': 0}

        def get(url, params=None, headers=None, **kwargs):
            calls['n'] += 1
            return FakeResponse(500 if calls['n'] == 1 else 200)

        with self._token(), patch.object(Communicator, 'get', side_effect=get):
            response = Communicator.get_synergy(OFFICIAL_PBP, organization_id='org-official')
        self.assertEqual(calls['n'], 2)
        self.assertEqual(response.status_code, 200)

    def test_a_budget_wait_is_logged_once_per_stretch(self):
        from synergy_inbounder.runtime_cache import _clear_budget_wait

        with patch.object(BUDGET, 'acquire', return_value='fail'), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='IN_PROGRESS'), \
                self.assertLogs('synergy.live.budget', level='INFO') as first:
            with self.assertRaises(LiveBudgetWait):
                get_cached_report('g', 'org-wait')
            with self.assertRaises(LiveBudgetWait):
                get_cached_report('g', 'org-wait')
        self.assertEqual(len(first.output), 1)
        _clear_budget_wait('org-wait', 'g')
        with patch.object(BUDGET, 'acquire', return_value='fail'), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='IN_PROGRESS'), \
                self.assertLogs('synergy.live.budget', level='INFO') as second:
            with self.assertRaises(LiveBudgetWait):
                get_cached_report('g', 'org-wait')
        self.assertEqual(len(second.output), 1)

    def test_429_pauses_that_organization(self):
        def get(url, params=None, headers=None, **kwargs):
            response = FakeResponse(429)
            response.headers = {'Retry-After': '12'}
            return response

        with self._token(), patch.object(Communicator, 'get', side_effect=get), \
                patch('synergy_inbounder.live_budget.wall_now', return_value=5000.0):
            Communicator.get_synergy(LIVE_PBP, organization_id='org-429')
            action = BUDGET.acquire('org-429', 'g', True, 30, 5000.0)
        self.assertEqual(action, 'delay')

    def test_a_cache_hit_does_not_spend_the_budget(self):
        def get(url, params=None, headers=None, **kwargs):
            response = FakeResponse(200)
            response.from_cache = True
            return response

        with self._token(), patch.object(Communicator, 'get', side_effect=get):
            for _ in range(3):
                Communicator.get_synergy(LIVE_PBP, organization_id='org-hit')

    def test_a_held_bundle_is_not_counted_twice(self):
        from inbound.cache.wall_clock import wall_now
        now = wall_now()
        self.assertEqual(BUDGET.acquire('org-hold', 'g', False, 30, now), 'fetch')
        self.assertTrue(BUDGET.try_spend('org-hold', 'pbp', now))
        calls = []

        def get(url, params=None, headers=None, **kwargs):
            calls.append(url)
            return FakeResponse(200)

        with self._token(), patch.object(Communicator, 'get', side_effect=get):
            Communicator.get_synergy(LIVE_PBP, organization_id='org-hold')
            BUDGET.release('org-hold')
            with self.assertRaises(SynergyApiError):
                Communicator.get_synergy(LIVE_PBP, organization_id='org-hold')
        self.assertEqual(len(calls), 1)

    def test_season_list_uses_the_short_http_cache(self):
        seen = []

        def get(url, params=None, headers=None, **kwargs):
            seen.append(kwargs.get('cached', True))
            return FakeResponse(200, {'data': []})

        with self._token(), patch.object(Communicator, 'get', side_effect=get):
            Communicator.get_season_game_list('org', 'season')
        self.assertEqual(seen, [True])

    def test_drop_cached_live_urls_keeps_other_fixtures_and_official_urls(self):
        class FakeCache:
            def __init__(self):
                self.deleted = None

            def urls(self):
                return [
                    'https://x/fixtures/game-1/playbyplay/live',
                    'https://x/fixtures/game-10/playbyplay/live',
                    'https://x/fixtures/game-1/playbyplay',
                    'https://x/fixtures/game-1/roster',
                ]

            def delete(self, urls=None, **kwargs):
                self.deleted = list(urls or [])

        cache = FakeCache()
        with patch('synergy_inbounder.communicator.requests_cache.get_cache', return_value=cache):
            drop_cached_live_urls('game-1')
        self.assertEqual(cache.deleted, ['https://x/fixtures/game-1/playbyplay/live'])

    def test_live_page_two_spends_a_pbp_slot(self):
        from inbound.cache.wall_clock import wall_now
        now = wall_now()
        self.assertEqual(BUDGET.acquire('o2', 'g', False, 30, now), 'fetch')
        calls = []

        def get(url, params=None, headers=None, **kwargs):
            calls.append((url, params))
            if len(calls) == 1:
                return FakeResponse(200, {
                    'data': [{'sequence': 1}],
                    'links': {'next': 'https://example.test/o/o2/fixtures/g/playbyplay/live?offset=1'},
                })
            return FakeResponse(200, {'data': [{'sequence': 2}]})

        with self._token(), patch.object(Communicator, 'get', side_effect=get):
            Communicator.get_game_play_by_play_synergy('o2', 'g', live=True)
        BUDGET.release('o2')
        self.assertEqual(len(calls), 2)
        self.assertEqual(BUDGET.route_count('o2', 'pbp'), 2)
        self.assertEqual(BUDGET._expected_pbp_pages['o2']['g'], 2)

    def test_a_blocked_page_two_raises_budget_exhausted(self):
        from inbound.cache.wall_clock import wall_now
        now = wall_now()
        org = 'o2b'
        self.assertEqual(BUDGET.acquire(org, 'g', False, 30, now), 'fetch')
        self.assertTrue(BUDGET.try_spend(org, 'pbp', now))
        calls = []

        def get(url, params=None, headers=None, **kwargs):
            calls.append(url)
            return FakeResponse(200, {
                'data': [{'sequence': 1}],
                'links': {'next': 'https://example.test/o/o2b/fixtures/g/playbyplay/live?offset=1'},
            })

        with self._token(), patch.object(Communicator, 'get', side_effect=get):
            with self.assertRaises(LiveBudgetExhaustedError) as caught:
                Communicator.get_game_play_by_play_synergy(org, 'g', live=True)
        self.assertEqual(caught.exception.page, 2)
        self.assertIn('budget', str(caught.exception).lower())
        self.assertEqual(len(calls), 1)
        self.assertEqual(BUDGET._expected_pbp_pages[org]['g'], 2)
        BUDGET.release(org)

    def test_a_cooldown_on_page_one_is_not_a_budget_block(self):
        org = 'o429'
        BUDGET.note_429(org, '30')
        calls = []

        def get(url, params=None, headers=None, **kwargs):
            calls.append(url)
            return FakeResponse(200, {'data': []})

        with self._token(), patch.object(Communicator, 'get', side_effect=get):
            with self.assertRaises(SynergyApiError) as caught:
                Communicator.get_game_play_by_play_synergy(org, 'g', live=True)
        self.assertNotIsInstance(caught.exception, LiveBudgetExhaustedError)
        message = str(caught.exception).lower()
        self.assertIn('budget', message)
        self.assertIn('429', message)
        self.assertEqual(calls, [])
        self.assertNotIn('g', BUDGET._expected_pbp_pages.get(org, {}))

    def test_more_than_two_live_pages_fails_visibly(self):
        from inbound.cache.wall_clock import wall_now
        now = wall_now()
        org = 'o3'
        self.assertEqual(BUDGET.acquire(org, 'g', False, 30, now), 'fetch')
        calls = []

        def get(url, params=None, headers=None, **kwargs):
            calls.append(url)
            return FakeResponse(200, {
                'data': [{'sequence': len(calls)}],
                'links': {'next': 'https://example.test/o/o3/fixtures/g/playbyplay/live?offset=1'},
            })

        with self._token(), patch.object(Communicator, 'get', side_effect=get):
            with self.assertRaises(SynergyApiError) as caught:
                Communicator.get_game_play_by_play_synergy(org, 'g', live=True)
        self.assertNotIsInstance(caught.exception, LiveBudgetExhaustedError)
        self.assertEqual(len(calls), 2)
        BUDGET.release(org)

    def test_a_live_429_logs_rate_limit_headers(self):
        def get(url, params=None, headers=None, **kwargs):
            response = FakeResponse(429)
            response.headers = {
                'Retry-After': '25',
                'X-RateLimit-Limit': '2',
                'X-RateLimit-Remaining': '0',
            }
            return response

        with self._token(), patch.object(Communicator, 'get', side_effect=get), \
                self.assertLogs('synergy.live.budget', level='WARNING') as logged:
            Communicator.get_synergy(LIVE_PBP, organization_id='org-rate')
        text = '\n'.join(logged.output)
        self.assertIn('retry_after=25', text)
        self.assertIn('cooldown_s=25.0', text)
        self.assertIn('x-ratelimit-limit', text)


if __name__ == '__main__':
    unittest.main()


class LiveClockScopeTests(unittest.TestCase):
    def setUp(self):
        from synergy_inbounder import live_clock
        self.live_clock = live_clock
        live_clock.clear_live_clocks()

    def tearDown(self):
        self.live_clock.clear_live_clocks()

    def test_other_season_records_do_not_wipe_live_clocks(self):
        lc = self.live_clock
        lc.remember('b1vqz', 'live-1', '2Q 3:41')
        lc.remember('b1vqz', 'done-1', '4Q 0:10')
        past_season = [{'fixtureId': 'old-1', 'status': 'CONFIRMED'}]
        lc.forget_finished('b1vqz', past_season)
        self.assertEqual(lc.recall('b1vqz', 'live-1'), '2Q 3:41')
        lc.forget_finished('b1vqz', [
            {'fixtureId': 'live-1', 'status': 'IN_PROGRESS'},
            {'fixtureId': 'done-1', 'status': 'FINISHED'},
        ])
        self.assertEqual(lc.recall('b1vqz', 'live-1'), '2Q 3:41')
        self.assertIsNone(lc.recall('b1vqz', 'done-1'))

    def test_refresh_summaries_rotates_least_recently_attempted_first(self):
        from unittest.mock import patch as _patch
        from synergy_inbounder.communicator import Communicator, SynergyApiError
        lc = self.live_clock
        rows = [{'fixtureId': 'g1'}, {'fixtureId': 'g2'}, {'fixtureId': 'g3'}]
        calls = []

        def fake(org_id, fixture_id):
            calls.append(fixture_id)
            if len(calls) % 2 == 0:
                raise SynergyApiError('live budget full')
            return {}

        with _patch.object(Communicator, 'get_fixture_live_summary', side_effect=fake):
            lc.refresh_summaries('b1vqz', rows)
            lc.refresh_summaries('b1vqz', rows)
        self.assertEqual(calls, ['g1', 'g2', 'g2', 'g3'])

    def test_refresh_summaries_four_games_does_not_starve_budget_rejected_tail(self):
        from unittest.mock import patch as _patch
        from synergy_inbounder.communicator import Communicator, SynergyApiError
        lc = self.live_clock
        rows = [{'fixtureId': fid} for fid in ('g1', 'g2', 'g3', 'g4')]
        succeeded = []
        budget_left = {'n': 2}

        def fake(org_id, fixture_id):
            if budget_left['n'] <= 0:
                raise SynergyApiError('Live budget exhausted')
            budget_left['n'] -= 1
            succeeded.append(fixture_id)
            return {}

        with _patch.object(Communicator, 'get_fixture_live_summary', side_effect=fake):
            # Tick 1 (t=0): g1, g2 succeed; g3 hits budget
            lc.refresh_summaries('b1vqz', rows)
            # Tick 2 (t=35, window still full): g3 hits budget, should not advance past g1/g2
            lc.refresh_summaries('b1vqz', rows)
            # Tick 3 (t=70, window reopens): g3 and g4 must run before g1/g2
            budget_left['n'] = 2
            lc.refresh_summaries('b1vqz', rows)
        self.assertEqual(succeeded, ['g1', 'g2', 'g3', 'g4'])

    def test_unplayed_cached_report_does_not_block_live_transition(self):
        from unittest.mock import patch as _patch
        from synergy_inbounder.runtime_cache import clear_runtime_caches, get_cached_report

        clear_runtime_caches()
        builds = []

        class DummyReport:
            def __init__(self, game_id, organization_id=None):
                builds.append((game_id, status_box['status']))

        status_box = {'status': 'SCHEDULED'}
        try:
            with _patch('synergy_reporter.post_game_report.PostGameReport', DummyReport), \
                    _patch('synergy_inbounder.runtime_cache.lookup_game_status', side_effect=lambda *a, **k: status_box['status']):
                get_cached_report('sched-1', 'org-sched')
                status_box['status'] = 'IN_PROGRESS'
                get_cached_report('sched-1', 'org-sched')
            self.assertEqual(builds, [('sched-1', 'SCHEDULED'), ('sched-1', 'IN_PROGRESS')])
        finally:
            clear_runtime_caches()
