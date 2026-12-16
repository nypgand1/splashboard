"""Local Dash process for browser smoke. Blocks live Synergy."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def apply_patches():
    from tests.e2e.fixtures import FakeReport, id_table, season_df, status_for
    from synergy_inbounder import communicator, parser, runtime_cache

    import pandas as pd

    from synergy_inbounder.settings import SYNERGY_EASL_ORGANIZATION_ID

    frame = season_df()
    names = id_table()
    names.update({
        'easl-home': 'Taoyuan Pauian Pilots',
        'easl-away': 'Utsunomiya Brex',
        'easl-eastern': 'Hong Kong Eastern',
        'easl-venue': 'Studio City Event Center',
    })
    easl_frame = pd.DataFrame([
        {
            'startTimeLocal': '2026-03-22T18:00:00',
            'startTimeUTC': '2026-03-22T09:00:00Z',
            'fixtureId': 'easl-final',
            'fixtureType': 'FINAL',
            'status': 'CONFIRMED',
            'venueId': 'easl-venue',
            'teamIdHome': 'easl-home',
            'teamScoreHome': 81,
            'teamIdAway': 'easl-away',
            'teamScoreAway': 90,
        },
        {
            'startTimeLocal': '2026-10-03T19:10:00',
            'startTimeUTC': '2026-10-03T10:10:00Z',
            'fixtureId': 'easl-eastern',
            'fixtureType': 'FINAL',
            'status': 'CONFIRMED',
            'venueId': 'easl-venue',
            'teamIdHome': 'easl-home',
            'teamScoreHome': 79,
            'teamIdAway': 'easl-eastern',
            'teamScoreAway': 72,
        },
        {
            'startTimeLocal': '2027-03-09T00:00:00',
            'startTimeUTC': '2027-03-09T00:00:00Z',
            'fixtureId': 'easl-draft',
            'fixtureType': None,
            'status': 'DRAFT',
            'venueId': None,
            'teamIdHome': None,
            'teamScoreHome': None,
            'teamIdAway': None,
            'teamScoreAway': None,
        },
    ])

    def _blocked(*_args, **_kwargs):
        raise RuntimeError('e2e fixtures only')

    def _season(org_id, *_args, **_kwargs):
        if str(org_id) == SYNERGY_EASL_ORGANIZATION_ID:
            return easl_frame.copy()
        return frame.copy()

    parser.Parser.parse_season_game_list_df = staticmethod(_season)
    parser.Parser.parse_id_tables = staticmethod(lambda *_a, **_k: dict(names))
    from tests.e2e.fixtures import (
        AWAY_ID,
        FINISHED_2_ID,
        FINISHED_ID,
        FINISHED_PLAYOFF_ID,
        HOME_ID,
        PENDING_LIVE_ID,
        PENDING_UNMOVED_ID,
    )

    def _report_factory(game_id):
        if str(game_id) == PENDING_UNMOVED_ID:
            raise AssertionError(f'must not call live routes for {game_id}')
        return FakeReport()

    runtime_cache.get_cached_report.factory = _report_factory
    runtime_cache.prefetch_latest_games = lambda *_a, **_k: None
    runtime_cache.warmup_game_report = lambda *_a, **_k: None
    runtime_cache.lookup_game_status = lambda game_id, organization_id=None: status_for(game_id)

    for name in dir(communicator.Communicator):
        if name.startswith('get_') or name.startswith('_load'):
            attr = getattr(communicator.Communicator, name)
            if callable(attr):
                setattr(communicator.Communicator, name, staticmethod(_blocked))

    def _stats_dict(pts, two_m, two_a, three_m, three_a, ftm, fta, ast, tov, mins='PT200M'):
        return {
            'minutes': mins,
            'points': pts,
            'pointsTwoMade': two_m,
            'pointsTwoAttempted': two_a,
            'pointsThreeMade': three_m,
            'pointsThreeAttempted': three_a,
            'freeThrowsMade': ftm,
            'freeThrowsAttempted': fta,
            'fieldGoalsMade': two_m + three_m,
            'fieldGoalsAttempted': two_a + three_a,
            'fieldGoalsEffectivePercentage': 100.0 * (two_m + 1.5 * three_m) / (two_a + three_a) if (two_a + three_a) else None,
            'reboundsOffensive': 8,
            'reboundsDefensive': 24,
            'rebounds': 32,
            'reboundsDefensiveAgainst': 20,
            'assists': ast,
            'turnovers': tov,
            'steals': 6,
            'blocks': 3,
            'foulsTotal': 16,
            'foulsDrawn': 15,
            'pointsInThePaintMade': 16,
            'pointsInThePaintAttempted': 28,
            'pointsInThePaint': 32,
            'pointsSecondChance': 10,
            'pointsFastBreak': 12,
            'pointsFromTurnover': 14,
            'pointsFromBench': 22,
        }

    _plg_totals = [
        {'fixtureId': FINISHED_ID, 'entityId': HOME_ID, 'statistics': _stats_dict(88, 24, 40, 8, 24, 16, 18, 20, 10)},
        {'fixtureId': FINISHED_ID, 'entityId': AWAY_ID, 'statistics': _stats_dict(79, 20, 38, 7, 22, 18, 22, 15, 14)},
        {'fixtureId': FINISHED_2_ID, 'entityId': HOME_ID, 'statistics': _stats_dict(84, 22, 38, 8, 22, 16, 20, 19, 11)},
        {'fixtureId': FINISHED_2_ID, 'entityId': AWAY_ID, 'statistics': _stats_dict(80, 21, 39, 7, 23, 17, 21, 16, 13)},
        {'fixtureId': FINISHED_PLAYOFF_ID, 'entityId': HOME_ID, 'statistics': _stats_dict(90, 25, 42, 8, 22, 16, 20, 21, 9)},
        {'fixtureId': FINISHED_PLAYOFF_ID, 'entityId': AWAY_ID, 'statistics': _stats_dict(85, 22, 40, 9, 24, 14, 18, 17, 12)},
    ]
    _plg_periods = [
        {'fixtureId': FINISHED_ID, 'entityId': HOME_ID, 'periodId': 1, 'statistics': _stats_dict(24, 6, 10, 2, 6, 6, 6, 5, 2, 'PT50M')},
        {'fixtureId': FINISHED_ID, 'entityId': AWAY_ID, 'periodId': 1, 'statistics': _stats_dict(18, 5, 10, 2, 5, 2, 4, 4, 3, 'PT50M')},
        {'fixtureId': FINISHED_2_ID, 'entityId': HOME_ID, 'periodId': 1, 'statistics': _stats_dict(22, 6, 10, 2, 5, 4, 6, 5, 3, 'PT50M')},
        {'fixtureId': FINISHED_2_ID, 'entityId': AWAY_ID, 'periodId': 1, 'statistics': _stats_dict(20, 5, 9, 2, 6, 4, 5, 4, 3, 'PT50M')},
        {'fixtureId': FINISHED_PLAYOFF_ID, 'entityId': HOME_ID, 'periodId': 1, 'statistics': _stats_dict(25, 7, 11, 2, 5, 5, 6, 6, 2, 'PT50M')},
        {'fixtureId': FINISHED_PLAYOFF_ID, 'entityId': AWAY_ID, 'periodId': 1, 'statistics': _stats_dict(20, 6, 10, 2, 6, 2, 3, 4, 3, 'PT50M')},
    ]

    _home_all = [
        ('p-home', '1'), ('p-h2', '2'), ('p-h3', '3'),
        ('p-h4', '4'), ('p-h5', '5'), ('p-h6', '6'),
    ]
    _away_all = [
        ('p-away', '11'), ('p-a2', '12'), ('p-a3', '13'),
        ('p-a4', '14'), ('p-a5', '15'), ('p-a6', '16'),
    ]

    def _roster_payload(fixture_id):
        fid = str(fixture_id)
        if fid.startswith('easl-'):
            opp_id = 'easl-eastern' if fid == 'easl-eastern' else 'easl-away'
            rows = []
            for idx in range(1, 7):
                rows.append({
                    'personId': f'ep-h{idx}',
                    'entityId': 'easl-home',
                    'starter': idx <= 5,
                    'participated': True,
                    'bib': str(idx),
                })
                rows.append({
                    'personId': f'ep-a{idx}',
                    'entityId': opp_id,
                    'starter': idx <= 5,
                    'participated': True,
                    'bib': str(10 + idx),
                })
            return {'data': rows}
        if fid == FINISHED_2_ID:
            home_starters = {'p-h2', 'p-h3', 'p-h4', 'p-h5', 'p-h6'}
        else:
            home_starters = {'p-home', 'p-h2', 'p-h3', 'p-h4', 'p-h5'}
        away_starters = {'p-away', 'p-a2', 'p-a3', 'p-a4', 'p-a5'}
        rows = []
        for pid, num in _home_all:
            rows.append({
                'personId': pid,
                'entityId': HOME_ID,
                'starter': pid in home_starters,
                'participated': (fid != FINISHED_2_ID) or (pid != 'p-home'),
                'bib': num,
            })
        for pid, num in _away_all:
            rows.append({
                'personId': pid,
                'entityId': AWAY_ID,
                'starter': pid in away_starters,
                'participated': True,
                'bib': num,
            })
        return {'data': rows}

    def _pbp_for(fixture_id):
        fid = str(fixture_id)
        if fid.startswith('easl-'):
            opp_id = 'easl-eastern' if fid == 'easl-eastern' else 'easl-away'
            return {
                'data': [
                    {'periodId': 1, 'clock': 'PT10M00S', 'eventType': 'period', 'subType': 'start', 'entityId': None, 'personId': None, 'success': 0, 'options': None},
                    {'periodId': 1, 'clock': 'PT08M00S', 'eventType': '2pt', 'subType': 'jump', 'entityId': 'easl-home', 'personId': 'ep-h1', 'success': 1, 'options': None},
                    {'periodId': 1, 'clock': 'PT05M00S', 'eventType': 'substitution', 'subType': 'out', 'entityId': 'easl-home', 'personId': 'ep-h1', 'success': 0, 'options': None},
                    {'periodId': 1, 'clock': 'PT05M00S', 'eventType': 'substitution', 'subType': 'in', 'entityId': 'easl-home', 'personId': 'ep-h6', 'success': 0, 'options': None},
                    {'periodId': 1, 'clock': 'PT03M00S', 'eventType': '3pt', 'subType': 'jump', 'entityId': opp_id, 'personId': 'ep-a1', 'success': 1, 'options': None},
                    {'periodId': 1, 'clock': 'PT00M00S', 'eventType': 'period', 'subType': 'end', 'entityId': None, 'personId': None, 'success': 0, 'options': None},
                ],
            }
        if fid == FINISHED_2_ID:
            # Game 2: p-home does NOT play; p-h2..p-h6 play full 12:00, away subs p-a6 for p-away at 6:00
            return {
                'data': [
                    {'periodId': 1, 'clock': 'PT12M00S', 'eventType': 'period', 'subType': 'start', 'entityId': None, 'personId': None, 'success': 0, 'options': None},
                    {'periodId': 1, 'clock': 'PT10M00S', 'eventType': '2pt', 'subType': 'jump', 'entityId': HOME_ID, 'personId': 'p-h2', 'success': 1, 'options': {'pointsInThePaint': True}},
                    {'periodId': 1, 'clock': 'PT09M00S', 'eventType': '3pt', 'subType': 'jump', 'entityId': AWAY_ID, 'personId': 'p-away', 'success': 1, 'options': None},
                    {'periodId': 1, 'clock': 'PT06M00S', 'eventType': 'substitution', 'subType': 'out', 'entityId': AWAY_ID, 'personId': 'p-away', 'success': 0, 'options': None},
                    {'periodId': 1, 'clock': 'PT06M00S', 'eventType': 'substitution', 'subType': 'in', 'entityId': AWAY_ID, 'personId': 'p-a6', 'success': 0, 'options': None},
                    {'periodId': 1, 'clock': 'PT04M00S', 'eventType': '3pt', 'subType': 'jump', 'entityId': HOME_ID, 'personId': 'p-h6', 'success': 1, 'options': None},
                    {'periodId': 1, 'clock': 'PT02M00S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': AWAY_ID, 'personId': 'p-a6', 'success': 0, 'options': None},
                    {'periodId': 1, 'clock': 'PT00M00S', 'eventType': 'period', 'subType': 'end', 'entityId': None, 'personId': None, 'success': 0, 'options': None},
                ],
            }
        # Game 1 (and playoff): p-home starts, subs out for p-h6 at 6:00; p-away subs out for p-a6 at 6:00
        return {
            'data': [
                {'periodId': 1, 'clock': 'PT12M00S', 'eventType': 'period', 'subType': 'start', 'entityId': None, 'personId': None, 'success': 0, 'options': None},
                {'periodId': 1, 'clock': 'PT10M00S', 'eventType': '2pt', 'subType': 'layup', 'entityId': HOME_ID, 'personId': 'p-home', 'success': 1, 'options': {'fastBreak': True}},
                {'periodId': 1, 'clock': 'PT09M00S', 'eventType': 'turnover', 'subType': 'badPass', 'entityId': AWAY_ID, 'personId': 'p-away', 'success': 0, 'options': None},
                {'periodId': 1, 'clock': 'PT08M00S', 'eventType': '3pt', 'subType': 'jump', 'entityId': HOME_ID, 'personId': 'p-h2', 'success': 1, 'options': {'fromTurnover': True}},
                {'periodId': 1, 'clock': 'PT06M00S', 'eventType': 'substitution', 'subType': 'out', 'entityId': HOME_ID, 'personId': 'p-home', 'success': 0, 'options': None},
                {'periodId': 1, 'clock': 'PT06M00S', 'eventType': 'substitution', 'subType': 'in', 'entityId': HOME_ID, 'personId': 'p-h6', 'success': 0, 'options': None},
                {'periodId': 1, 'clock': 'PT06M00S', 'eventType': 'substitution', 'subType': 'out', 'entityId': AWAY_ID, 'personId': 'p-away', 'success': 0, 'options': None},
                {'periodId': 1, 'clock': 'PT06M00S', 'eventType': 'substitution', 'subType': 'in', 'entityId': AWAY_ID, 'personId': 'p-a6', 'success': 0, 'options': None},
                {'periodId': 1, 'clock': 'PT04M00S', 'eventType': '2pt', 'subType': 'jump', 'entityId': AWAY_ID, 'personId': 'p-a6', 'success': 1, 'options': None},
                {'periodId': 1, 'clock': 'PT02M00S', 'eventType': '2pt', 'subType': 'jump', 'entityId': HOME_ID, 'personId': 'p-h6', 'success': 1, 'options': None},
                {'periodId': 1, 'clock': 'PT00M00S', 'eventType': 'period', 'subType': 'end', 'entityId': None, 'personId': None, 'success': 0, 'options': None},
            ],
        }

    communicator.Communicator.get_season_team_totals = staticmethod(
        lambda org_id, _season_id: [] if str(org_id) == SYNERGY_EASL_ORGANIZATION_ID else list(_plg_totals)
    )
    communicator.Communicator.get_season_team_periods = staticmethod(
        lambda org_id, _season_id: [] if str(org_id) == SYNERGY_EASL_ORGANIZATION_ID else list(_plg_periods)
    )
    communicator.Communicator.get_game_play_by_play_synergy = staticmethod(
        lambda _org_id, fixture_id, *_a, **_k: _pbp_for(fixture_id)
    )
    communicator.Communicator.get_fixture_roster_synergy = staticmethod(
        lambda _org_id, fixture_id, *_a, **_k: _roster_payload(fixture_id)
    )
    communicator.Communicator.get_game_player_stats_synergy = staticmethod(
        lambda _org_id, fixture_id, *_a, **_k: _roster_payload(fixture_id)
    )
    communicator.Communicator.get_fixture_live_summary = staticmethod(
        lambda _org_id, fixture_id, *_a, **_k: (
            {'data': [{'status': {'periodId': 1}, 'clock': {'main': 'PT11M50S'}}]}
            if str(fixture_id) == PENDING_LIVE_ID
            else (
                {'data': [{'status': {'periodId': 1}, 'clock': {'main': 'PT12M00S'}}]}
                if str(fixture_id) == PENDING_UNMOVED_ID
                else {'data': []}
            )
        )
    )


def _prepare_auth(port):
    import tempfile

    from tests.e2e.auth_env import E2E_SESSION_SECRET

    handle, path = tempfile.mkstemp(prefix='splashboard-e2e-auth-', suffix='.sqlite')
    os.close(handle)
    cache_handle, cache_path = tempfile.mkstemp(prefix='splashboard-e2e-season-cache-', suffix='.sqlite')
    os.close(cache_handle)
    os.environ['SESSION_SECRET'] = E2E_SESSION_SECRET
    os.environ['AUTH_DB_PATH'] = path
    os.environ['SEASON_CACHE_DB_PATH'] = cache_path
    os.environ['PUBLIC_BASE_URL'] = f'http://127.0.0.1:{port}'
    os.environ['FLY_APP_NAME'] = ''


def main(port):
    apply_patches()
    _prepare_auth(port)
    import uvicorn
    import app  # noqa: F401
    uvicorn.run(app.server, host='127.0.0.1', port=int(port), log_level='warning')


if __name__ == '__main__':
    main(sys.argv[1])
