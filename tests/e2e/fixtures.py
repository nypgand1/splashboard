import pandas as pd

HOME = 'Taipei Fubon Braves'
AWAY = 'Formosa Dreamers'
HOME_ID = 'home-id'
AWAY_ID = 'away-id'
VENUE_ID = 'venue-id'
VENUE = 'Taipei Arena'

LIVE_ID = 'live-regular'
PENDING_ID = 'pending-regular'
PENDING_LIVE_ID = 'pending-tipoff'
PENDING_UNMOVED_ID = 'pending-unmoved'
UPCOMING_ID = 'up-playoff'
FINISHED_ID = 'fin-regular'
FINISHED_2_ID = 'fin-regular-2'
ABANDONED_ID = 'abd-regular'
CANCELLED_ID = 'can-regular'
FINISHED_PLAYOFF_ID = 'fin-playoff'

PLAYER_COLS = [
    '#', 'Player', 'S', 'Min', '+/-',
    '2M', '2A', '2FG%', '3M', '3A', '3FG%',
    'FTM', 'FTA', 'FT%', 'OR', 'DR', 'REB',
    'AST', 'TO', 'ST', 'BS', 'PF', 'FD', 'PTS',
    'eFG%', 'USG%', 'PM',
]


def id_table():
    return {
        HOME_ID: HOME,
        AWAY_ID: AWAY,
        VENUE_ID: VENUE,
        'p-home': 'Lin',
        'p-h2': 'Wu',
        'p-h3': 'Ho',
        'p-h4': 'Kuo',
        'p-h5': 'Yeh',
        'p-h6': 'Tsai',
        'p-away': 'Chen',
        'p-a2': 'Liu',
        'p-a3': 'Chang',
        'p-a4': 'Wang',
        'p-a5': 'Chou',
        'p-a6': 'Liao',
    }


def status_for(game_id):
    return {
        LIVE_ID: 'IN_PROGRESS',
        PENDING_ID: 'PENDING',
        PENDING_LIVE_ID: 'PENDING',
        PENDING_UNMOVED_ID: 'PENDING',
        UPCOMING_ID: 'SCHEDULED',
        FINISHED_ID: 'FINISHED',
        FINISHED_2_ID: 'CONFIRMED',
        ABANDONED_ID: 'ABANDONED',
        CANCELLED_ID: 'CANCELLED',
        FINISHED_PLAYOFF_ID: 'CONFIRMED',
    }.get(game_id, 'FINISHED')


