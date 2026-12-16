# -*- coding: utf-8 -*-
"""Regression tests for spec review fixes (A-01, A-06, A-08, A-09)."""
import unittest
from unittest.mock import patch

import dash_mantine_components as dmc
import pandas as pd

from domain.shot_zones import season_zones_with_coverage
from inbound.cache import frame_store
from pages import team_stats as team_stats_page
from synergy_reporter import team_season


def _walk(node):
    if node is None or isinstance(node, (str, int, float, bool)):
        return
    yield node
    children = getattr(node, 'children', None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _walk(child)
    elif children is not None:
        yield from _walk(children)


def _pbp_payload(home='aces', away='bears'):
    return {
        'data': [
            {
                'periodId': 1, 'clock': 'PT10M00S', 'eventType': '2pt',
                'subType': 'jump', 'entityId': home, 'personId': 'p1',
                'success': 1, 'x': 6, 'y': 50,
                'scores': {home: 2, away: 0},
                'options': {'fastBreak': True},
            },
            {
                'periodId': 1, 'clock': 'PT09M30S', 'eventType': 'turnover',
                'subType': 'badPass', 'entityId': away, 'personId': 'q1',
                'success': 0, 'scores': {home: 2, away: 0}, 'options': None,
            },
            {
                'periodId': 1, 'clock': 'PT00M00S', 'eventType': 'period',
                'subType': 'end', 'entityId': None, 'personId': None,
                'success': 0, 'scores': {home: 2, away: 0}, 'options': None,
            },
        ],
    }


class SummaryFirstCachingTests(unittest.TestCase):
    def setUp(self):
        frame_store.clear()

    def tearDown(self):
        frame_store.clear()

    def test_more_than_24_confirmed_games_aggregate_without_thrashing(self):
        org = 'org-full'
        count = frame_store.RAW_PBP_LRU_LIMIT + 6  # 30 games > 24 cap
        rows = [
            {
                'fixtureId': f'g{i}',
                'fixtureType': 'REGULAR',
                'status': 'CONFIRMED',
                'teamIdHome': 'aces',
                'teamIdAway': 'bears',
                'startTimeLocal': f'2026-01-{(i % 28) + 1:02d}T19:00:00',
            }
            for i in range(count)
        ]
        frame_store.pin_season(org, 's-full', [r['fixtureId'] for r in rows])

        with patch.object(team_season, 'Communicator_pbp', side_effect=lambda *_: _pbp_payload()):
            downloaded = team_season._ensure_pbp(
                org, rows, allow_confirmed_summary=True, summary_kind='pbp',
            )
        self.assertEqual(downloaded, count)
        # Raw PBP frames stay capped at RAW_PBP_LRU_LIMIT
        self.assertLessEqual(len(frame_store._raw_pbp_lru), frame_store.RAW_PBP_LRU_LIMIT)
        evicted = [
            r['fixtureId'] for r in rows
            if frame_store.peek(org, r['fixtureId']).playbyplay_df is None
        ]
        self.assertGreaterEqual(len(evicted), 6)

        # Zero refetch on subsequent pending/missing checks (no filter-click thrashing)
        self.assertEqual(
            team_season._pbp_pending(org, rows, allow_confirmed_summary=True, summary_kind='pbp'),
            [],
        )
        self.assertEqual(team_season._pbp_missing(org, rows, summary_kind='pbp'), [])
        self.assertEqual(
            team_season._pbp_pending(org, rows, allow_confirmed_summary=True, summary_kind='shot'),
            [],
        )

        # Build team cards across all 30 games with evicted raw PBP frames -> full splits & zero missing
        totals = pd.DataFrame([
            {
                'fixtureId': r['fixtureId'], 'entityId': side,
                'minutes': 'PT200M', 'points': 2 if side == 'aces' else 0,
                'pointsTwoMade': 1 if side == 'aces' else 0,
                'pointsTwoAttempted': 1 if side == 'aces' else 0,
                'pointsThreeMade': 0, 'pointsThreeAttempted': 0,
                'freeThrowsMade': 0, 'freeThrowsAttempted': 0,
                'fieldGoalsMade': 1 if side == 'aces' else 0,
                'fieldGoalsAttempted': 1 if side == 'aces' else 0,
                'fieldGoalsEffectivePercentage': 100.0 if side == 'aces' else 0.0,
                'reboundsOffensive': 0, 'reboundsDefensive': 0,
                'reboundsDefensiveAgainst': 0, 'rebounds': 0,
                'assists': 0, 'turnovers': 0 if side == 'aces' else 1,
                'steals': 0, 'blocks': 0, 'foulsTotal': 0, 'foulsDrawn': 0,
                'pointsInThePaint': 0, 'pointsInThePaintMade': 0,
                'pointsInThePaintAttempted': 0, 'pointsSecondChance': 0,
                'pointsFastBreak': 2 if side == 'aces' else 0,
                'pointsFromTurnovers': 0, 'pointsFromBench': 0,
            }
            for r in rows for side in ('aces', 'bears')
        ])
        periods = pd.DataFrame([
            {'fixtureId': r['fixtureId'], 'entityId': 'aces', 'periodId': 1, 'minutes': 'PT50M', 'points': 2}
            for r in rows
        ])
        pbp_map = team_season._pbp_map(org, rows)
        self.assertTrue(any(pbp_map[fid] is None for fid in evicted))
        built = team_season.build_team_cards(
            rows, totals, periods, pbp_map, {'aces': 'Aces', 'bears': 'Bears'},
            48, 'REGULAR', 'all', team='all', org_id=org,
        )
        self.assertEqual(built['pbp_coverage'], {'matched': count, 'ok': count, 'missing': 0})
        # Every one of the 30 games had 1 FBP2M -> mean is 1.0 (not 24/30 = 0.8)
        aces_key = next(r for r in built['cards']['key']['rows'] if r['Team']['text'] == 'Aces')
        self.assertEqual(aces_key['FBP2M']['text'], '1.0')

        # Shot chart aggregates all 30 games via shot_summary even where pbp is None
        shot_games = [
            {
                'fixture_id': r['fixtureId'],
                'home': 'aces',
                'away': 'bears',
                'pbp': pbp_map[r['fixtureId']],
                'shot_summary': frame_store.get_shot_summary(
                    org, r['fixtureId'], allow_confirmed=True,
                ),
            }
            for r in rows
        ]
        own_zones, _opp_zones, ok, matched = season_zones_with_coverage(shot_games, 'aces', 'all')
        self.assertEqual((ok, matched), (count, count))
        counts = [z['count'] for z in own_zones if z.get('count')]
        self.assertIn(f'{count} / {count}', counts)

    def test_season_bundle_and_summary_lrus_are_bounded(self):
        for i in range(frame_store.SEASON_BUNDLE_LRU_LIMIT + 4):
            frame_store.put_bundle(('org', f's{i}'), {'id': i})
        self.assertEqual(len(frame_store._bundles), frame_store.SEASON_BUNDLE_LRU_LIMIT)
        self.assertIsNone(frame_store.get_bundle(('org', 's0')))
        self.assertIsNotNone(frame_store.get_bundle(('org', f's{frame_store.SEASON_BUNDLE_LRU_LIMIT + 3}')))

        for i in range(frame_store.PBP_SUMMARY_LRU_LIMIT + 5):
            frame_store.set_pbp_summary('org', f'f{i}', None, {'n': i}, confirmed=True)
        self.assertEqual(len(frame_store._pbp_summaries), frame_store.PBP_SUMMARY_LRU_LIMIT)
        self.assertIsNone(frame_store.get_pbp_summary('org', 'f0', allow_confirmed=True))

        for i in range(frame_store.ROTATION_SUMMARY_LRU_LIMIT + 5):
            frame_store.set_rotation_summary('org', f'r{i}', None, {'n': i}, confirmed=True)
        self.assertEqual(len(frame_store._summaries), frame_store.ROTATION_SUMMARY_LRU_LIMIT)


class WatchedPbpTtlPolicyTests(unittest.TestCase):
    def test_confirmed_watched_pbp_skips_force_refresh_while_finished_forces(self):
        from synergy_inbounder import communicator

        forced = []
        real_ctx = communicator.force_body_refresh

        def spy_force(ttl):
            forced.append(ttl)
            return real_ctx(ttl)

        with patch.object(communicator, 'force_body_refresh', side_effect=spy_force), \
                patch.object(team_season, '_download_pbp') as dl:
            team_season.refresh_watched_pbp('org', {'fixtureId': 'c1', 'status': 'CONFIRMED'})
            self.assertEqual(forced, [])
            team_season.refresh_watched_pbp('org', {'fixtureId': 'f1', 'status': 'FINISHED'})
            self.assertEqual(len(forced), 1)
            self.assertEqual(dl.call_count, 2)


class TeamStatsCoverageCaptionTests(unittest.TestCase):
    def test_cards_view_shows_caption_only_when_pbp_missing(self):
        card = {
            'id': 'pace', 'title': 'Pace & Four Factors',
            'columns': ['Team', 'GP', 'Pace'],
            'rows': [{'Team': {'text': 'Aces'}, 'GP': {'text': '2'}, 'Pace': {'text': '95.0'}}],
            'opp_rows': [],
        }
        cards = {name: dict(card, id=name) for name in ('pace', 'advanced', 'key', 'team')}
        partial = team_stats_page._view({
            'ok': True, 'empty': False, 'cards': cards,
            'pbp_coverage': {'matched': 2, 'ok': 1, 'missing': 1},
        })
        texts = [n.children for n in _walk(partial) if isinstance(n, dmc.Text)]
        self.assertIn('1 of 2 games · 1 unavailable (Pace uses box estimate)', texts)

        complete = team_stats_page._view({
            'ok': True, 'empty': False, 'cards': cards,
            'pbp_coverage': {'matched': 2, 'ok': 2, 'missing': 0},
        })
        texts_complete = [n.children for n in _walk(complete) if isinstance(n, dmc.Text)]
        self.assertFalse(any('unavailable' in str(t) for t in texts_complete))

    def test_rotation_caption_discloses_unavailable_games(self):
        caption = team_stats_page._rotation_caption({
            'n': 3, 'games_matched': 5, 'games_walked_ok': 3,
            'columns': [], 'counts': [],
        })
        self.assertEqual(caption, '3 of 5 games · 2 unavailable')


class SecurityAndAssetHeadersTests(unittest.TestCase):
    def test_security_headers_and_immutable_hashed_assets(self):
        from starlette.testclient import TestClient
        import app as main_app

        client = TestClient(main_app.server)
        res = client.get('/login', follow_redirects=False)
        self.assertEqual(res.headers.get('x-content-type-options'), 'nosniff')
        self.assertEqual(res.headers.get('x-frame-options'), 'DENY')
        self.assertEqual(res.headers.get('referrer-policy'), 'same-origin')
        self.assertIsNone(res.headers.get('strict-transport-security'))

        hashed = client.get('/assets/app.css?m=123456', follow_redirects=False)
        self.assertEqual(hashed.status_code, 200)
        self.assertEqual(hashed.headers.get('cache-control'), 'public, max-age=31536000, immutable')
        self.assertEqual(hashed.headers.get('x-content-type-options'), 'nosniff')

        unhashed = client.get('/assets/app.css', follow_redirects=False)
        self.assertEqual(unhashed.status_code, 200)
        self.assertNotIn('immutable', unhashed.headers.get('cache-control', ''))

    def test_hsts_is_gated_on_fly_and_https_only(self):
        from types import SimpleNamespace
        from starlette.responses import PlainTextResponse
        from starlette.testclient import TestClient
        import app as main_app

        self.assertTrue(main_app._should_emit_hsts(SimpleNamespace(fly=True, https_only=True)))
        self.assertFalse(main_app._should_emit_hsts(SimpleNamespace(fly=False, https_only=True)))
        self.assertFalse(main_app._should_emit_hsts(SimpleNamespace(fly=True, https_only=False)))
        self.assertFalse(main_app._should_emit_hsts(SimpleNamespace(fly=False, https_only=False)))

        async def _ok_app(scope, receive, send):
            await PlainTextResponse('ok')(scope, receive, send)

        with_hsts = TestClient(main_app._SecurityAndAssetHeadersMiddleware(_ok_app, emit_hsts=True))
        res_on = with_hsts.get('/login')
        self.assertEqual(res_on.headers.get('strict-transport-security'), 'max-age=31536000')
        self.assertNotIn('includesubdomains', res_on.headers.get('strict-transport-security', '').lower())
        self.assertNotIn('preload', res_on.headers.get('strict-transport-security', '').lower())

        without_hsts = TestClient(main_app._SecurityAndAssetHeadersMiddleware(_ok_app, emit_hsts=False))
        res_off = without_hsts.get('/login')
        self.assertIsNone(res_off.headers.get('strict-transport-security'))

    def test_gzip_level_5_and_fingerprinted_suite_immutable_headers(self):
        import re
        from starlette.responses import PlainTextResponse
        from starlette.testclient import TestClient
        import app as main_app

        gzip_mw = next(
            mw for mw in main_app.server.user_middleware
            if getattr(mw.cls, '__name__', '') == 'GZipMiddleware'
        )
        self.assertEqual(gzip_mw.kwargs.get('minimum_size'), 1000)
        self.assertEqual(gzip_mw.kwargs.get('compresslevel'), 5)

        client = TestClient(main_app.server)
        scripts_html = main_app.app._generate_scripts_html()
        suite_urls = re.findall(r'src="([^"]*/_dash-component-suites/[^"]+)"', scripts_html)
        self.assertGreater(len(suite_urls), 0)
        for url in suite_urls:
            resp = client.get(url, follow_redirects=False)
            self.assertEqual(resp.status_code, 200, url)
            self.assertEqual(
                resp.headers.get('cache-control'),
                'public, max-age=31536000, immutable',
                url,
            )

        empty_m = client.get('/assets/app.css?m=', follow_redirects=False)
        self.assertEqual(empty_m.status_code, 200)
        self.assertNotIn('immutable', empty_m.headers.get('cache-control', ''))

        async def _suite_ok(scope, receive, send):
            await PlainTextResponse('console.log(1)')(scope, receive, send)

        unfingerprinted_client = TestClient(main_app._SecurityAndAssetHeadersMiddleware(_suite_ok))
        res_plain = unfingerprinted_client.get('/_dash-component-suites/dash/unversioned.js')
        self.assertEqual(res_plain.status_code, 200)
        self.assertNotIn('immutable', res_plain.headers.get('cache-control', ''))
