import ast
import asyncio
import concurrent.futures
import contextvars
import json
import os
import sys
import threading
import time
import unittest
from unittest.mock import patch

from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

import app as app_module
from inbound.cache import catalog_cache
from inbound.cache.singleflight import SingleflightGroup
from pages import game as game_page
from pages import home as home_page
import poll_log
from synergy_inbounder import live_clock, publisher, runtime_cache
from synergy_inbounder.live_budget import LiveBudget

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read_repo(rel):
    with open(os.path.join(REPO, rel), 'r', encoding='utf-8') as handle:
        return handle.read()


class PollLogIsolationAndMiddlewareTests(unittest.TestCase):
    def test_poll_log_has_zero_forbidden_imports(self):
        tree = ast.parse(_read_repo('poll_log.py'), filename='poll_log.py')
        forbidden = {'auth', 'domain', 'ui', 'pages'}
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    found.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module.split('.')[0])
        self.assertFalse(found & forbidden, sorted(found & forbidden))

    def test_logger_handler_utc_formatter_and_boot_emission(self):
        log = poll_log.logger
        self.assertFalse(log.propagate)
        self.assertEqual(len(log.handlers), 1)
        handler = log.handlers[0]
        self.assertIs(handler.stream, sys.stdout)
        self.assertIs(handler.formatter.converter, time.gmtime)
        self.assertTrue(poll_log._boot_logged)

    def test_middleware_order_in_app(self):
        names = [m.cls.__name__ for m in app_module.server.user_middleware]
        self.assertEqual(
            names,
            [
                '_SecurityAndAssetHeadersMiddleware',
                'GZipMiddleware',
                'SessionMiddleware',
                'PollObservabilityMiddleware',
                'AuthGate',
                'DashMiddleware',
            ],
        )

    def _build_client(self, handler, authed=True):
        async def endpoint(request):
            return await handler(request)

        star = Starlette(routes=[Route('/_dash-update-component', endpoint, methods=['POST'])])

        class _StampAuth:
            def __init__(self, asgi_app):
                self.app = asgi_app

            async def __call__(self, scope, receive, send):
                if authed and scope.get('type') == 'http':
                    scope['splashboard_authed'] = True
                await self.app(scope, receive, send)

        star.add_middleware(_StampAuth)
        star.add_middleware(poll_log.PollObservabilityMiddleware)
        return TestClient(star, raise_server_exceptions=False)

    def test_contextvar_headers_propagate_from_sync_and_executor_with_ctx_run(self):
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            async def exec_handler(_req):
                loop = asyncio.get_running_loop()
                ctx_copy = contextvars.copy_context()

                def worker():
                    poll_log.set_poll_response_meta(
                        route='home',
                        has_live=1,
                        snap_age_s=12,
                        cadence_s=35,
                        cooldown_s=0,
                        delayed=0,
                    )
                    return {'ok': True}

                body = await loop.run_in_executor(executor, ctx_copy.run, worker)
                return JSONResponse(body)

            client = self._build_client(exec_handler, authed=True)
            with patch.object(poll_log.logger, 'info') as log_info:
                resp = client.post(
                    '/_dash-update-component',
                    json={},
                    headers={
                        'X-Poll-Tab': 'deadbeef',
                        'X-Poll-Seq': '2',
                        'X-Poll-Reason': 'normal',
                        'X-Poll-Fails': '0',
                    },
                )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get('X-Poll-Has-Live'), '1')
            self.assertEqual(resp.headers.get('X-Poll-Snap-Age-S'), '12')
            self.assertEqual(resp.headers.get('X-Poll-Cadence-S'), '35')
            self.assertEqual(resp.headers.get('X-Poll-Cooldown-S'), '0')
            self.assertEqual(resp.headers.get('X-Poll-Delayed'), '0')
            # Healthy seq >= 2 is suppressed by Q4 anomaly filter.
            log_info.assert_not_called()
        finally:
            executor.shutdown(wait=True)

    def test_header_sanitization_and_unauthed_rules(self):
        async def ok_handler(_req):
            poll_log.set_poll_response_meta(route='game', has_live=0, cadence_s=35, delayed=0)
            return JSONResponse({'ok': True})

        client = self._build_client(ok_handler, authed=True)
        with patch.object(poll_log.logger, 'info') as log_info:
            resp = client.post(
                '/_dash-update-component',
                json={},
                headers={
                    'X-Poll-Tab': 'BAD!TAB' + 'x' * 70,
                    'X-Poll-Seq': '0',
                    'X-Poll-Reason': 'injected_reason',
                    'X-Poll-Fails': '99999',
                },
            )
        self.assertEqual(resp.status_code, 200)
        log_info.assert_not_called()

        with patch.object(poll_log.logger, 'info') as log_info:
            resp = client.post(
                '/_dash-update-component',
                json={},
                headers={
                    'X-Poll-Tab': 'abc12345',
                    'X-Poll-Seq': '1',
                    'X-Poll-Reason': 'bad\x00value',
                    'X-Poll-Fails': '0',
                },
            )
        self.assertEqual(resp.status_code, 200)
        log_info.assert_called_once()
        formatted = log_info.call_args[0][0] % log_info.call_args[0][1:]
        self.assertIn('tab=abc12345', formatted)
        self.assertIn('seq=1', formatted)
        self.assertIn('r=-', formatted)
        self.assertNotIn('@', formatted)

        # Unauthenticated 401/403/503 omit duplicate poll lines
        for code in (401, 403, 503):
            async def deny_handler(_req, status_code=code):
                return JSONResponse({'err': 'no'}, status_code=status_code)

            unauth_client = self._build_client(deny_handler, authed=False)
            with patch.object(poll_log.logger, 'info') as log_info:
                r = unauth_client.post(
                    '/_dash-update-component',
                    json={},
                    headers={'X-Poll-Tab': 'deadbeef', 'X-Poll-Seq': '1'},
                )
            self.assertEqual(r.status_code, code)
            log_info.assert_not_called()

        # Unexpected pre-auth 500 logs static fields only (no client headers)
        async def boom_handler(_req):
            return JSONResponse({'err': 'boom'}, status_code=500)

        unauth_500 = self._build_client(boom_handler, authed=False)
        with patch.object(poll_log.logger, 'info') as log_info:
            r = unauth_500.post(
                '/_dash-update-component',
                json={},
                headers={'X-Poll-Tab': 'deadbeef', 'X-Poll-Seq': '1', 'X-Poll-Reason': 'timeout'},
            )
        self.assertEqual(r.status_code, 500)
        log_info.assert_called_once()
        msg = log_info.call_args[0][0] % log_info.call_args[0][1:]
        self.assertIn('unauthed=1', msg)
        self.assertNotIn('deadbeef', msg)
        self.assertNotIn('timeout', msg)

    def test_cancelled_error_and_disconnect_log_disc_one(self):
        async def run_cancel():
            sent = []

            async def inner(_scope, _receive, _send):
                raise asyncio.CancelledError()

            mw = poll_log.PollObservabilityMiddleware(inner)
            scope = {
                'type': 'http',
                'method': 'POST',
                'path': '/_dash-update-component',
                'headers': [(b'x-poll-tab', b'0123abcd'), (b'x-poll-seq', b'3')],
                'splashboard_authed': True,
            }

            async def receive():
                return {'type': 'http.disconnect'}

            async def send(msg):
                sent.append(msg)

            with patch.object(poll_log.logger, 'info') as log_info:
                with self.assertRaises(asyncio.CancelledError):
                    await mw(scope, receive, send)
            self.assertEqual(log_info.call_count, 1)
            msg = log_info.call_args[0][0] % log_info.call_args[0][1:]
            self.assertIn('disc=1', msg)

        asyncio.run(run_cancel())