def season_df():
    rows = [
        {
            'startTimeLocal': '2026-03-01T19:00:00',
            'fixtureId': LIVE_ID,
            'fixtureType': 'REGULAR',
            'venueId': VENUE_ID,
            'status': 'IN_PROGRESS',
            'teamIdHome': HOME_ID,
            'teamScoreHome': 40,
            'teamIdAway': AWAY_ID,
            'teamScoreAway': 38,
        },
        {
            'startTimeLocal': '2026-05-30T17:00:00',
            'fixtureId': UPCOMING_ID,
            'fixtureType': 'PLAYOFF',
            'venueId': VENUE_ID,
            'status': 'SCHEDULED',
            'teamIdHome': HOME_ID,
            'teamScoreHome': None,
            'teamIdAway': AWAY_ID,
            'teamScoreAway': None,
        },
        {
            'startTimeLocal': '2026-01-15T19:00:00',
            'fixtureId': FINISHED_ID,
            'fixtureType': 'REGULAR',
            'venueId': VENUE_ID,
            'status': 'FINISHED',
            'teamIdHome': HOME_ID,
            'teamScoreHome': 88,
            'teamIdAway': AWAY_ID,
            'teamScoreAway': 79,
        },
        {
            'startTimeLocal': '2026-01-08T19:00:00',
            'fixtureId': FINISHED_2_ID,
            'fixtureType': 'REGULAR',
            'venueId': VENUE_ID,
            'status': 'CONFIRMED',
            'teamIdHome': HOME_ID,
            'teamScoreHome': 84,
            'teamIdAway': AWAY_ID,
            'teamScoreAway': 80,
        },
        {
            'startTimeLocal': '2026-01-20T19:00:00',
            'fixtureId': ABANDONED_ID,
            'fixtureType': 'REGULAR',
            'venueId': VENUE_ID,
            'status': 'ABANDONED',
            'teamIdHome': HOME_ID,
            'teamScoreHome': 12,
            'teamScoreAway': 10,
            'teamIdAway': AWAY_ID,
        },
        {
            'startTimeLocal': '2026-01-10T19:00:00',
            'fixtureId': CANCELLED_ID,
            'fixtureType': 'REGULAR',
            'venueId': VENUE_ID,
            'status': 'CANCELLED',
            'teamIdHome': HOME_ID,
            'teamScoreHome': None,
            'teamIdAway': AWAY_ID,
            'teamScoreAway': None,
        },
        {
            'startTimeLocal': '2026-02-01T19:00:00',
            'fixtureId': FINISHED_PLAYOFF_ID,
            'fixtureType': 'PLAYOFF',
            'venueId': VENUE_ID,
            'status': 'CONFIRMED',
            'teamIdHome': HOME_ID,
            'teamScoreHome': 90,
            'teamIdAway': AWAY_ID,
            'teamScoreAway': 85,
        },
        {
            'startTimeLocal': '2026-03-01T21:00:00',
            'fixtureId': PENDING_ID,
            'fixtureType': 'REGULAR',
            'venueId': VENUE_ID,
            'status': 'PENDING',
            'teamIdHome': HOME_ID,
            'teamScoreHome': None,
            'teamIdAway': AWAY_ID,
            'teamScoreAway': None,
        },
        {
            'startTimeLocal': '2026-03-01T22:00:00',
            'fixtureId': PENDING_LIVE_ID,
            'fixtureType': 'REGULAR',
            'venueId': VENUE_ID,
            'status': 'PENDING',
            'teamIdHome': HOME_ID,
            'teamScoreHome': None,
            'teamIdAway': AWAY_ID,
            'teamScoreAway': None,
        },
        {
            'startTimeLocal': '2026-03-01T22:30:00',
            'fixtureId': PENDING_UNMOVED_ID,
            'fixtureType': 'REGULAR',
            'venueId': VENUE_ID,
            'status': 'PENDING',
            'teamIdHome': HOME_ID,
            'teamScoreHome': None,
            'teamIdAway': AWAY_ID,
            'teamScoreAway': None,
        },
    ]
    return pd.DataFrame(rows)


def _split(frame):
    return frame.to_json(orient='split')


REPORT_HOME_PLAYERS = (
    'Lin', 'WuMing', 'HoKai', 'KuoWei', 'YehAn', 'HsuPo', 'TsaiYu', 'HuangBo',
)
REPORT_AWAY_PLAYERS = (
    'Chen', 'LiuJun', 'ChangYi', 'WangHao', 'ChouWei', 'LiaoAn', 'FangYu', 'TsaoBo',
)


def _player_frame(name, starter, plus_minus):
    row = {col: 0 for col in PLAYER_COLS}
    row.update({
        '#': 1,
        'Player': name,
        'S': '1' if starter else '',
        'Min': '20:00',
        '+/-': plus_minus,
        'PTS': 10,
        '2M': 3,
        '2A': 5,
        '2FG%': '.600',
        '3M': 1,
        '3A': 3,
        '3FG%': '.330',
        'FTM': 2,
        'FTA': 2,
        'FT%': '1.000',
        'OR': 1,
        'DR': 2,
        'REB': 3,
        'AST': 2,
        'TO': 1,
        'ST': 1,
        'BS': 0,
        'PF': 2,
        'FD': 1,
        'eFG%': '50%',
        'USG%': '20%',
        'PM': plus_minus,
    })
    return pd.DataFrame([row])


def _player_book(names, plus_minus=5):
    frames = []
    for index, name in enumerate(names):
        frame = _player_frame(name, index == 0, plus_minus - index)
        frame.loc[0, '#'] = index + 1
        frames.append(frame)
    return pd.concat(frames, ignore_index=True)


