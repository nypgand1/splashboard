# -*- coding: utf-8 -*-
"""Basketball counting sums, shooting percentages, efficiency rates, and PBP flag splits."""
import pandas as pd

from domain.periods import filter_periods
from synergy_inbounder.pre_processing_func import _flag_from_parsed, _parsed_option

TEAM_COUNT_FIELDS = (
    'points', 'pointsAgainst', 'plusMinus',
    'pointsTwoMade', 'pointsTwoAttempted',
    'pointsThreeMade', 'pointsThreeAttempted',
    'freeThrowsMade', 'freeThrowsAttempted',
    'reboundsOffensive', 'reboundsDefensive', 'rebounds', 'reboundsDefensiveAgainst',
    'assists', 'turnovers', 'steals', 'blocks',
    'foulsTotal', 'foulsDrawn',
    'pointsInThePaintMade', 'pointsInThePaintAttempted', 'pointsInThePaint',
    'pointsSecondChanceMade', 'pointsSecondChanceAttempted', 'pointsSecondChance',
    'pointsFastBreak', 'pointsFromTurnover', 'pointsFromBench',
    'fieldGoalsMade', 'fieldGoalsAttempted',
    'reboundsTeamOffensive', 'reboundsTeamDefensive', 'reboundsTeamTotal',
    'turnoversTeam',
    'foulsCoachTechnical', 'foulsBenchTechnical', 'foulsCoachDisqualifying',
)

PLAYER_COUNT_FIELDS = (
    'plusMinus', 'plus', 'minus',
    'pointsTwoMade', 'pointsTwoAttempted',
    'pointsThreeMade', 'pointsThreeAttempted',
    'freeThrowsMade', 'freeThrowsAttempted',
    'reboundsOffensive', 'reboundsDefensive', 'rebounds',
    'assists', 'turnovers', 'steals', 'blocks',
    'foulsTotal', 'foulsDrawn', 'points',
)

RATE_FIELDS = (
    'pointsTwoPercentage', 'pointsThreePercentage', 'freeThrowsPercentage',
    'fieldGoalsEffectivePercentage',
)

FLAG_SPLITS = (
    ('SCP', 'secondChance', 'pointsSecondChance'),
    ('FBP', 'fastBreak', 'pointsFastBreak'),
    ('POT', 'fromTurnover', 'pointsFromTurnover'),
)
SPLIT_LEAVES = ('2M', '2A', '3M', '3A')


def as_nonneg_int(value):
    if value is None or value == '':
        return 0
    if isinstance(value, str) and not str(value).strip():
        return 0
    if isinstance(value, float) and pd.isna(value):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def num(value):
    if value is None:
        return 0.0
    try:
        if pd.isna(value):
            return 0.0
    except TypeError:
        pass
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def three_decimal_rate(rate):
    text = f'{float(rate):.3f}'
    if text.startswith('0'):
        return text[1:]
    return text


def shot_pct_display(made, attempted, pct=None):
    """Blank when A==0; .000 when A>0 and M==0. Three decimals, no leading zero."""
    attempted_n = as_nonneg_int(attempted)
    if attempted_n <= 0:
        return ''
    if as_nonneg_int(made) == 0:
        return '.000'
    if pct is not None and pd.notnull(pct):
        rate = float(pct) / 100.0
    else:
        rate = as_nonneg_int(made) / attempted_n
    return three_decimal_rate(rate)


def lineup_ppp_display(points, possessions):
    """Blank when POSS is 0. Two decimals, including 0.00."""
    poss_n = as_nonneg_int(possessions)
    if poss_n <= 0:
        return ''
    return f'{as_nonneg_int(points) / poss_n:.2f}'


def efg_pct_display(made2, attempted2, made3, attempted3, efg_val=None):
    """Blank when FGA==0; 0.0% when FGA>0 and (2M+3M)==0."""
    fga = as_nonneg_int(attempted2) + as_nonneg_int(attempted3)
    if fga <= 0:
        return ''
    made = as_nonneg_int(made2) + as_nonneg_int(made3)
    if made == 0:
        return '0.0%'
    if efg_val is not None and pd.notnull(efg_val):
        return f'{float(efg_val):0.1f}%'
    made3_n = as_nonneg_int(made3)
    return f'{100.0 * (made + 0.5 * made3_n) / fga:0.1f}%'


def rate_text(numer, denom, digits, scale=1, suffix=''):
    if pd.isnull(numer) or pd.isnull(denom) or denom == 0:
        return ''
    return f'{(scale * float(numer) / float(denom)):.{digits}f}{suffix}'


def true_shooting(points, fga, fta):
    """TS% = 100 * PTS / (2 * (FGA + 0.44 * FTA)). Blank when denominator is 0."""
    if pd.isnull(points) or pd.isnull(fga) or pd.isnull(fta):
        return ''
    denom = float(fga) + 0.44 * float(fta)
    if denom == 0:
        return ''
    return f'{100.0 * float(points) / (2.0 * denom):0.1f}%'


def pace_from_possessions(own_poss, opp_poss, duration_sec, reg_minutes, symmetric=True):
    """Pace normalized to regulation minutes (48 PLG / 40 EASL). None when duration <= 0."""
    if duration_sec is None or reg_minutes is None:
        return None
    try:
        seconds = float(duration_sec)
        minutes = float(reg_minutes)
    except (TypeError, ValueError):
        return None
    if seconds <= 0.0 or minutes <= 0.0:
        return None
    own = num(own_poss)
    opp = num(opp_poss)
    poss = 0.5 * (own + opp) if symmetric else own
    return minutes * 60.0 * poss / seconds