class ExecutorIsolationAndCacheTests(unittest.TestCase):
    def test_home_executor_isolated_from_default_asyncio_pool(self):
        async def exercise():
            gate = threading.Event()
            entered = [threading.Event() for _ in range(3)]
            futs = []
            for idx in range(3):
                def block(i=idx):
                    entered[i].set()
                    gate.wait(timeout=5)
                futs.append(home_page._HOME_EXECUTOR.submit(block))
            for ev in entered:
                self.assertTrue(ev.wait(timeout=2))
            try:
                out = await asyncio.wait_for(asyncio.to_thread(lambda: 'auth-ok'), timeout=1.0)
                self.assertEqual(out, 'auth-ok')
            finally:
                gate.set()
                for fut in futs:
                    fut.result(timeout=2)

        asyncio.run(exercise())

    def test_update_home_view_uses_ram_clocks_only(self):
        rows = [{
            'fixtureId': 'g1',
            'status': 'IN_PROGRESS',
            'fixtureType': 'REGULAR',
            'league': 'PLG',
            'teamIdHome': 'h',
            'teamIdAway': 'a',
            'home_team': 'Home',
            'away_team': 'Away',
            'startTimeLocal': '2026-12-25T19:00:00',
            'score': '10 : 8',
        }]
        with patch.object(home_page, 'refresh_summaries') as refresh_mock, \
                patch.object(home_page, 'set_poll_response_meta') as meta_mock:
            home_page.update_home_view(rows, 'upcoming', 'REGULAR', 'all', scope=None)
        refresh_mock.assert_not_called()
        meta_mock.assert_called_once()
        self.assertEqual(meta_mock.call_args.kwargs['route'], 'home')

    def test_catalog_cache_stale_while_revalidate_and_wait_timeout(self):
        cache = {}
        inflight = {}
        key = ('org', 's1')
        cache[key] = {'value': 'old', 'fetched_at': 10.0, 'delayed': False, 'label': 'old'}
        started = threading.Event()
        release = threading.Event()

        def slow_builder():
            started.set()
            release.wait(timeout=5)
            return 'new'

        t = threading.Thread(
            target=lambda: catalog_cache.load_meta(cache, inflight, key, 30, slow_builder, now=100.0),
        )
        t.start()
        try:
            self.assertTrue(started.wait(timeout=2))
            got = catalog_cache.load_meta(
                cache, inflight, key, 30, slow_builder, now=100.0, allow_stale=True,
            )
            self.assertEqual(got, 'old')
            self.assertFalse(cache[key]['delayed'])

            # Follower timeout with expired cache sets delayed=True and returns expired entry.
            timed = catalog_cache.load_meta(
                cache, inflight, key, 30, slow_builder, now=100.0, allow_stale=False, wait_timeout=0.05,
            )
            self.assertEqual(timed, 'old')
            self.assertTrue(cache[key]['delayed'])
        finally:
            release.set()
            t.join(timeout=2)

        # Fresh concurrent entry stays delayed=False on timeout.
        cache2 = {key: {'value': 'fresh', 'fetched_at': time.time(), 'delayed': False, 'label': 'f'}}
        inflight2 = {key: concurrent.futures.Future()}
        with patch.object(catalog_cache, 'wall_now', return_value=cache2[key]['fetched_at'] + 1.0):
            got2 = catalog_cache.load_meta(
                cache2, inflight2, key, 30, lambda: 'x', now=cache2[key]['fetched_at'] + 999.0, wait_timeout=0.05,
            )
        self.assertEqual(got2, 'fresh')
        self.assertFalse(cache2[key]['delayed'])

        # Cold follower with no cache propagates TimeoutError.
        cache3 = {}
        inflight3 = {key: concurrent.futures.Future()}
        with self.assertRaises(concurrent.futures.TimeoutError):
            catalog_cache.load_meta(cache3, inflight3, key, 30, lambda: 'x', now=100.0, wait_timeout=0.05)

        self.assertIsNone(catalog_cache.season_refresh_state('missing-org', 'missing-s')['fetched_at'])

    def test_singleflight_is_inflight(self):
        group = SingleflightGroup()
        started = threading.Event()
        release = threading.Event()

        def work():
            started.set()
            release.wait(timeout=5)
            return 42

        self.assertFalse(group.is_inflight('k'))
        t = threading.Thread(target=lambda: group.do('k', work))
        t.start()
        try:
            self.assertTrue(started.wait(timeout=2))
            self.assertTrue(group.is_inflight('k'))
        finally:
            release.set()
            t.join(timeout=2)
        self.assertFalse(group.is_inflight('k'))

    def test_live_budget_expected_cadence_and_cooldown(self):
        budget = LiveBudget()
        now = 1000.0
        for count in (1, 2, 3, 4):
            budget.clear()
            for idx in range(count):
                budget._note_poll('org', f'g{idx}', now)
            self.assertEqual(budget.expected_cadence_seconds('org', 'g0', now=now), 35 * count)

        budget.clear()
        budget._note_poll('org', 'g1', now)
        budget.note_pbp_pages('org', 'g1', 2)
        self.assertEqual(budget.expected_cadence_seconds('org', 'g1', now=now), 70)

        budget._note_poll('org', 'g2', now)
        self.assertEqual(budget.expected_cadence_seconds('org', 'g2', now=now), 140)

        budget.note_429('org', 45, now=now)
        self.assertEqual(budget.cooldown_remaining_seconds('org', now=now + 10.2), 35)
        self.assertEqual(budget.cooldown_remaining_seconds('org', now=now + 60.0), 0)

    def test_live_clock_summary_last_ok_epoch_and_budget_cap(self):
        live_clock.clear_live_clocks()
        clock = [100.0]

        def _fake_summary(_org, fid):
            if fid == 'g1':
                clock[0] += 10.0
                return {'data': []}
            raise AssertionError('should stop at 15s scan cap')

        with patch.object(live_clock, 'wall_now', side_effect=lambda: clock[0]), \
                patch('synergy_inbounder.communicator.Communicator.get_fixture_live_summary', side_effect=_fake_summary):
            live_clock.refresh_summaries(
                'org',
                [{'fixtureId': 'g1'}, {'fixtureId': 'g2'}],
                budget_seconds=5.0,
            )
            # Both fixtures were seeded before the loop; g1 succeeded at 110, g2 seeded at 100.
            self.assertEqual(live_clock.summary_last_ok_epoch('org', ['g1', 'g2'], cadence_s=35), 100.0)
            self.assertEqual(live_clock.summary_last_ok_epoch('org', ['g1'], cadence_s=35), 110.0)

            # After > 2 * cadence_s absence, one-cycle grace resets effective stamp to now.
            clock[0] = 200.0
            self.assertEqual(live_clock.summary_last_ok_epoch('org', ['g1'], cadence_s=35), 200.0)

        live_clock.forget_finished('org', [{'fixtureId': 'g1', 'status': 'FINISHED'}])
        self.assertIsNone(live_clock.summary_last_ok_epoch('org', ['g1'], cadence_s=35))
        live_clock.clear_live_clocks()
        self.assertIsNone(live_clock.summary_last_ok_epoch('org', ['g2'], cadence_s=35))

    def test_report_refresh_state_and_publisher_updated_at(self):
        self.assertIsNone(runtime_cache.report_refresh_state('no-such-game', 'no-org')['fetched_at'])
        publisher.reset()
        with publisher._LOCK:
            publisher._store_game_snap_locked(('org-t', 'g-t'), {'info': '{}'}, 'fp-1')
        peeked = publisher.peek_game('org-t', 'g-t')
        self.assertIsInstance(peeked['updated_at'], float)
        publisher.reset()


