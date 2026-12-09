# -*- coding: utf-8 -*-
"""Pure On/Off and WOWY basketball calculations. No Dash and no HTTP."""
from domain.clocks import minutes_to_mmss
from domain.ids import player_sort_key, shirt_sort_key
from domain.lineups import add_sides, empty_side
from domain.rates import (
    as_nonneg_int,
    efg_pct_display,
    format_signed_diff,
    pace_from_possessions,
    rate_text,
    shot_pct_display,
    true_shooting,
)

LOW_SAMPLE_POSS_THRESHOLD = 20

METRIC_SPECS = {
    'min': {
        'key': 'min', 'header': 'Min', 'wowy_header': 'Min',
        'format_kind': 'min', 'split_mode': 'on_off', 'side': 'own',
        'polarity': 'neutral', 'poss_side': 'own',
    },
    'poss': {
        'key': 'poss', 'header': 'POSS', 'wowy_header': 'POSS',
        'format_kind': 'int', 'split_mode': 'on_off', 'side': 'own',
        'polarity': 'neutral', 'poss_side': 'own',
    },
    'ortg': {
        'key': 'ortg', 'header': 'ORtg', 'wowy_header': 'ORtg',
        'format_kind': 'rate1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'drtg': {
        'key': 'drtg', 'header': 'DRtg', 'wowy_header': 'DRtg',
        'format_kind': 'rate1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'net_rtg': {
        'key': 'net_rtg', 'header': 'NetRtg', 'wowy_header': 'NetRtg',
        'format_kind': 'rate1', 'split_mode': 'on_off_diff', 'side': 'both',
        'polarity': 'higher', 'poss_side': 'both',
    },
    'pace': {
        'key': 'pace', 'header': 'PACE', 'wowy_header': 'PACE',
        'format_kind': 'rate1', 'split_mode': 'on_off_diff', 'side': 'both',
        'polarity': 'neutral', 'poss_side': 'both',
    },
    'efg': {
        'key': 'efg', 'header': 'eFG%', 'wowy_header': 'eFG%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'to_pct': {
        'key': 'to_pct', 'header': 'TO%', 'wowy_header': 'TO%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'lower', 'poss_side': 'own',
    },
    'orb_pct': {
        'key': 'orb_pct', 'header': 'ORB%', 'wowy_header': 'ORB%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'ft_r': {
        'key': 'ft_r', 'header': 'FT-R', 'wowy_header': 'FT-R',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'opp_efg': {
        'key': 'opp_efg', 'header': 'Opp eFG%', 'wowy_header': 'eFG%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'opp_to_pct': {
        'key': 'opp_to_pct', 'header': 'Opp TO%', 'wowy_header': 'TO%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'higher', 'poss_side': 'opp',
    },
    'opp_orb_pct': {
        'key': 'opp_orb_pct', 'header': 'Opp ORB%', 'wowy_header': 'ORB%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'opp_ft_r': {
        'key': 'opp_ft_r', 'header': 'Opp FT-R', 'wowy_header': 'FT-R',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'two_pct': {
        'key': 'two_pct', 'header': '2PT%', 'wowy_header': '2PT%',
        'format_kind': 'prop3', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'three_pct': {
        'key': 'three_pct', 'header': '3PT%', 'wowy_header': '3PT%',
        'format_kind': 'prop3', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'as_to': {
        'key': 'as_to', 'header': 'AS/TO', 'wowy_header': 'AS/TO',
        'format_kind': 'ratio2', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'ast_pct': {
        'key': 'ast_pct', 'header': 'AST%', 'wowy_header': 'AST%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'three_pr': {
        'key': 'three_pr', 'header': '3P-R', 'wowy_header': '3P-R',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'neutral', 'poss_side': 'own',
    },
    'ts_pct': {
        'key': 'ts_pct', 'header': 'TS%', 'wowy_header': 'TS%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'opp_two_pct': {
        'key': 'opp_two_pct', 'header': 'Opp 2PT%', 'wowy_header': 'Opp 2PT%',
        'format_kind': 'prop3', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'opp_three_pct': {
        'key': 'opp_three_pct', 'header': 'Opp 3PT%', 'wowy_header': 'Opp 3PT%',
        'format_kind': 'prop3', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'opp_as_to': {
        'key': 'opp_as_to', 'header': 'Opp AS/TO', 'wowy_header': 'AS/TO',
        'format_kind': 'ratio2', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'opp_ast_pct': {
        'key': 'opp_ast_pct', 'header': 'Opp AST%', 'wowy_header': 'AST%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'opp_three_pr': {
        'key': 'opp_three_pr', 'header': 'Opp 3P-R', 'wowy_header': '3P-R',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'neutral', 'poss_side': 'opp',
    },
    'opp_ts_pct': {
        'key': 'opp_ts_pct', 'header': 'Opp TS%', 'wowy_header': 'TS%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'pip_100': {
        'key': 'pip_100', 'header': 'PIP/100', 'wowy_header': 'PIP/100',
        'format_kind': 'rate1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'scp_100': {
        'key': 'scp_100', 'header': 'SCP/100', 'wowy_header': 'SCP/100',
        'format_kind': 'rate1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'fbp_100': {
        'key': 'fbp_100', 'header': 'FBP/100', 'wowy_header': 'FBP/100',
        'format_kind': 'rate1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'pot_100': {
        'key': 'pot_100', 'header': 'POT/100', 'wowy_header': 'POT/100',
        'format_kind': 'rate1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'higher', 'poss_side': 'own',
    },
    'opp_pip_100': {
        'key': 'opp_pip_100', 'header': 'Opp PIP/100', 'wowy_header': 'PIP/100',
        'format_kind': 'rate1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'opp_scp_100': {
        'key': 'opp_scp_100', 'header': 'Opp SCP/100', 'wowy_header': 'SCP/100',
        'format_kind': 'rate1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'opp_fbp_100': {
        'key': 'opp_fbp_100', 'header': 'Opp FBP/100', 'wowy_header': 'FBP/100',
        'format_kind': 'rate1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'opp_pot_100': {
        'key': 'opp_pot_100', 'header': 'Opp POT/100', 'wowy_header': 'POT/100',
        'format_kind': 'rate1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'lower', 'poss_side': 'opp',
    },
    'opp_st_pct': {
        'key': 'opp_st_pct', 'header': 'Opp ST%', 'wowy_header': 'Opp ST%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'lower', 'poss_side': 'own',
    },
    'opp_bs_pct': {
        'key': 'opp_bs_pct', 'header': 'Opp BS%', 'wowy_header': 'Opp BS%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'own',
        'polarity': 'lower', 'poss_side': 'own',
    },
    'st_pct': {
        'key': 'st_pct', 'header': 'ST%', 'wowy_header': 'ST%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'higher', 'poss_side': 'opp',
    },
    'bs_pct': {
        'key': 'bs_pct', 'header': 'BS%', 'wowy_header': 'BS%',
        'format_kind': 'pct1', 'split_mode': 'on_off_diff', 'side': 'opp',
        'polarity': 'higher', 'poss_side': 'opp',
    },
}

ROSTER_CARD_SPECS = (
    {
        'id': 'overview',
        'title': 'Overview',
        'metrics': ('min', 'poss', 'ortg', 'drtg', 'net_rtg', 'pace'),
    },
    {
        'id': 'ff_off',
        'title': 'Four Factors — Offense',
        'metrics': ('efg', 'to_pct', 'orb_pct', 'ft_r'),
    },
    {
        'id': 'ff_def',
        'title': 'Four Factors — Defense',
        'metrics': ('opp_efg', 'opp_to_pct', 'opp_orb_pct', 'opp_ft_r'),
    },
    {
        'id': 'adv_off',
        'title': 'Advanced — Offense',
        'metrics': ('as_to', 'ast_pct', 'three_pr', 'ts_pct'),
    },
    {
        'id': 'adv_def',
        'title': 'Advanced — Defense',
        'metrics': ('opp_as_to', 'opp_ast_pct', 'opp_three_pr', 'opp_ts_pct'),
    },
    {
        'id': 'key_off',
        'title': 'Key Stats — Offense',
        'metrics': ('pip_100', 'scp_100', 'fbp_100', 'pot_100'),
    },
    {
        'id': 'key_def',
        'title': 'Key Stats — Defense',
        'metrics': ('opp_pip_100', 'opp_scp_100', 'opp_fbp_100', 'opp_pot_100'),
    },
    {
        'id': 'basic_off',
        'title': 'Basic — Offense',
        'metrics': ('two_pct', 'three_pct', 'opp_st_pct', 'opp_bs_pct'),
    },
    {
        'id': 'basic_def',
        'title': 'Basic — Defense',
        'metrics': ('opp_two_pct', 'opp_three_pct', 'st_pct', 'bs_pct'),
    },
)

WOWY_CARD_SPECS = (
    {
        'id': 'overview',
        'title': 'Overview',
        'grouped': False,
        'metrics': ('min', 'poss', 'ortg', 'drtg', 'net_rtg', 'pace'),
    },
    {
        'id': 'ff',
        'title': 'Four Factors',
        'grouped': True,
        'groups': (
            ('OFFENSE', ('efg', 'to_pct', 'orb_pct', 'ft_r')),
            ('DEFENSE', ('opp_efg', 'opp_to_pct', 'opp_orb_pct', 'opp_ft_r')),
        ),
    },
    {
        'id': 'adv',
        'title': 'Advanced',
        'grouped': True,
        'groups': (
            ('OFFENSE', ('as_to', 'ast_pct', 'three_pr', 'ts_pct')),
            ('DEFENSE', ('opp_as_to', 'opp_ast_pct', 'opp_three_pr', 'opp_ts_pct')),
        ),
    },
    {
        'id': 'key',
        'title': 'Key Stats /100',
        'grouped': True,
        'groups': (
            ('OFFENSE', ('pip_100', 'scp_100', 'fbp_100', 'pot_100')),
            ('DEFENSE', ('opp_pip_100', 'opp_scp_100', 'opp_fbp_100', 'opp_pot_100')),
        ),
    },
    {
        'id': 'basic',
        'title': 'Basic',
        'grouped': True,
        'full_width': True,
        'groups': (
            ('OFFENSE', ('two_pct', 'three_pct', 'opp_st_pct', 'opp_bs_pct')),
            ('DEFENSE', ('opp_two_pct', 'opp_three_pct', 'st_pct', 'bs_pct')),
        ),
    },
)

_CARD_BY_ID = {spec['id']: spec for spec in ROSTER_CARD_SPECS}
_WOWY_CARD_BY_ID = {spec['id']: spec for spec in WOWY_CARD_SPECS}


def _parse_display_float(text):
    if text in ('', None):
        return None
    try:
        return float(str(text).strip().rstrip('%'))
    except (TypeError, ValueError):
        return None


def _seconds(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number != number or number < 0:
        return 0.0
    return number


def _side_rates(stats, other_stats):
    two_m = as_nonneg_int(stats.get('2M'))
    two_a = as_nonneg_int(stats.get('2A'))
    three_m = as_nonneg_int(stats.get('3M'))
    three_a = as_nonneg_int(stats.get('3A'))
    ft_a = as_nonneg_int(stats.get('1A'))
    fgm = two_m + three_m
    fga = two_a + three_a
    pts = as_nonneg_int(stats.get('PTS'))
    poss = as_nonneg_int(stats.get('POSS'))
    ast = as_nonneg_int(stats.get('AST'))
    tov = as_nonneg_int(stats.get('TOV'))
    orb = as_nonneg_int(stats.get('OR'))
    other_drb = as_nonneg_int(other_stats.get('DR'))
    other_stl = as_nonneg_int(other_stats.get('STL'))
    other_blk = as_nonneg_int(other_stats.get('BLK'))
    pip = as_nonneg_int(stats.get('PIP'))
    scp = as_nonneg_int(stats.get('SCP'))
    fbp = as_nonneg_int(stats.get('FBP'))
    pot = as_nonneg_int(stats.get('POT'))

    return {
        'rtg': rate_text(pts, poss, 1, scale=100),
        'efg': efg_pct_display(two_m, two_a, three_m, three_a),
        'to_pct': rate_text(tov, poss, 1, scale=100, suffix='%'),
        'orb_pct': rate_text(orb, orb + other_drb, 1, scale=100, suffix='%'),
        'ft_r': rate_text(ft_a, fga, 1, scale=100, suffix='%'),
        'two_pct': shot_pct_display(two_m, two_a),
        'three_pct': shot_pct_display(three_m, three_a),
        'as_to': rate_text(ast, tov, 2),
        'ast_pct': rate_text(ast, fgm, 1, scale=100, suffix='%'),
        'three_pr': rate_text(three_a, fga, 1, scale=100, suffix='%'),
        'ts_pct': true_shooting(pts, fga, ft_a),
        'pip_100': rate_text(pip, poss, 1, scale=100),
        'scp_100': rate_text(scp, poss, 1, scale=100),
        'fbp_100': rate_text(fbp, poss, 1, scale=100),
        'pot_100': rate_text(pot, poss, 1, scale=100),
        'other_st_pct': rate_text(other_stl, poss, 1, scale=100, suffix='%'),
        'other_bs_pct': rate_text(other_blk, two_a, 1, scale=100, suffix='%'),
    }


def bucket_rates(duration, own_counts, opp_counts, reg_minutes):
    """Return formatted display strings and numeric sort values for one lineup bucket."""
    seconds = _seconds(duration)
    own = own_counts or empty_side()
    opp = opp_counts or empty_side()
    own_poss = as_nonneg_int(own.get('POSS'))
    opp_poss = as_nonneg_int(opp.get('POSS'))

    if seconds <= 0.0:
        display = {key: '' for key in METRIC_SPECS}
        display['min'] = '0:00'
        display['poss'] = '0'
        values = {key: None for key in METRIC_SPECS}
        values['min'] = 0.0
        values['poss'] = 0
        return {
            'display': display,
            'values': values,
            'duration': 0.0,
            'own_poss': 0,
            'opp_poss': 0,
        }

    off_r = _side_rates(own, opp)
    def_r = _side_rates(opp, own)

    ortg_txt = off_r['rtg']
    drtg_txt = def_r['rtg']
    if ortg_txt and drtg_txt:
        net_val = round(float(ortg_txt) - float(drtg_txt), 1)
        if net_val == 0.0:
            net_val = 0.0
            net_txt = '0.0'
        else:
            net_txt = f'{net_val:+.1f}'
    else:
        net_txt = ''

    pace_val = pace_from_possessions(own_poss, opp_poss, seconds, reg_minutes, symmetric=True)
    pace_txt = f'{pace_val:.1f}' if pace_val is not None else ''

    display = {
        'min': minutes_to_mmss(seconds),
        'poss': str(own_poss),
        'ortg': ortg_txt,
        'drtg': drtg_txt,
        'net_rtg': net_txt,
        'pace': pace_txt,
        'efg': off_r['efg'],
        'to_pct': off_r['to_pct'],
        'orb_pct': off_r['orb_pct'],
        'ft_r': off_r['ft_r'],
        'opp_efg': def_r['efg'],
        'opp_to_pct': def_r['to_pct'],
        'opp_orb_pct': def_r['orb_pct'],
        'opp_ft_r': def_r['ft_r'],
        'two_pct': off_r['two_pct'],
        'three_pct': off_r['three_pct'],
        'as_to': off_r['as_to'],
        'ast_pct': off_r['ast_pct'],
        'three_pr': off_r['three_pr'],
        'ts_pct': off_r['ts_pct'],
        'opp_two_pct': def_r['two_pct'],
        'opp_three_pct': def_r['three_pct'],
        'opp_as_to': def_r['as_to'],
        'opp_ast_pct': def_r['ast_pct'],
        'opp_three_pr': def_r['three_pr'],
        'opp_ts_pct': def_r['ts_pct'],
        'pip_100': off_r['pip_100'],
        'scp_100': off_r['scp_100'],
        'fbp_100': off_r['fbp_100'],
        'pot_100': off_r['pot_100'],
        'opp_pip_100': def_r['pip_100'],
        'opp_scp_100': def_r['scp_100'],
        'opp_fbp_100': def_r['fbp_100'],
        'opp_pot_100': def_r['pot_100'],
        'opp_st_pct': off_r['other_st_pct'],
        'opp_bs_pct': off_r['other_bs_pct'],
        'st_pct': def_r['other_st_pct'],
        'bs_pct': def_r['other_bs_pct'],
    }
    values = {}
    for key, text in display.items():
        if key == 'min':
            values[key] = seconds
        elif key == 'poss':
            values[key] = own_poss
        else:
            values[key] = _parse_display_float(text)
    return {
        'display': display,
        'values': values,
        'duration': seconds,
        'own_poss': own_poss,
        'opp_poss': opp_poss,
    }


def _poss_for_side(own_poss, opp_poss, poss_side):
    if poss_side == 'own':
        return own_poss
    if poss_side == 'opp':
        return opp_poss
    return min(own_poss, opp_poss)


def _diff_tone(diff_val, polarity, on_poss, off_poss, low_sample_threshold=LOW_SAMPLE_POSS_THRESHOLD):
    if diff_val is None or diff_val == 0.0 or polarity == 'neutral':
        return 'neutral'
    if on_poss < low_sample_threshold or off_poss < low_sample_threshold:
        return 'neutral'
    if polarity == 'higher':
        return 'favorable' if diff_val > 0 else 'unfavorable'
    if polarity == 'lower':
        return 'favorable' if diff_val < 0 else 'unfavorable'
    return 'neutral'


def _normalize_player_identity(player_id, raw):
    if isinstance(raw, dict):
        jersey = str(raw.get('jersey') or '').strip()
        name = str(raw.get('player_name') or player_id).strip() or str(player_id)
        full = str(raw.get('player_full') or name).strip() or name
        explicit_label = str(raw.get('label') or '').strip()
        label = explicit_label or (f'#{jersey} {name}' if jersey else name)
        return jersey, name, full, label
    label = str(raw if raw not in (None, '') else player_id)
    return '', label, label, label


def _build_player_row(player_id, label, on_acc, off_acc, reg_minutes):
    jersey, player_name, player_full, player_label = _normalize_player_identity(player_id, label)
    on_rates = bucket_rates(on_acc['duration'], on_acc['own'], on_acc['opp'], reg_minutes)
    off_rates = bucket_rates(off_acc['duration'], off_acc['own'], off_acc['opp'], reg_minutes)

    diff_display = {}
    diff_values = {}
    diff_tones = {}
    for key, spec in METRIC_SPECS.items():
        if spec['split_mode'] != 'on_off_diff':
            continue
        if off_rates['duration'] <= 0.0:
            diff_display[key] = ''
            diff_values[key] = None
            diff_tones[key] = 'neutral'
            continue
        text, numeric = format_signed_diff(
            on_rates['display'][key],
            off_rates['display'][key],
            spec['format_kind'],
        )
        on_p = _poss_for_side(on_rates['own_poss'], on_rates['opp_poss'], spec['poss_side'])
        off_p = _poss_for_side(off_rates['own_poss'], off_rates['opp_poss'], spec['poss_side'])
        diff_display[key] = text
        diff_values[key] = numeric
        diff_tones[key] = _diff_tone(numeric, spec['polarity'], on_p, off_p)

    return {
        'player_id': str(player_id),
        'jersey': jersey,
        'player_name': player_name,
        'player_full': player_full,
        'player_label': player_label,
        'on_duration': on_rates['duration'],
        'off_duration': off_rates['duration'],
        'on_own_poss': on_rates['own_poss'],
        'off_own_poss': off_rates['own_poss'],
        'on_display': on_rates['display'],
        'off_display': off_rates['display'],
        'diff_display': diff_display,
        'on_values': on_rates['values'],
        'off_values': off_rates['values'],
        'diff_values': diff_values,
        'diff_tones': diff_tones,
    }


def _empty_acc():
    return {'duration': 0.0, 'own': empty_side(), 'opp': empty_side()}


def _add_to_acc(acc, duration, own, opp):
    acc['duration'] += duration
    acc['own'] = add_sides(acc['own'], own)
    acc['opp'] = add_sides(acc['opp'], opp)


def aggregate_roster_on_off(per_game_fives, team_id, reg_minutes, player_label_fn=None):
    """Aggregate (roster_all, roster_played_in) in one pass over per-game fives maps.

    ``per_game_fives`` is an iterable of per-game dicts mapping ``team_id -> {five_ids: bucket}``
    (or directly ``{five_ids: bucket}`` if already scoped to ``team_id``).
    Only players with ``On duration > 0`` are included.
    """
    team_key = str(team_id)
    total_all = _empty_acc()
    on_by_player = {}
    played_total_by_player = {}

    for game_entry in per_game_fives or ():
        if not isinstance(game_entry, dict):
            continue
        if team_key in game_entry and isinstance(game_entry[team_key], dict):
            team_fives = game_entry[team_key]
        elif team_id in game_entry and isinstance(game_entry[team_id], dict):
            team_fives = game_entry[team_id]
        else:
            # Support callers passing already-team-scoped fives dicts ({five_tuple: bucket}).
            sample = next(iter(game_entry.values()), None)
            if isinstance(sample, dict) and 'duration' in sample:
                team_fives = game_entry
            else:
                continue

        game_total = _empty_acc()
        game_players = set()
        for key, bucket in (team_fives or {}).items():
            seconds = _seconds(bucket.get('duration'))
            if seconds <= 0.0:
                continue
            own = bucket.get('own') or empty_side()
            opp = bucket.get('opp') or empty_side()
            _add_to_acc(game_total, seconds, own, opp)
            ids = tuple(str(pid) for pid in (bucket.get('ids') or key or ()))
            for pid in ids:
                game_players.add(pid)
                acc = on_by_player.get(pid)
                if acc is None:
                    acc = _empty_acc()
                    on_by_player[pid] = acc
                _add_to_acc(acc, seconds, own, opp)

        if game_total['duration'] <= 0.0:
            continue
        _add_to_acc(total_all, game_total['duration'], game_total['own'], game_total['opp'])
        for pid in game_players:
            p_tot = played_total_by_player.get(pid)
            if p_tot is None:
                p_tot = _empty_acc()
                played_total_by_player[pid] = p_tot
            _add_to_acc(p_tot, game_total['duration'], game_total['own'], game_total['opp'])

    def _subtract_acc(tot, on_acc):
        off_dur = max(0.0, tot['duration'] - on_acc['duration'])
        if off_dur <= 1e-9:
            return _empty_acc()
        return {
            'duration': off_dur,
            'own': {k: max(0, tot['own'][k] - on_acc['own'][k]) for k in tot['own']},
            'opp': {k: max(0, tot['opp'][k] - on_acc['opp'][k]) for k in tot['opp']},
        }

    roster_all = []
    roster_played_in = []
    for pid, on_acc in on_by_player.items():
        if on_acc['duration'] <= 0.0:
            continue
        label = player_label_fn(pid) if player_label_fn else pid
        off_all = _subtract_acc(total_all, on_acc)
        off_played = _subtract_acc(played_total_by_player[pid], on_acc)
        roster_all.append(_build_player_row(pid, label, on_acc, off_all, reg_minutes))
        roster_played_in.append(_build_player_row(pid, label, on_acc, off_played, reg_minutes))

    return sort_roster_rows(roster_all, None), sort_roster_rows(roster_played_in, None)


def next_sort_state(current, card_id, column, asc_first=False):
    """Advance sort state: asc->desc->None when asc_first, else desc->asc->None."""
    if not card_id or not column:
        return None
    first = 'asc' if asc_first else 'desc'
    second = 'desc' if asc_first else 'asc'
    if isinstance(current, dict) and current.get('column') == column:
        direction = current.get('direction')
        if direction == first:
            return {'card': card_id, 'column': column, 'direction': second}
        if direction == second:
            return None
    return {'card': card_id, 'column': column, 'direction': first}


def next_on_off_sort(current, card_id, column):
    """Advance sort state for Tab 1: metrics desc->asc->None, # and player asc->desc->None."""
    col = str(column or '')
    asc_first = col in ('jersey', 'player') or col.endswith('.jersey') or col.endswith('.player')
    return next_sort_state(current, card_id, column, asc_first=asc_first)


def next_wowy_sort(current, card_id, column):
    """Advance sort state for Tab 2: combination and metrics desc->asc->None."""
    return next_sort_state(current, card_id, column, asc_first=False)


def sort_label_for(sort_state):
    """Human-readable label for the Tab 1 active-sort bar (e.g. 'Overview · NetRtg Diff')."""
    if not isinstance(sort_state, dict):
        return ''
    card_id = sort_state.get('card') or ''
    column = str(sort_state.get('column') or '')
    if column == 'jersey' or column.endswith('.jersey'):
        return '#'
    if column == 'player' or column.endswith('.player'):
        return 'Player'
    card_title = _CARD_BY_ID.get(card_id, {}).get('title') or card_id
    parts = column.split('.')
    if len(parts) == 3:
        _c, metric, split = parts
    elif len(parts) == 2:
        metric, split = parts
    else:
        return card_title
    metric_label = METRIC_SPECS.get(metric, {}).get('header') or metric
    split_label = {'on': 'On', 'off': 'Off', 'diff': 'Diff'}.get(split, split)
    return f'{card_title} · {metric_label} {split_label}'


def wowy_sort_label_for(sort_state):
    """Human-readable label for the Tab 2 active-sort bar (e.g. 'Four Factors · Opp eFG%')."""
    if not isinstance(sort_state, dict):
        return ''
    card_id = sort_state.get('card') or ''
    column = str(sort_state.get('column') or '')
    if column == 'combination' or column.endswith('.combination'):
        return 'Combination'
    card_title = _WOWY_CARD_BY_ID.get(card_id, {}).get('title') or card_id
    parts = column.split('.')
    if len(parts) == 2:
        _c, metric = parts
    elif len(parts) == 1 and parts[0]:
        metric = parts[0]
    else:
        return card_title
    metric_label = METRIC_SPECS.get(metric, {}).get('header') or metric
    return f'{card_title} · {metric_label}'


def _row_jersey(row):
    return str(row.get('jersey') or '').strip()


def _row_name(row):
    name = row.get('player_name')
    if name not in (None, ''):
        return str(name)
    return str(row.get('player_label') or '')


def sort_roster_rows(rows, sort_state):
    """Return a newly sorted list of roster rows, pinning blanks last."""
    items = list(rows or ())
    if not items:
        return []

    def _default_key(r):
        return (-float(r.get('on_duration') or 0.0), player_sort_key(_row_name(r)), str(r.get('player_label') or '').lower())

    if not isinstance(sort_state, dict) or not sort_state.get('column'):
        return sorted(items, key=_default_key)
    column = str(sort_state.get('column') or '')
    direction = sort_state.get('direction')
    if direction not in ('asc', 'desc'):
        return sorted(items, key=_default_key)

    if column == 'jersey' or column.endswith('.jersey'):
        present = []
        missing = []
        for r in items:
            skey = shirt_sort_key(_row_jersey(r))
            if skey[0] == 2:
                missing.append(r)
            else:
                present.append(r)
        missing.sort(key=lambda r: (-float(r.get('on_duration') or 0.0), player_sort_key(_row_name(r))))
        if direction == 'asc':
            present.sort(
                key=lambda r: (
                    shirt_sort_key(_row_jersey(r)),
                    _row_jersey(r),
                    -float(r.get('on_duration') or 0.0),
                    player_sort_key(_row_name(r)),
                ),
            )
        else:
            present.sort(key=lambda r: (-float(r.get('on_duration') or 0.0), player_sort_key(_row_name(r))))
            present.sort(
                key=lambda r: (shirt_sort_key(_row_jersey(r)), _row_jersey(r)),
                reverse=True,
            )
        return present + missing

    if column == 'player' or column.endswith('.player'):
        ordered = sorted(
            items,
            key=lambda r: (
                -float(r.get('on_duration') or 0.0),
                shirt_sort_key(_row_jersey(r)),
                _row_jersey(r),
            ),
        )
        ordered.sort(
            key=lambda r: player_sort_key(_row_name(r)),
            reverse=(direction == 'desc'),
        )
        return ordered

    parts = column.split('.')
    if len(parts) == 3:
        _card, metric, split = parts
    elif len(parts) == 2:
        metric, split = parts
    else:
        return sorted(items, key=_default_key)
    bucket_key = {'on': 'on_values', 'off': 'off_values', 'diff': 'diff_values'}.get(split)
    if not bucket_key or metric not in METRIC_SPECS:
        return sorted(items, key=_default_key)

    def _key(row):
        val = (row.get(bucket_key) or {}).get(metric)
        on_dur = float(row.get('on_duration') or 0.0)
        pkey = player_sort_key(_row_name(row))
        if val is None:
            return (1, 0.0, -on_dur, pkey)
        num_val = float(val)
        return (0, num_val if direction == 'asc' else -num_val, -on_dur, pkey)

    return sorted(items, key=_key)


def _parse_wowy_tokens(selected_values, valid_own_ids, valid_opp_ids):
    valid_own = {str(pid) for pid in (valid_own_ids or ())}
    valid_opp = {str(pid) for pid in (valid_opp_ids or ())}
    parsed = []
    seen = set()
    for raw in selected_values or ():
        if not isinstance(raw, str) or ':' not in raw:
            continue
        side, pid = raw.split(':', 1)
        if side not in ('own', 'opp') or not pid:
            continue
        token = f'{side}:{pid}'
        if token in seen:
            continue
        if side == 'own' and pid not in valid_own:
            continue
        if side == 'opp' and pid not in valid_opp:
            continue
        seen.add(token)
        parsed.append((side, pid, token))
    return parsed


def reconcile_wowy_selection(current_values, valid_own_ids, valid_opp_ids, single_opponent_active):
    """Keep only prefixed own:/opp: selections still present in the active pool."""
    active_opp = valid_opp_ids if single_opponent_active else ()
    parsed = _parse_wowy_tokens(current_values, valid_own_ids, active_opp)
    return [token for _side, _pid, token in parsed[:4]]


def aggregate_wowy_combinations(
    buckets,
    selected_values,
    valid_own_ids,
    valid_opp_ids,
    reg_minutes,
    source_kind=None,
    label_map=None,
):
    """Expand 2^k WOWY states for 2..4 validated players.

    Uses ``fives`` (dict or iterable of ``{ids, duration, own, opp}``) for own-only
    selections and ``pairs`` (iterable from ``domain.lineups.sum_matchups``) whenever
    at least one opponent player is selected.
    """
    parsed = _parse_wowy_tokens(selected_values, valid_own_ids, valid_opp_ids)
    k = len(parsed)
    if k < 2 or k > 4:
        return []
    has_opp = any(side == 'opp' for side, _pid, _tok in parsed)
    kind = source_kind or ('pairs' if has_opp else 'fives')
    if kind == 'pairs' and buckets is None:
        return []

    states = {mask: _empty_acc() for mask in range(1 << k)}
    if kind == 'fives':
        iterable = buckets.values() if isinstance(buckets, dict) else (buckets or ())
        for bucket in iterable:
            if not isinstance(bucket, dict):
                continue
            seconds = _seconds(bucket.get('duration'))
            if seconds <= 0.0:
                continue
            own_set = {str(pid) for pid in (bucket.get('ids') or ())}
            mask = 0
            for idx, (_side, pid, _tok) in enumerate(parsed):
                if pid in own_set:
                    mask |= 1 << (k - 1 - idx)
            _add_to_acc(states[mask], seconds, bucket.get('own') or empty_side(), bucket.get('opp') or empty_side())
    else:
        for bucket in buckets or ():
            if not isinstance(bucket, dict):
                continue
            seconds = _seconds(bucket.get('duration'))
            if seconds <= 0.0:
                continue
            own_set = {str(pid) for pid in (bucket.get('top') or ())}
            opp_set = {str(pid) for pid in (bucket.get('other') or ())}
            mask = 0
            for idx, (side, pid, _tok) in enumerate(parsed):
                if side == 'own' and pid in own_set:
                    mask |= 1 << (k - 1 - idx)
                elif side == 'opp' and pid in opp_set:
                    mask |= 1 << (k - 1 - idx)
            _add_to_acc(
                states[mask],
                seconds,
                bucket.get('top_stats') or empty_side(),
                bucket.get('other_stats') or empty_side(),
            )

    labels = label_map or {}
    rows = []
    for mask, acc in states.items():
        rates = bucket_rates(acc['duration'], acc['own'], acc['opp'], reg_minutes)
        on_count = bin(mask).count('1')
        own_poss = rates['own_poss']
        opp_poss = rates['opp_poss']
        net_rtg_tone = _diff_tone(rates['values'].get('net_rtg'), 'higher', own_poss, opp_poss)
        chips = []
        for idx, (side, pid, tok) in enumerate(parsed):
            is_on = bool(mask & (1 << (k - 1 - idx)))
            chip_jersey, chip_name, chip_full, chip_label = _normalize_player_identity(
                pid, labels.get(tok, pid),
            )
            chips.append({
                'token': tok,
                'side': side,
                'person_id': pid,
                'label': chip_label,
                'jersey': chip_jersey,
                'player_name': chip_name,
                'player_full': chip_full,
                'on': is_on,
            })
        rows.append({
            'bitmask': mask,
            'on_count': on_count,
            'duration': rates['duration'],
            'own_poss': own_poss,
            'opp_poss': opp_poss,
            'net_rtg_tone': net_rtg_tone,
            'empty': rates['duration'] <= 0.0,
            'chips': chips,
            'display': rates['display'],
            'values': rates['values'],
        })

    rows.sort(key=lambda r: (-r['duration'], -r['on_count'], -r['bitmask']))
    return rows


def sort_wowy_rows(rows, sort_state):
    """Return a newly sorted list of WOWY rows, pinning 0:00 rows at the bottom."""
    items = list(rows or ())
    if not items:
        return []

    def _default_key(r):
        return (-float(r.get('duration') or 0.0), -int(r.get('on_count') or 0), -int(r.get('bitmask') or 0))

    if not isinstance(sort_state, dict) or not sort_state.get('column'):
        return sorted(items, key=_default_key)
    direction = sort_state.get('direction')
    if direction not in ('asc', 'desc'):
        return sorted(items, key=_default_key)

    active = [r for r in items if not r.get('empty') and float(r.get('duration') or 0.0) > 0.0]
    empty_rows = [r for r in items if r.get('empty') or float(r.get('duration') or 0.0) <= 0.0]
    empty_rows.sort(key=_default_key)

    column = str(sort_state.get('column') or '')
    if column == 'combination' or column.endswith('.combination'):
        if direction == 'desc':
            active.sort(
                key=lambda r: (-int(r.get('on_count') or 0), -int(r.get('bitmask') or 0), -float(r.get('duration') or 0.0)),
            )
        else:
            active.sort(
                key=lambda r: (int(r.get('on_count') or 0), int(r.get('bitmask') or 0), -float(r.get('duration') or 0.0)),
            )
        return active + empty_rows

    parts = column.split('.')
    if len(parts) == 2:
        _card, metric = parts
    elif len(parts) == 1:
        metric = parts[0]
    else:
        return sorted(items, key=_default_key)
    if metric not in METRIC_SPECS:
        return sorted(items, key=_default_key)

    def _metric_key(r):
        val = (r.get('values') or {}).get(metric)
        if val is None:
            return (1, 0.0, -float(r.get('duration') or 0.0), -int(r.get('on_count') or 0), -int(r.get('bitmask') or 0))
        num_val = float(val)
        return (
            0,
            num_val if direction == 'asc' else -num_val,
            -float(r.get('duration') or 0.0),
            -int(r.get('on_count') or 0),
            -int(r.get('bitmask') or 0),
        )

    active.sort(key=_metric_key)
    return active + empty_rows