def format_signed_diff(on_text, off_text, kind):
    """Subtract rounded display values (On - Off) and return (formatted_text, numeric_diff).

    ``kind`` must be one of ``'rate1'``, ``'pct1'``, ``'ratio2'``, ``'prop3'``.
    Normalizes ``-0.0`` / ``-.000`` to unsigned zero (``0.0`` / ``0.0%`` / ``0.00`` / ``.000``).
    Returns ``('', None)`` when either input is blank or unparseable.
    """
    if on_text in ('', None) or off_text in ('', None):
        return '', None
    try:
        on_val = float(str(on_text).strip().rstrip('%'))
        off_val = float(str(off_text).strip().rstrip('%'))
    except (TypeError, ValueError):
        return '', None
    if kind == 'rate1':
        digits, suffix = 1, ''
    elif kind == 'pct1':
        digits, suffix = 1, '%'
    elif kind == 'ratio2':
        digits, suffix = 2, ''
    elif kind == 'prop3':
        digits, suffix = 3, ''
    else:
        raise ValueError(f'Unknown diff format kind: {kind!r}')
    diff = round(on_val - off_val, digits)
    if diff == 0.0:
        diff = 0.0
        if kind == 'prop3':
            return '.000', 0.0
        return f'{0.0:.{digits}f}{suffix}', 0.0
    sign = '+' if diff > 0 else '-'
    mag = abs(diff)
    if kind == 'prop3':
        text = f'{mag:.3f}'
        if mag < 1.0 and text.startswith('0'):
            return f'{sign}{text[1:]}', diff
        return f'{sign}{text}', diff
    return f'{sign}{mag:.{digits}f}{suffix}', diff


def sum_fields(rows, fields):
    summed = {}
    for field in fields:
        if field in rows.columns:
            summed[field] = float(pd.to_numeric(rows[field], errors='coerce').fillna(0).sum())
        else:
            summed[field] = 0
    return summed


def recompute_rates(row):
    two_m = num(row.get('pointsTwoMade'))
    two_a = num(row.get('pointsTwoAttempted'))
    three_m = num(row.get('pointsThreeMade'))
    three_a = num(row.get('pointsThreeAttempted'))
    ft_m = num(row.get('freeThrowsMade'))
    ft_a = num(row.get('freeThrowsAttempted'))
    fga = two_a + three_a
    row['fieldGoalsAttempted'] = fga
    row['fieldGoalsMade'] = two_m + three_m
    row['pointsTwoPercentage'] = (100.0 * two_m / two_a) if two_a else None
    row['pointsThreePercentage'] = (100.0 * three_m / three_a) if three_a else None
    row['freeThrowsPercentage'] = (100.0 * ft_m / ft_a) if ft_a else None
    row['fieldGoalsEffectivePercentage'] = (
        (100.0 * (two_m + 1.5 * three_m) / fga) if fga else None
    )
    row['usageRate'] = None
    return row


def shot_made(value):
    if value is True or value == 1:
        return True
    try:
        if pd.isna(value):
            return False
    except TypeError:
        return False
    try:
        return float(value) == 1.0
    except (TypeError, ValueError):
        return False


def flag_split_counts(pbp, entity_ids, period_ids):
    """2M/2A/3M/3A for SCP, FBP, and POT. Blank strings when play-by-play is missing."""
    keys = [prefix + leaf for prefix, _flag, _points in FLAG_SPLITS for leaf in SPLIT_LEAVES]
    entities = list(entity_ids)
    missing = pbp is None or len(pbp) == 0 or 'entityId' not in getattr(pbp, 'columns', [])
    if missing:
        return {entity: {key: '' for key in keys} for entity in entities}
    counts = {entity: {key: 0 for key in keys} for entity in entities}
    wanted = None
    if period_ids is not None:
        from domain.periods import period_id_value
        wanted = {int(pid) for pid in period_ids}
        periods = pbp['periodId'].tolist() if 'periodId' in pbp.columns else [None] * len(pbp)
    else:
        periods = None
    events = pbp['eventType'].tolist() if 'eventType' in pbp.columns else [None] * len(pbp)
    teams = pbp['entityId'].tolist()
    successes = pbp['success'].tolist() if 'success' in pbp.columns else [None] * len(pbp)
    options = pbp['options'].tolist() if 'options' in pbp.columns else [None] * len(pbp)
    for idx, (entity, event, success, raw_options) in enumerate(zip(teams, events, successes, options)):
        if entity not in counts or event not in ('2pt', '3pt'):
            continue
        if wanted is not None and period_id_value(periods[idx]) not in wanted:
            continue
        parsed = _parsed_option(raw_options)
        if not parsed:
            continue
        kind = '2' if event == '2pt' else '3'
        made = shot_made(success)
        bucket = counts[entity]
        for prefix, flag, _points in FLAG_SPLITS:
            if not _flag_from_parsed(parsed, flag):
                continue
            bucket[f'{prefix}{kind}A'] += 1
            if made:
                bucket[f'{prefix}{kind}M'] += 1
    return counts