class HomePollMetadataAndLoadedFlagTests(unittest.TestCase):
    def test_loaded_flag_lifecycle_and_error_delayed_zero(self):
        init = home_page.initial_home_filters()
        self.assertFalse(init['loaded'])
        after = home_page.home_filters_after_default(init, 'PLG', None, 'upcoming', 'REGULAR')
        self.assertTrue(after['loaded'])

        # No-op scope trigger keeps loaded=True and filters
        kept, scope = home_page.apply_home_filters(
            'upcoming', 'REGULAR', 'PLG', after['seasons']['PLG'], after, 'home-league', team='all',
        )
        self.assertIsNone(scope)
        self.assertTrue(kept['loaded'])
        self.assertEqual(kept['game_type'], 'REGULAR')

        # Real league change resets loaded=False
        switched, scope = home_page.apply_home_filters(
            'upcoming', 'REGULAR', 'EASL', after['seasons']['PLG'], after, 'home-league', team='all',
        )
        self.assertIsNotNone(scope)
        self.assertFalse(switched['loaded'])

        # failed=True emits delayed=0
        with patch.object(home_page, 'df_data', side_effect=RuntimeError('boom')), \
                patch.object(home_page, 'set_poll_response_meta') as meta_mock:
            home_page.load_home_game_list(0, None, init)
        self.assertEqual(meta_mock.call_args.kwargs['delayed'], 0)
        self.assertEqual(meta_mock.call_args.kwargs['route'], 'home')

    def test_render_home_page_serializes_data_home_poll_active(self):
        comp_on = home_page.render_home_page([], poll_active=True)
        comp_off = home_page.render_home_page([], poll_active=False)
        self.assertEqual(comp_on.to_plotly_json()['props']['data-home-poll-active'], '1')
        self.assertEqual(comp_off.to_plotly_json()['props']['data-home-poll-active'], '0')


