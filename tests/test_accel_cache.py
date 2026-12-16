import json
import threading
import time
import unittest
from unittest.mock import patch

import pandas as pd

from synergy_inbounder.communicator import Communicator, SynergyApiError, payload_from_response
from synergy_inbounder.settings import MissingSynergyCredentials, get_synergy_credentials
from synergy_inbounder.runtime_cache import (
    clear_runtime_caches,
    get_cached_report,
    is_finished_status,
    latest_finished_fixture_ids,
    prefetch_latest_games,
)


class FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


class TokenTests(unittest.TestCase):
    def setUp(self):
        Communicator.reset_token_state()

    def test_fetches_token_before_first_get(self):
        posts = []

        def post():
            posts.append(1)
            return FakeResponse(200, {'data': {'token': 'abc'}})

        def get(url, params=None, headers=None, **kwargs):
            self.assertEqual(kwargs['auth'].token, 'abc')
            return FakeResponse(200)

        with patch.object(Communicator, 'post_synergy_for_token', side_effect=post), \
                patch.object(Communicator, 'get', side_effect=get):
            Communicator.get_synergy('https://example.test/stats')

        self.assertEqual(len(posts), 1)

    def test_concurrent_first_calls_refresh_once(self):
        posts = []
        lock = threading.Lock()

        def post():
            time.sleep(0.05)
            with lock:
                posts.append(1)
            return FakeResponse(200, {'data': {'token': 'abc'}})

        def get(url, params=None, headers=None, **kwargs):
            return FakeResponse(200)

        with patch.object(Communicator, 'post_synergy_for_token', side_effect=post), \
                patch.object(Communicator, 'get', side_effect=get):
            threads = [
                threading.Thread(target=lambda: Communicator.get_synergy('https://example.test/stats'))
                for _ in range(8)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        self.assertEqual(len(posts), 1)

    def test_concurrent_403_refresh_once(self):
        posts = []
        lock = threading.Lock()
        seed_done = threading.Event()

        def post():
            time.sleep(0.05)
            with lock:
                posts.append(1)
                token = 'seed' if len(posts) == 1 else 'refreshed'
            return FakeResponse(200, {'data': {'token': token}})

        def get(url, params=None, headers=None, **kwargs):
            if seed_done.is_set() and kwargs['auth'].token == 'seed':
                return FakeResponse(403)
            return FakeResponse(200)

        with patch.object(Communicator, 'post_synergy_for_token', side_effect=post), \
                patch.object(Communicator, 'get', side_effect=get):
            Communicator.get_synergy('https://example.test/warmup')
            self.assertEqual(len(posts), 1)
            seed_done.set()

            threads = [
                threading.Thread(target=lambda: Communicator.get_synergy('https://example.test/stats'))
                for _ in range(8)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        self.assertEqual(len(posts), 2)

    def test_refreshes_after_expires_in(self):
        posts = []
        clock = {'now': 1000.0}

        def post():
            posts.append(1)
            return FakeResponse(200, {'data': {'token': 't{0}'.format(len(posts)), 'expiresIn': 120}})

        def get(url, params=None, headers=None, **kwargs):
            return FakeResponse(200)

        with patch.object(Communicator, 'post_synergy_for_token', side_effect=post), \
                patch.object(Communicator, 'get', side_effect=get), \
                patch('synergy_inbounder.communicator.wall_now', side_effect=lambda: clock['now']):
            Communicator.get_synergy('https://example.test/stats')
            self.assertEqual(len(posts), 1)
            clock['now'] = 1070.0
            Communicator.get_synergy('https://example.test/stats')

        self.assertEqual(len(posts), 2)

    def test_missing_credentials_fail_before_http(self):
        posts = []

        def post(*args, **kwargs):
            posts.append(1)
            return FakeResponse(200, {'data': {'token': 'abc'}})

        with patch.dict('os.environ', {
            'SYNERGY_PLG_CREDENTIAL_ID': '',
            'SYNERGY_PLG_CREDENTIAL_SECRET': '',
            'SYNERGY_EASL_CREDENTIAL_ID': 'easl-id',
            'SYNERGY_EASL_CREDENTIAL_SECRET': 'easl-secret',
        }):
            with patch('synergy_inbounder.communicator.requests.post', side_effect=post):
                with self.assertRaises(MissingSynergyCredentials):
                    Communicator.post_synergy_for_token()
                with self.assertRaises(MissingSynergyCredentials):
                    get_synergy_credentials()
        self.assertEqual(posts, [])

    def test_each_organization_keeps_its_own_bearer(self):
        from synergy_inbounder.settings import (
            SYNERGY_EASL_ORGANIZATION_ID,
            SYNERGY_ORGANIZATION_ID,
        )
        import synergy_inbounder.communicator as communicator

        def post():
            org = communicator._active_org
            token = 'plg-token' if org == SYNERGY_ORGANIZATION_ID else 'easl-token'
            return FakeResponse(200, {'data': {'token': token, 'expiresIn': 3600}})

        seen = []

        def get(url, params=None, headers=None, **kwargs):
            seen.append(kwargs['auth'].token)
            return FakeResponse(200)

        with patch.object(Communicator, 'post_synergy_for_token', side_effect=post), \
                patch.object(Communicator, 'get', side_effect=get):
            Communicator.get_synergy(
                'https://example.test/a', organization_id=SYNERGY_ORGANIZATION_ID,
            )
            Communicator.get_synergy(
                'https://example.test/b', organization_id=SYNERGY_EASL_ORGANIZATION_ID,
            )
            Communicator.get_synergy(
                'https://example.test/c', organization_id=SYNERGY_ORGANIZATION_ID,
            )

        self.assertEqual(seen, ['plg-token', 'easl-token', 'plg-token'])

    def test_token_post_uses_that_organizations_credentials(self):
        from synergy_inbounder.settings import (
            SYNERGY_EASL_ORGANIZATION_ID,
            SYNERGY_ORGANIZATION_ID,
        )

        bodies = []

        def post(url, json=None, **kwargs):
            bodies.append(json)
            org = json['organization']['id'][0]
            token = 'plg-token' if org == SYNERGY_ORGANIZATION_ID else 'easl-token'
            return FakeResponse(200, {'data': {'token': token, 'expiresIn': 3600}})

        def get(url, params=None, headers=None, **kwargs):
            return FakeResponse(200)

        with patch.dict('os.environ', {
            'SYNERGY_PLG_CREDENTIAL_ID': 'plg-id',
            'SYNERGY_PLG_CREDENTIAL_SECRET': 'plg-secret',
            'SYNERGY_EASL_CREDENTIAL_ID': 'easl-id',
            'SYNERGY_EASL_CREDENTIAL_SECRET': 'easl-secret',
        }):
            with patch('synergy_inbounder.communicator.requests.post', side_effect=post), \
                    patch.object(Communicator, 'get', side_effect=get):
                Communicator.get_synergy(
                    'https://example.test/a', organization_id=SYNERGY_ORGANIZATION_ID,
                )
                Communicator.get_synergy(
                    'https://example.test/b', organization_id=SYNERGY_EASL_ORGANIZATION_ID,
                )

        self.assertEqual(bodies[0]['credentialId'], 'plg-id')
        self.assertEqual(bodies[0]['credentialSecret'], 'plg-secret')
        self.assertEqual(bodies[0]['organization']['id'], [SYNERGY_ORGANIZATION_ID])
        self.assertEqual(bodies[1]['credentialId'], 'easl-id')
        self.assertEqual(bodies[1]['credentialSecret'], 'easl-secret')
        self.assertEqual(bodies[1]['organization']['id'], [SYNERGY_EASL_ORGANIZATION_ID])

    def test_401_refreshes_token(self):
        posts = []

        def post():
            posts.append(1)
            return FakeResponse(200, {'data': {'token': 'tok-{0}'.format(len(posts)), 'expiresIn': 3600}})

        calls = {'n': 0}

        def get(url, params=None, headers=None, **kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                return FakeResponse(401)
            return FakeResponse(200)

        with patch.object(Communicator, 'post_synergy_for_token', side_effect=post), \
                patch.object(Communicator, 'get', side_effect=get):
            Communicator.get_synergy('https://example.test/stats')

        self.assertEqual(len(posts), 2)

    def test_http_calls_pass_explicit_timeouts_and_org_locks_are_independent(self):
        from synergy_inbounder.communicator import (
            LIVE_HTTP_TIMEOUT,
            OFFICIAL_HTTP_TIMEOUT,
            TOKEN_HTTP_TIMEOUT,
            _token_lock_for,
        )
        from synergy_inbounder.settings import (
            SYNERGY_EASL_ORGANIZATION_ID,
            SYNERGY_ORGANIZATION_ID,
        )

        self.assertIsNot(
            _token_lock_for(SYNERGY_ORGANIZATION_ID),
            _token_lock_for(SYNERGY_EASL_ORGANIZATION_ID),
        )
        post_timeouts = []
        get_timeouts = []

        def fake_post(url, json=None, **kwargs):
            post_timeouts.append(kwargs.get('timeout'))
            return FakeResponse(200, {'data': {'token': 'tok', 'expiresIn': 3600}})

        def fake_get(url, params=None, **kwargs):
            get_timeouts.append((url, kwargs.get('timeout')))
            return FakeResponse(200, {'data': []})

        with patch.dict('os.environ', {
            'SYNERGY_PLG_CREDENTIAL_ID': 'plg-id',
            'SYNERGY_PLG_CREDENTIAL_SECRET': 'plg-secret',
        }), patch('synergy_inbounder.communicator.requests.post', side_effect=fake_post), \
                patch('synergy_inbounder.communicator.requests.get', side_effect=fake_get):
            Communicator.get_synergy('https://example.test/o/org/fixtures/g/playbyplay')
            Communicator.get_synergy('https://example.test/o/org/fixtures/g/playbyplay/live', cached=False)

        self.assertEqual(post_timeouts, [TOKEN_HTTP_TIMEOUT])
        self.assertEqual(get_timeouts[0][1], OFFICIAL_HTTP_TIMEOUT)
        self.assertEqual(get_timeouts[1][1], LIVE_HTTP_TIMEOUT)

    def test_token_endpoint_401_raises_synergy_auth_error(self):
        from synergy_inbounder.communicator import SynergyAuthError

        with patch.object(Communicator, 'post_synergy_for_token', return_value=FakeResponse(401, {})):
            with self.assertRaises(SynergyAuthError):
                Communicator.get_synergy('https://example.test/stats')


class LiveRouteTests(unittest.TestCase):
    def setUp(self):
        Communicator.reset_token_state()

    def test_finished_games_use_official_not_live_urls(self):
        seen = []

        def get(url, params=None, headers=None, **kwargs):
            seen.append(url)
            return FakeResponse(200, {'data': []})

        with patch.object(Communicator, 'post_synergy_for_token',
                          return_value=FakeResponse(200, {'data': {'token': 'abc', 'expiresIn': 3600}})), \
                patch.object(Communicator, 'get', side_effect=get):
            Communicator.get_game_play_by_play_synergy('org', 'game', live=False)
            Communicator.get_game_team_stats_synergy('org', 'game', live=False)
            Communicator.get_game_team_stats_periods_synergy('org', 'game', live=False)
            Communicator.get_game_player_stats_synergy('org', 'game', live=False)

        self.assertTrue(any(url.endswith('/playbyplay') for url in seen))
        self.assertFalse(any('/playbyplay/live' in url for url in seen))
        self.assertFalse(any(url.endswith('/live') for url in seen))

    def test_live_games_keep_live_urls(self):
        seen = []

        def get(url, params=None, headers=None, **kwargs):
            seen.append(url)
            return FakeResponse(200, {'data': []})

        with patch.object(Communicator, 'post_synergy_for_token',
                          return_value=FakeResponse(200, {'data': {'token': 'abc', 'expiresIn': 3600}})), \
                patch.object(Communicator, 'get', side_effect=get):
            Communicator.get_game_play_by_play_synergy('org', 'game', live=True)

        self.assertTrue(any(url.endswith('/playbyplay/live') for url in seen))

    def test_person_period_request_sends_limit_without_is_player(self):
        seen = []

        def get(url, params=None, headers=None, **kwargs):
            seen.append((url, params))
            return FakeResponse(200, {'data': []})

        with patch.object(Communicator, 'post_synergy_for_token',
                          return_value=FakeResponse(200, {'data': {'token': 'abc', 'expiresIn': 3600}})), \
                patch.object(Communicator, 'get', side_effect=get):
            Communicator.get_game_player_stats_periods_synergy('org', 'game', live=False)
            Communicator.get_game_player_stats_periods_synergy('org', 'game', live=True)
            Communicator.get_game_player_stats_synergy('org', 'game', live=False)

        self.assertTrue(seen[0][0].endswith('/periods'))
        self.assertEqual(seen[0][1], {'limit': 1000})
        self.assertTrue(seen[1][0].endswith('/periods/live'))
        self.assertEqual(seen[1][1], {'limit': 1000})
        self.assertEqual(seen[2][1], {'limit': 1000, 'isPlayer': 'true'})


class RosterMergeTests(unittest.TestCase):
    def test_fixture_bib_wins_over_stats_shirt(self):
        from synergy_inbounder.parser import Parser
        fixture = {'data': [{
            'personId': 'p1',
            'entityId': 'home',
            'starter': True,
            'bib': '10',
        }]}
        stats = {'data': [{
            'personId': 'p1',
            'entityId': 'home',
            'starter': False,
            'participated': True,
            'shirtNumber': '99',
        }]}
        merged = Parser._merge_roster(
            Parser._roster_from_fixture_json(fixture),
            Parser._roster_from_json(stats),
        )
        self.assertEqual(merged[0]['shirtNumber'], '10')
        self.assertTrue(merged[0]['starter'])


class SynergyPayloadTests(unittest.TestCase):
    def test_rejects_500_and_payload_without_data(self):
        with self.assertRaises(SynergyApiError):
            payload_from_response(FakeResponse(500, {'message': None}), url='https://example.test')
        with self.assertRaises(SynergyApiError):
            payload_from_response(FakeResponse(200, {'message': None}), url='https://example.test')

    def test_accepts_data_envelope(self):
        payload = payload_from_response(FakeResponse(200, {'data': [{'id': 1}]}))
        self.assertEqual(payload['data'], [{'id': 1}])


class HostAlignmentTests(unittest.TestCase):
    def test_all_synergy_urls_use_connect_sportradar_hosts(self):
        from synergy_inbounder import settings
        token = settings.SYNERGY_TOKEN_URL
        rest = [
            settings.SYNERGY_SEASON_GAME_LIST_URL,
            settings.SYNERGY_PLAY_BY_PLAY_URL,
            settings.SYNERGY_PLAY_BY_PLAY_LIVE_URL,
            settings.SYNERGY_TEAM_STATS_URL,
            settings.SYNERGY_TEAM_STATS_LIVE_URL,
            settings.SYNERGY_TEAM_STATS_PERIODS_URL,
            settings.SYNERGY_TEAM_STATS_PERIODS_LIVE_URL,
            settings.SYNERGY_PLAYER_STATS_URL,
            settings.SYNERGY_PLAYER_STATS_LIVE_URL,
            settings.SYNERGY_FIXTURE_ROSTER_URL,
            settings.SYNERGY_ORG_PERSONS_URL,
            settings.SYNERGY_ORG_ENTITIES_URL,
            settings.SYNERGY_ORG_VENUES_URL,
        ]
        self.assertTrue(token.startswith('https://token.connect.sportradar.com/v1/'))
        self.assertTrue(token.endswith('/oauth2/rest/token'))
        for url in rest:
            self.assertTrue(
                url.startswith('https://api.dc.connect.sportradar.com/v1/basketball/'),
                url,
            )
            self.assertNotIn('atriumsports.com', url)
        self.assertTrue(settings.SYNERGY_PLAY_BY_PLAY_LIVE_URL.endswith('/playbyplay/live'))
        self.assertTrue(settings.SYNERGY_PLAY_BY_PLAY_URL.endswith('/playbyplay'))
        self.assertFalse(settings.SYNERGY_PLAY_BY_PLAY_URL.endswith('/live'))
        self.assertNotIn('atriumsports.com', token)


class LiveCadenceTests(unittest.TestCase):
    def test_pbp_and_rotation_share_the_same_live_rule(self):
        from synergy_inbounder.runtime_cache import (
            LIVE_CADENCE_SECONDS,
            LIVE_PBP_HTTP_TTL_SECONDS,
            LIVE_REPORT_TTL_SECONDS,
            SEASON_LIST_TTL_SECONDS,
        )
        from synergy_inbounder import communicator
        from synergy_inbounder.live_budget import LONG_CACHE_SECONDS
        self.assertEqual(LIVE_CADENCE_SECONDS, 35)
        self.assertEqual(LIVE_PBP_HTTP_TTL_SECONDS, 30)
        self.assertEqual(LIVE_REPORT_TTL_SECONDS, 30)
        self.assertEqual(SEASON_LIST_TTL_SECONDS, 30)
        self.assertEqual(LONG_CACHE_SECONDS, 2 * 60 * 60)
        self.assertLess(LIVE_PBP_HTTP_TTL_SECONDS, LIVE_CADENCE_SECONDS)
        self.assertLess(LIVE_REPORT_TTL_SECONDS, LIVE_CADENCE_SECONDS)
        self.assertLess(SEASON_LIST_TTL_SECONDS, LIVE_CADENCE_SECONDS)
        from synergy_inbounder.settings import SYNERGY_ORG_PERSONS_URL, SYNERGY_ORGANIZATION_ID
        self.assertEqual(
            communicator.urls_expire_after['*/playbyplay/live'],
            LIVE_PBP_HTTP_TTL_SECONDS,
        )
        person_url = SYNERGY_ORG_PERSONS_URL.format(organizationId=SYNERGY_ORGANIZATION_ID)
        self.assertEqual(communicator.urls_expire_after[person_url], LONG_CACHE_SECONDS)


class HomeCallbackTests(unittest.TestCase):
    def test_synergy_failure_renders_error_not_exception(self):
        import app  # noqa: F401
        from pages import home as home_page
        with patch.object(home_page, 'df_data', side_effect=SynergyApiError('Synergy 500')):
            result = home_page.load_home_game_list('home-game-list')
        self.assertIn('Failed to load games', str(result))


class ReportCacheTests(unittest.TestCase):
    def setUp(self):
        clear_runtime_caches()

    def test_finished_and_live_status(self):
        from synergy_inbounder.runtime_cache import should_use_live_endpoints
        self.assertTrue(is_finished_status('FINISHED'))
        self.assertTrue(is_finished_status('FINISHED '))
        self.assertTrue(is_finished_status('CONFIRMED'))
        self.assertFalse(is_finished_status('IN_PROGRESS'))
        self.assertFalse(is_finished_status(None))
        self.assertFalse(should_use_live_endpoints(status='FINISHED'))
        self.assertTrue(should_use_live_endpoints(status='IN_PROGRESS'))
        self.assertTrue(should_use_live_endpoints(status='PENDING'))
        self.assertFalse(should_use_live_endpoints(status='SCHEDULED'))
        self.assertFalse(should_use_live_endpoints(status='IF_NEEDED'))

    def test_concurrent_lookups_build_once(self):
        builds = []
        lock = threading.Lock()

        class DummyReport:
            def __init__(self, game_id, organization_id=None):
                time.sleep(0.05)
                with lock:
                    builds.append(game_id)

        with patch('synergy_reporter.post_game_report.PostGameReport', DummyReport), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='FINISHED'):
            threads = [
                threading.Thread(target=lambda: get_cached_report('game-1'))
                for _ in range(8)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            again = get_cached_report('game-1')

        self.assertEqual(builds, ['game-1'])
        self.assertIsInstance(again, DummyReport)


class LineupStoreShapeTests(unittest.TestCase):
    def test_picks_size_from_new_store(self):
        from synergy_reporter.report_components import lineup_tables_for_size
        store = {
            '5': {'Home': '{"columns":["Lineup"]}'},
            '4': {'Home': '{"columns":["Lineup4"]}'},
        }
        self.assertEqual(lineup_tables_for_size(store, 4)['Home'], '{"columns":["Lineup4"]}')
        self.assertEqual(lineup_tables_for_size(json.dumps(store), 5)['Home'], '{"columns":["Lineup"]}')

    def test_old_store_still_reads_as_tables(self):
        from synergy_reporter.report_components import lineup_tables_for_size
        store = {'勇士': '{"columns":["Lineup"]}'}
        self.assertEqual(lineup_tables_for_size(store, 5)['勇士'], '{"columns":["Lineup"]}')
        stamped = {'5': {'勇士': '{"columns":["Lineup"]}'}, 'generation': 2, 'game_id': 'g1'}
        self.assertEqual(lineup_tables_for_size(stamped, 5)['勇士'], '{"columns":["Lineup"]}')
        self.assertEqual(lineup_tables_for_size({'_ui': 'waiting', 'game_id': 'g1'}, 5), {})
        self.assertEqual(lineup_tables_for_size({'generation': 2, 'game_id': 'g1'}, 5), {})


class PaneRenderGateTests(unittest.TestCase):
    def test_hidden_tab_callbacks_do_not_rebuild(self):
        import app  # noqa: F401
        from dash import no_update
        from pages import game as game_page
        self.assertEqual(
            game_page.update_pane_bs('{}', 'tab-lineup'),
            (no_update, no_update),
        )
        self.assertIs(game_page.update_pane_rotation('{}', 'tab-bs'), no_update)
        self.assertIs(game_page.update_pane_pbp('{}', 'tab-bs'), no_update)
        self.assertIs(game_page.update_pane_lineup(5, 'tab-bs', '{}', None), no_update)
        self.assertIs(
            game_page.update_pane_report('tab-bs', '', '{}', '{}', '{}', None),
            no_update,
        )


class BackgroundWarmupTests(unittest.TestCase):
    def test_warmup_and_prefetch_helpers_execute_without_raising(self):
        import pandas as pd
        from synergy_inbounder.runtime_cache import warmup_game_report, prefetch_latest_games

        warmup_game_report(None)
        warmup_game_report('')
        prefetch_latest_games(None)
        prefetch_latest_games(pd.DataFrame())

        sample_df = pd.DataFrame([
            {'fixtureId': 'g1', 'status': 'FINISHED'},
            {'fixtureId': 'g2', 'status': 'CONFIRMED'},
            {'fixtureId': 'g3', 'status': 'IN_PROGRESS'},
        ])
        with patch('synergy_inbounder.runtime_cache.get_cached_report', return_value=object()), \
                patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='FINISHED'):
            prefetch_latest_games(sample_df, max_games=2)
            time.sleep(0.05)


class _InlineThread:
    def __init__(self, target=None, daemon=None):
        self._target = target

    def start(self):
        self._target()


class LatestFinishedPrefetchTests(unittest.TestCase):
    def test_latest_pair_skips_unplayed_live_and_abandoned(self):
        frame = pd.DataFrame([
            {'fixtureId': 'early', 'status': 'FINISHED', 'startTimeLocal': '2026-10-01T12:00:00'},
            {'fixtureId': 'draft', 'status': 'DRAFT', 'startTimeLocal': '2026-12-01T12:00:00'},
            {'fixtureId': 'live', 'status': 'IN_PROGRESS', 'startTimeLocal': '2026-11-01T12:00:00'},
            {'fixtureId': 'mid', 'status': 'CONFIRMED', 'startTimeLocal': '2026-10-20T12:00:00'},
            {'fixtureId': 'abandoned', 'status': 'ABANDONED', 'startTimeLocal': '2026-11-15T12:00:00'},
            {'fixtureId': 'late', 'status': 'FINISHED', 'startTimeLocal': '2026-11-02T12:00:00'},
        ])
        self.assertEqual(latest_finished_fixture_ids(frame, 2), ['mid', 'late'])

    def test_equal_start_times_keep_schedule_order(self):
        frame = pd.DataFrame([
            {'fixtureId': 'early', 'status': 'FINISHED', 'startTimeLocal': '2026-10-01T12:00:00'},
            {'fixtureId': 'same-early', 'status': 'FINISHED', 'startTimeLocal': '2026-10-20T12:00:00'},
            {'fixtureId': 'same-late', 'status': 'CONFIRMED', 'startTimeLocal': '2026-10-20T12:00:00'},
        ])
        self.assertEqual(latest_finished_fixture_ids(frame, 2), ['same-early', 'same-late'])

    def test_missing_start_time_stays_out_unless_every_finished_row_lacks_one(self):
        mixed = pd.DataFrame([
            {'fixtureId': 'no-time', 'status': 'FINISHED', 'startTimeLocal': None},
            {'fixtureId': 'early', 'status': 'FINISHED', 'startTimeLocal': '2026-10-01T12:00:00'},
            {'fixtureId': 'late', 'status': 'FINISHED', 'startTimeLocal': '2026-11-02T12:00:00'},
        ])
        self.assertEqual(latest_finished_fixture_ids(mixed, 2), ['early', 'late'])
        blank = pd.DataFrame([
            {'fixtureId': 'first', 'status': 'FINISHED', 'startTimeLocal': ''},
            {'fixtureId': 'second', 'status': 'CONFIRMED', 'startTimeLocal': None},
            {'fixtureId': 'third', 'status': 'FINISHED', 'startTimeLocal': '  '},
        ])
        self.assertEqual(latest_finished_fixture_ids(blank, 2), ['second', 'third'])

    def test_no_finished_game_does_not_prefetch(self):
        frame = pd.DataFrame([
            {'fixtureId': 'draft', 'status': 'DRAFT', 'startTimeLocal': '2026-10-24T19:00:00'},
            {'fixtureId': 'later', 'status': 'SCHEDULED', 'startTimeLocal': '2027-05-02T19:00:00'},
        ])
        with patch('synergy_inbounder.runtime_cache.get_cached_report') as cached:
            prefetch_latest_games(frame)
        cached.assert_not_called()

    def test_prefetch_requests_the_latest_finished_pair_in_order(self):
        import synergy_inbounder.publisher as publisher
        frame = pd.DataFrame([
            {'fixtureId': 'early', 'status': 'FINISHED', 'startTimeLocal': '2026-10-01T12:00:00'},
            {'fixtureId': 'late', 'status': 'FINISHED', 'startTimeLocal': '2026-11-02T12:00:00'},
            {'fixtureId': 'draft', 'status': 'DRAFT', 'startTimeLocal': '2027-05-02T19:00:00'},
        ])
        publisher.set_autostart(False)
        publisher.reset()
        try:
            with patch.object(publisher, '_game_builder', None), \
                    patch('synergy_inbounder.runtime_cache.get_cached_report') as cached, \
                    patch('synergy_inbounder.runtime_cache.lookup_game_status', return_value='FINISHED'):
                prefetch_latest_games(frame, organization_id='b1vqz')
                self.assertEqual(publisher.run_once(now=0), 'prefetch_game')
                self.assertEqual(publisher.run_once(now=0), 'prefetch_game')
        finally:
            publisher.set_autostart(True)
            publisher.reset()
        self.assertEqual(
            [call.args[0] for call in cached.call_args_list],
            ['late', 'early'],
        )
        self.assertTrue(all(call.args[1] == 'b1vqz' for call in cached.call_args_list))

    def test_latest_finished_filters_by_team_and_game_type(self):
        records = [
            {'fixtureId': 'r1', 'status': 'FINISHED', 'fixtureType': 'REGULAR', 'teamIdHome': 't1', 'teamIdAway': 't2', 'startTimeLocal': '2026-10-01T12:00:00'},
            {'fixtureId': 'r2', 'status': 'CONFIRMED', 'fixtureType': 'REGULAR', 'teamIdHome': 't3', 'teamIdAway': 't1', 'startTimeLocal': '2026-10-05T12:00:00'},
            {'fixtureId': 'p1', 'status': 'FINISHED', 'fixtureType': 'PLAYOFF', 'teamIdHome': 't2', 'teamIdAway': 't3', 'startTimeLocal': '2026-11-01T12:00:00'},
        ]
        self.assertEqual(latest_finished_fixture_ids(records, 2, team='t1'), ['r1', 'r2'])
        self.assertEqual(latest_finished_fixture_ids(records, 2, game_type='PLAYOFF'), ['p1'])
        self.assertEqual(latest_finished_fixture_ids(records, 2, team='t1', game_type='PLAYOFF'), [])


class CommunicatorTimingLogTests(unittest.TestCase):
    def test_get_logs_cached_flag_duration_and_failures(self):
        from synergy_inbounder.settings import LOGGER

        cached_resp = FakeResponse(200)
        cached_resp.from_cache = True
        live_resp = FakeResponse(200)

        with patch('synergy_inbounder.communicator._wave_local', threading.local()), \
                patch('synergy_inbounder.communicator.requests.get', return_value=cached_resp):
            with self.assertLogs(LOGGER, level='INFO') as cm:
                Communicator.get('https://example.test/cached')
        self.assertTrue(any('cached=True ms=' in line and 'GET https://example.test/cached' in line for line in cm.output))

        with patch('synergy_inbounder.communicator._wave_local', threading.local()), \
                patch('synergy_inbounder.communicator.requests.get', return_value=live_resp):
            with self.assertLogs(LOGGER, level='INFO') as cm:
                Communicator.get('https://example.test/live', cached=False)
        self.assertTrue(any('cached=False ms=' in line and 'GET https://example.test/live' in line for line in cm.output))

        with patch('synergy_inbounder.communicator._wave_local', threading.local()), \
                patch('synergy_inbounder.communicator.requests.get', side_effect=RuntimeError('boom')):
            with self.assertLogs(LOGGER, level='INFO') as cm:
                with self.assertRaises(RuntimeError):
                    Communicator.get('https://example.test/fail')
        self.assertTrue(any(
            'RuntimeError GET https://example.test/fail cached=False ms=' in line
            for line in cm.output
        ))


if __name__ == '__main__':
    unittest.main()
