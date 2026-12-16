# -*- coding: utf-8 -*-
import json
import pandas as pd
import numpy as np
from domain.clocks import clock_to_seconds
from synergy_inbounder.possessions import annotate_possessions, lineup_credit_moves
from synergy_inbounder.settings import LOGGER

def process_lineup_pbp(df, starter_dict):
    if df.empty:
        return
    df.reset_index(drop=True, inplace=True)

    for t in starter_dict.keys():
        df[t] = None
        df.at[0, t] = starter_dict[t]
        for i in range(1, len(df)):
            if df.at[i, 'eventType'] == 'substitution' and df.at[i, 'entityId'] == t:
                lineup = list(df.at[i-1, t])
                if df.at[i, 'subType'] == 'in':
                    if df.at[i, 'personId'] in lineup:
                        df.at[i, 'ERROR'] = 'ERROR'
                    else:
                        lineup.append(df.at[i, 'personId'])
                elif df.at[i, 'subType'] == 'out':
                    if df.at[i, 'personId'] not in lineup:
                        df.at[i, 'ERROR'] = 'ERROR'
                    else:
                        lineup.remove(df.at[i, 'personId'])
                df.at[i, t] = list(set(lineup))
            else:
                df.at[i, t] = list(df.at[i-1, t])

def _parsed_option(raw):
    """Parse one ``options`` cell once. ``None`` when it carries no flags."""
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text or text == 'null':
            return None
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            return None
    if isinstance(raw, (dict, list, tuple)):
        return raw
    return None


def _flag_from_parsed(parsed, name):
    if isinstance(parsed, dict):
        return bool(parsed.get(name))
    if isinstance(parsed, (list, tuple)):
        for item in parsed:
            if item == name:
                return True
            if isinstance(item, dict) and (item.get('name') == name or item.get(name) is True):
                return True
    return False


def _option_on(raw, name):
    return _flag_from_parsed(_parsed_option(raw), name)


def _flagged_points(event, made, flag):
    shot = made & flag
    return np.select(
        [shot & (event == '2pt'), shot & (event == '3pt'), shot & (event == 'freeThrow')],
        [2, 3, 1],
        default=0,
    )


_POSS_MOVE_COLUMNS = ('POSS', 'Opp_POSS')
_FT_MOVE_COLUMNS = (
    '1M', '1A', 'PTS', 'PIP', 'SCP', 'FBP', 'POT',
    'Opp_1M', 'Opp_1A', 'Opp_PTS', 'Opp_PIP', 'Opp_SCP', 'Opp_FBP', 'Opp_POT',
)


def _move_credit(frame, moves, columns):
    for source, destination in moves:
        for column in columns:
            frame.at[destination, column] = frame.at[destination, column] + frame.at[source, column]
            frame.at[source, column] = 0