class PythonJsPollContractTests(unittest.TestCase):
    def test_js_css_and_callback_contracts(self):
        auth_js = _read_repo('assets/auth_redirect.js')
        vis_js = _read_repo('assets/visibility_pause.js')
        nav_js = _read_repo('assets/page_nav.js')
        css = _read_repo('assets/app.css')

        for token in (
            'home-interval',
            'interval-component',
            'home-scope-store.data',
            'pane-lineup.children',
            'pane-report.children',
            'interval-component.interval',
            'interval-component.disabled',
            'home-interval.disabled',
            '__splashboardFetchInstalled',
        ):
            self.assertIn(token, auth_js)

        for token in (
            'home-poll-status',
            'game-poll-status',
            'data-home-poll-active',
            'data-game-poll-active',
            'poll-server-delayed',
            'X-Poll-Has-Live',
            'X-Poll-Snap-Age-S',
            'X-Poll-Cadence-S',
            'X-Poll-Cooldown-S',
            'X-Poll-Delayed',
            'X-Poll-Tab',
            'X-Poll-Seq',
            'X-Poll-Reason',
            'X-Poll-Fails',
            'Reload page',
        ):
            self.assertIn(token, vis_js)

        self.assertNotIn('Copy diagnostics', vis_js)
        self.assertNotIn('AbortSignal.any', auth_js)
        self.assertNotIn('AbortSignal.any', vis_js)
        self.assertIn('normalizeNavPath', nav_js)
        self.assertIn('poll_guard', nav_js)
        for cls in ('.poll-status-slot', '.poll-status-line', '.poll-status-offline', '.poll-status-stalled', '.poll-status-stale', '.poll-reload-btn'):
            self.assertIn(cls, css)

        # Callback output arities unchanged
        home_specs = [c for c in app_module.app._callback_list if 'home-game-list.children' in c['output']]
        self.assertEqual(len(home_specs), 1)
        self.assertEqual(len(home_specs[0]['output'].strip('.').split('...')), 3)

        game_specs = [c for c in app_module.app._callback_list if 'game-drawer-hashes.data' in c['output']]
        self.assertEqual(len(game_specs), 1)
        self.assertEqual(len(game_specs[0]['output'].strip('.').split('...')), 8)