class FakeReport:
    def get_period_team_pts_df(self):
        return pd.DataFrame({'Team': [HOME, AWAY], '1Q': [20, 18], '2Q': [22, 19]})

    def get_period_team_fouls_df(self):
        return pd.DataFrame({'Team': [HOME, AWAY], '1Q': [2, 3]})

    def get_period_team_timeout_df(self):
        return pd.DataFrame({'Team': [HOME, AWAY], '1Q': [1, 0]})

    def get_team_advance_stats_df(self):
        return pd.DataFrame({'Team': [HOME, AWAY], 'Pace': [70.0, 68.0]})

    def get_team_advanced_df(self):
        return pd.DataFrame({
            'Team': [HOME, AWAY],
            'PPP': ['1.10', '1.00'],
            'AS/TO': ['1.50', '1.00'],
            'AST%': ['62.5%', '40.0%'],
            '3P-R': ['40.0%', '30.0%'],
            'TS%': ['55.0%', '48.0%'],
        })

    def get_team_stats_df(self):
        data = {'Team': [HOME, AWAY], 'PTS': [88, 79], 'Min': ['40:00', '40:00']}
        for index in range(18):
            data[f'S{index}'] = [index, index + 1]
        return pd.DataFrame(data)

    def get_team_key_stats_df(self):
        return pd.DataFrame({'Team': [HOME, AWAY], 'PIP': [20, 18]})

    def get_player_stats_json_dict(self):
        home = _player_book(REPORT_HOME_PLAYERS, 5)
        home.loc[home.index[-1], '#'] = 0
        away = _player_book(REPORT_AWAY_PLAYERS, -3)
        away.loc[0, '2M'] = ''
        away.loc[0, '2A'] = 4
        away.loc[0, '2FG%'] = '.000'
        away.loc[0, '3M'] = ''
        away.loc[0, '3A'] = 2
        away.loc[0, '3FG%'] = '.000'
        away.loc[0, 'FTM'] = ''
        away.loc[0, 'FTA'] = 1
        away.loc[0, 'FT%'] = '.000'
        away.loc[0, 'eFG%'] = '0.0%'
        return {
            HOME: _split(home),
            AWAY: _split(away),
        }

    def get_player_box_score_summary_json_dict(self):
        def _summary_pair(plus_minus, pts, opp_pts, or_team, dr_team, to_team):
            coaches = {col: None for col in PLAYER_COLS}
            coaches.update({
                '#': 'TEAM / COACHES',
                'Player': '',
                'S': '',
                'OR': or_team,
                'DR': dr_team,
                'REB': (or_team or 0) + (dr_team or 0) or None,
                'TO': to_team,
                'PF': None,
            })
            total = {col: 0 for col in PLAYER_COLS}
            total.update({
                '#': 'TOTAL',
                'Player': '',
                'S': '',
                'Min': '200:00',
                '+/-': plus_minus,
                '2M': 24,
                '2A': 40,
                '2FG%': '.600',
                '3M': 8,
                '3A': 24,
                '3FG%': '.333',
                'FTM': 16,
                'FTA': 16,
                'FT%': '1.000',
                'OR': 9,
                'DR': 18,
                'REB': 27,
                'AST': 16,
                'TO': 10,
                'ST': 8,
                'BS': 0,
                'PF': 16,
                'FD': 8,
                'PTS': pts,
                'eFG%': '50.0%',
                'USG%': None,
                'PM': f'{pts}-{opp_pts}',
            })
            return [coaches, total]

        return {
            HOME: _summary_pair(9, 88, 79, 1, None, 0),
            AWAY: _summary_pair(-9, 79, 88, None, 2, 1),
        }

    def box_score_period_chips(self):
        return [
            {'label': 'All', 'value': 'all'},
            {'label': '1Q', 'value': '1'},
            {'label': '1H', 'value': 'h1'},
        ]

    def box_score_slice_json(self):
        teams = [HOME, AWAY]
        one = {
            't_adv_df': _split(pd.DataFrame({'Team': teams, 'Pace': [90.0, 90.0]})),
            'adv_df': _split(pd.DataFrame({
                'Team': teams, 'PPP': ['1.20', '1.00'], 'AS/TO': ['1.20', '0.80'], 'AST%': ['50.0%', '25.0%'], '3P-R': ['33.0%', '25.0%'], 'TS%': ['52.0%', '47.0%'],
            })),
            't_df': _split(pd.DataFrame({'Team': teams, 'PTS': [41, 33], 'Min': ['12:00', '12:00']})),
            'k_df': _split(pd.DataFrame({'Team': teams, 'PIP': [9, 8]})),
            'p_df_dict': self.get_player_stats_json_dict(),
            'p_summary_dict': {},
        }
        return {'1': one, 'h1': one}

    def get_play_by_play_df(self):
        return pd.DataFrame([
            {
                'timestamp': '2026-01-15T19:00:01',
                'sequence': 1,
                'periodId': 1,
                'clock': '9:59',
                'Team': HOME,
                'Player': 'Lin',
                'eventType': 'shot',
                'subType': '2pt',
                'success': True,
                'scores': '2-0',
            },
            {
                'timestamp': '2026-01-15T19:00:02',
                'sequence': 2,
                'periodId': 1,
                'clock': '9:40',
                'entityId': HOME_ID,
                'personId': 'p-home',
                'Team': HOME,
                'Player': 'Lin',
                'shirtNumber': '7',
                'eventType': '2pt',
                'subType': 'jumpshot',
                'success': True,
                'x': 6,
                'y': 50,
                'scores': '2-0',
            },
            {
                'timestamp': '2026-01-15T19:00:03',
                'sequence': 3,
                'periodId': 1,
                'clock': '9:20',
                'entityId': HOME_ID,
                'personId': 'p-home',
                'Team': HOME,
                'Player': 'Lin',
                'shirtNumber': '7',
                'eventType': '2pt',
                'success': True,
                'x': 6,
                'y': 50,
                'scores': '4-0',
            },
            {
                'timestamp': '2026-01-15T19:00:04',
                'sequence': 4,
                'periodId': 1,
                'clock': '9:00',
                'entityId': HOME_ID,
                'personId': 'p-home',
                'Team': HOME,
                'Player': 'Lin',
                'shirtNumber': '7',
                'eventType': '2pt',
                'success': False,
                'x': 6,
                'y': 50,
                'scores': '4-0',
            },
            {
                'timestamp': '2026-01-15T19:20:01',
                'sequence': 5,
                'periodId': 2,
                'clock': '8:00',
                'entityId': AWAY_ID,
                'personId': 'p-away',
                'Team': AWAY,
                'Player': 'Chen',
                'shirtNumber': '9',
                'eventType': '3pt',
                'success': False,
                'x': 94,
                'y': 50,
                'scores': '4-0',
            },
        ])

    def get_all_lineup_stats_json_dict(self, sizes=(5,)):
        home_rows = [
            {'Lineup': f'Lin-{i}', 'PTS': 10 - i, 'Min': '8:21', '2M': 1, '2A': 2, '2FG%': '.500', 'PIP': 4}
            for i in range(40)
        ]
        away_rows = [
            {'Lineup': f'Chen-{i}', 'PTS': 8 - i, 'Min': '7:10', '2M': 1, '2A': 2, '2FG%': '.500', 'PIP': 2}
            for i in range(8)
        ]
        payload = {}
        for size in sizes:
            payload[str(size)] = {
                HOME: _split(pd.DataFrame(home_rows)),
                AWAY: _split(pd.DataFrame(away_rows)),
            }
        return payload

    def get_lineup_stats_json_dict(self, lineup_size=5):
        return self.get_all_lineup_stats_json_dict(sizes=(lineup_size,))[str(lineup_size)]

    def get_matchup_payload(self, home_team_id=None, away_team_id=None):
        return {
            'home_id': str(home_team_id or HOME_ID),
            'away_id': str(away_team_id or AWAY_ID),
            'pairs': [{
                'id': 'lin-wu|chen-liu',
                'home_name': 'Lin-Wu',
                'away_name': 'Chen-Liu',
                'duration': 125,
                'home': {'PTS': 2, 'POSS': 1, '2M': 1, '2A': 1},
                'away': {'PTS': 0, 'POSS': 0},
            }],
        }

    def get_rotation_payload(self, home_team_id=None, away_team_id=None, live=False, season_id=None):
        return {
            'periods': [{'id': 1, 'label': '1Q', 'seconds': 120, 'start': 0.0, 'end': 120.0}],
            'buckets': [
                {'periodId': 1, 'period_label': '1Q', 'minute': 0, 'label': '1Q', 'start': 0.0, 'end': 60.0},
                {'periodId': 1, 'period_label': '1Q', 'minute': 1, 'label': '1Q', 'start': 60.0, 'end': 120.0},
            ],
            'teams': [
                {
                    'team_id': home_team_id or HOME_ID,
                    'team_name': HOME,
                    'side': 'home',
                    'players': [{'label': '#7 Lin', 'stints': [{'start': 0.0, 'end': 60.0}]}],
                },
                {
                    'team_id': away_team_id or AWAY_ID,
                    'team_name': AWAY,
                    'side': 'away',
                    'players': [{'label': '#9 Chen', 'stints': [{'start': 60.0, 'end': 120.0}]}],
                },
            ],
            'margin': [{'t': 0.0, 'margin': 0}, {'t': 120.0, 'margin': 4}],
            'runs': [{'side': 'home', 'home_pts': 10, 'away_pts': 2, 'start': 0.0, 'end': 60.0, 'delta': 8}],
        }