def process_lineup_stats(df):
    if df is None or df.empty or 'clock' not in df.columns or 'periodId' not in df.columns:
        return {}
    lineup_df = df.copy()
    clock_sec = pd.to_numeric(lineup_df['clock'].map(clock_to_seconds), errors='coerce')
    period_next = lineup_df['periodId'].shift(-1)
    same_period = lineup_df['periodId'] == period_next
    delta = (clock_sec - clock_sec.shift(-1)).fillna(0.0)
    duration = pd.Series(0.0, index=lineup_df.index, dtype=float)
    duration.loc[same_period] = delta.loc[same_period]
    lineup_df['duration'] = duration

    event = lineup_df['eventType']
    entity = lineup_df['entityId']
    subtype = lineup_df['subType']
    made = lineup_df['success'] == 1
    annotated = annotate_possessions(lineup_df)
    poss_end = annotated['poss_end'].fillna(False)
    poss_team = annotated['poss_team_id']
    poss_moves, ft_moves = lineup_credit_moves(annotated)

    lineup_df_dict = dict()
    for t in entity.dropna().unique():
        if t not in lineup_df.columns:
            continue
        is_team = entity == t
        is_opp = entity.notna() & (entity != t)

        lineup_df['POSS'] = (poss_end & (poss_team == t)).astype(int)
        lineup_df['2M'] = (is_team & (event == '2pt') & made).astype(int)
        lineup_df['2A'] = (is_team & (event == '2pt')).astype(int)
        lineup_df['3M'] = (is_team & (event == '3pt') & made).astype(int)
        lineup_df['3A'] = (is_team & (event == '3pt')).astype(int)
        lineup_df['1M'] = (is_team & (event == 'freeThrow') & made).astype(int)
        lineup_df['1A'] = (is_team & (event == 'freeThrow')).astype(int)

        lineup_df['OR'] = np.where(is_team & (event == 'rebound') & (subtype == 'offensive'), 1, np.nan)
        lineup_df['DR'] = np.where(is_team & (event == 'rebound') & (subtype == 'defensive'), 1, np.nan)
        lineup_df['REB'] = np.where(is_team & (event == 'rebound'), 1, np.nan)
        lineup_df['AST'] = np.where(is_team & (event == 'assist'), 1, np.nan)
        lineup_df['TOV'] = np.where(is_team & (event == 'turnover'), 1, np.nan)
        lineup_df['STL'] = np.where(is_team & (event == 'steal'), 1, np.nan)
        lineup_df['BLK'] = np.where(is_team & (event == 'block'), 1, np.nan)
        lineup_df['PF'] = np.where(is_team & (event == 'foul') & (subtype != 'drawn'), 1, np.nan)
        lineup_df['FD'] = np.where(is_team & (event == 'foul') & (subtype == 'drawn'), 1, np.nan)
        lineup_df['PTS'] = 2 * lineup_df['2M'] + 3 * lineup_df['3M'] + lineup_df['1M']
        if 'options' not in lineup_df.columns:
            lineup_df['options'] = None
        option_values = lineup_df['options']
        for column, flag_name in (
            ('PIP', 'pointsInThePaint'),
            ('SCP', 'secondChance'),
            ('FBP', 'fastBreak'),
            ('POT', 'fromTurnover'),
        ):
            flag = option_values.map(lambda raw, name=flag_name: _option_on(raw, name))
            lineup_df[column] = _flagged_points(event, made & is_team, flag)
            lineup_df['Opp_' + column] = _flagged_points(event, made & is_opp, flag)

        lineup_df['Opp_POSS'] = (poss_end & poss_team.notna() & (poss_team != t)).astype(int)
        lineup_df['Opp_2M'] = (is_opp & (event == '2pt') & made).astype(int)
        lineup_df['Opp_2A'] = (is_opp & (event == '2pt')).astype(int)
        lineup_df['Opp_3M'] = (is_opp & (event == '3pt') & made).astype(int)
        lineup_df['Opp_3A'] = (is_opp & (event == '3pt')).astype(int)
        lineup_df['Opp_1M'] = (is_opp & (event == 'freeThrow') & made).astype(int)
        lineup_df['Opp_1A'] = (is_opp & (event == 'freeThrow')).astype(int)
        lineup_df['Opp_PTS'] = 2 * lineup_df['Opp_2M'] + 3 * lineup_df['Opp_3M'] + lineup_df['Opp_1M']
        lineup_df['Opp_OR'] = np.where(is_opp & (event == 'rebound') & (subtype == 'offensive'), 1, np.nan)
        lineup_df['Opp_DR'] = np.where(is_opp & (event == 'rebound') & (subtype == 'defensive'), 1, np.nan)
        lineup_df['Opp_REB'] = np.where(is_opp & (event == 'rebound'), 1, np.nan)
        lineup_df['Opp_AST'] = np.where(is_opp & (event == 'assist'), 1, np.nan)
        lineup_df['Opp_TOV'] = np.where(is_opp & (event == 'turnover'), 1, np.nan)
        lineup_df['Opp_STL'] = np.where(is_opp & (event == 'steal'), 1, np.nan)
        lineup_df['Opp_BLK'] = np.where(is_opp & (event == 'block'), 1, np.nan)
        lineup_df['Opp_PF'] = np.where(is_opp & (event == 'foul') & (subtype != 'drawn'), 1, np.nan)
        lineup_df['Opp_FD'] = np.where(is_opp & (event == 'foul') & (subtype == 'drawn'), 1, np.nan)
        _move_credit(lineup_df, poss_moves, _POSS_MOVE_COLUMNS)
        _move_credit(lineup_df, ft_moves, _FT_MOVE_COLUMNS)

        lineup_df[t] = lineup_df[t].apply(lambda x: json.dumps(sorted(list(x))) if isinstance(x, (list, tuple, set)) else None)
        col_list = [t, 'duration', 'POSS', 'Opp_POSS', '2M', '2A', '3M', '3A', '1M', '1A',
                    'OR', 'DR', 'REB', 'AST', 'TOV', 'STL', 'BLK', 'PF', 'FD', 'PTS',
                    'PIP', 'SCP', 'FBP', 'POT', 'Opp_PTS', 'Opp_2M', 'Opp_2A', 'Opp_3M', 'Opp_3A',
                    'Opp_1M', 'Opp_1A', 'Opp_OR', 'Opp_DR', 'Opp_REB', 'Opp_AST', 'Opp_TOV',
                    'Opp_STL', 'Opp_BLK', 'Opp_PF', 'Opp_FD', 'Opp_PIP', 'Opp_SCP', 'Opp_FBP', 'Opp_POT']
        lineup_df_t = lineup_df[col_list]

        team_lineup_df = lineup_df_t.groupby(t, as_index=False).sum(min_count=1)
        team_lineup_df[t] = team_lineup_df[t].apply(json.loads)
        lineup_df_dict[t] = team_lineup_df[team_lineup_df['duration'] > 0]

    return lineup_df_dict
