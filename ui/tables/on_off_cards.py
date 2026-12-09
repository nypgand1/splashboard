# -*- coding: utf-8 -*-
"""DMC table card renderers for the On/Off Tool (Tab 1 Roster On/Off & Tab 2 WOWY)."""
from dash import html
import dash_mantine_components as dmc

from domain.on_off import (
    METRIC_SPECS,
    ROSTER_CARD_SPECS,
    WOWY_CARD_SPECS,
    sort_label_for,
    wowy_sort_label_for,
)
from ui.tables.stat_cards import boundary_columns, stat_th
from ui.tokens import (
    AWAY_DOT,
    HOME_DOT,
    INK_MUTED,
    INK_PRIMARY,
    JERSEY_MUTED,
    OPP_BEST_STYLE,
    WINNER_STYLE,
)

ROSTER_SUBTITLE = 'Team stats with player ON vs OFF · Diff = On − Off (Blue = favorable, Red = unfavorable)'
WOWY_POLARITY_NOTE = 'NetRtg: Blue > 0, Red < 0 (≥ 20 poss)'


def _coverage_text(meta):
    meta = meta if isinstance(meta, dict) else {}
    matched = int(meta.get('games_matched') or 0)
    ok = int(meta.get('games_walked_ok') or 0)
    skipped = int(meta.get('games_skipped') or 0)
    if skipped > 0:
        return f'{ok} of {matched} games · {skipped} unavailable'
    unit = 'game' if ok == 1 else 'games'
    return f'{ok} {unit}'


def _diff_cell_style(tone):
    if tone == 'favorable':
        return dict(WINNER_STYLE)
    if tone == 'unfavorable':
        return dict(OPP_BEST_STYLE)
    return {'color': INK_MUTED}


def _sort_bar(label, direction, reset_type):
    arrow = '↓' if direction == 'desc' else '↑'
    return dmc.Group(
        [
            dmc.Text(f'Sorted by: {label} {arrow}', size='xs', fw=600),
            dmc.Button(
                'Reset',
                id={'type': reset_type, 'index': 0},
                size='compact-xs',
                variant='subtle',
                color='gray',
                n_clicks=0,
            ),
        ],
        className='oo-sort-bar',
        gap='xs',
        align='center',
    )


def _roster_card_paper(card_spec, rows, sort_state):
    card_id = card_spec['id']
    metrics = card_spec['metrics']

    top_cells = [
        stat_th(
            '#',
            'braves-th-span oo-col-jersey',
            span=2,
            column='jersey',
            card_id=card_id,
            sort_state=sort_state,
            sort_type='oo-sort-th',
        ),
        stat_th(
            'PLAYER',
            'braves-th-span oo-col-player',
            span=2,
            column='player',
            card_id=card_id,
            sort_state=sort_state,
            sort_type='oo-sort-th',
        ),
    ]
    sub_cells = []
    segments = [('single', ('jersey', 'player'))]
    leaf_keys = []

    for metric in metrics:
        spec = METRIC_SPECS[metric]
        splits = (('On', 'on'), ('Off', 'off')) if spec['split_mode'] == 'on_off' else (
            ('On', 'on'), ('Off', 'off'), ('Diff', 'diff'),
        )
        top_cells.append(stat_th(spec['header'], 'braves-th-group', cols=len(splits)))
        group_keys = []
        for sub_label, split_key in splits:
            col_key = f'{card_id}.{metric}.{split_key}'
            sub_cells.append(stat_th(
                sub_label,
                'braves-th-sub',
                column=col_key,
                card_id=card_id,
                sort_state=sort_state,
                sort_type='oo-sort-th',
            ))
            group_keys.append(col_key)
            leaf_keys.append((metric, split_key, col_key))
        segments.append(('group', tuple(group_keys)))

    edges = boundary_columns(segments)
    header_rows = [dmc.TableTr(top_cells), dmc.TableTr(sub_cells)]

    body_rows = []
    for row in rows or ():
        on_disp = row.get('on_display') or {}
        off_disp = row.get('off_display') or {}
        diff_disp = row.get('diff_display') or {}
        diff_tones = row.get('diff_tones') or {}
        jersey_text = str(row.get('jersey') or '').strip()
        player_name = str(row.get('player_name') or row.get('player_label') or '')
        player_full = str(row.get('player_full') or player_name)
        player_classes = ['oo-col-player']
        if 'player' in edges:
            player_classes.append('braves-group-end')
        cells = [
            dmc.TableTd(
                jersey_text,
                className='oo-col-jersey',
                style={'textAlign': 'center', 'fontWeight': 600, 'color': JERSEY_MUTED},
            ),
            dmc.TableTd(
                html.Span(player_name, title=player_full),
                className=' '.join(player_classes),
                style={'textAlign': 'center', 'fontWeight': 700, 'color': INK_PRIMARY},
            ),
        ]
        for metric, split_key, col_key in leaf_keys:
            if split_key == 'on':
                text = on_disp.get(metric, '')
                style = None
            elif split_key == 'off':
                text = off_disp.get(metric, '')
                style = None
            else:
                text = diff_disp.get(metric, '')
                style = _diff_cell_style(diff_tones.get(metric, 'neutral')) if text else None
            kwargs = {}
            if col_key in edges:
                kwargs['className'] = 'braves-group-end'
            if style:
                kwargs['style'] = style
            cells.append(dmc.TableTd(text, **kwargs))
        body_rows.append(dmc.TableTr(cells, className='braves-clean-row'))

    table = dmc.Table(
        [
            html.Colgroup([html.Col(className='oo-col-jersey-col')]),
            dmc.TableThead(header_rows),
            dmc.TableTbody(body_rows),
        ],
        withTableBorder=False,
        withColumnBorders=False,
        className='braves-clean-table oo-roster-table',
        style={'width': '100%'},
    )
    return dmc.Paper(
        [
            dmc.Text(
                card_spec['title'],
                size='xs',
                fw=700,
                c='dimmed',
                mb=6,
                style={'letterSpacing': '0.05em', 'textTransform': 'uppercase'},
            ),
            dmc.Box(table, className='braves-table-scroll'),
        ],
        withBorder=True,
        radius='md',
        p='sm',
        shadow='xs',
        className='braves-card-wrapper',
        id=f'oo-card-{card_id}',
    )


def render_roster_on_off_view(meta, rows, sort_state=None):
    """Render Tab 1 (Roster On/Off): subtitle, coverage, active-sort bar, and 9 stacked cards."""
    children = [
        dmc.Group(
            [
                dmc.Text(ROSTER_SUBTITLE, size='xs', c='dimmed', className='oo-subtitle'),
                dmc.Text(_coverage_text(meta), size='xs', fw=600, c='dimmed', className='oo-coverage'),
            ],
            justify='space-between',
            align='center',
            wrap='wrap',
            gap='xs',
        ),
    ]
    if isinstance(sort_state, dict) and sort_state.get('column') and sort_state.get('direction') in ('asc', 'desc'):
        children.append(_sort_bar(sort_label_for(sort_state), sort_state['direction'], 'oo-sort-reset'))
    for card_spec in ROSTER_CARD_SPECS:
        children.append(_roster_card_paper(card_spec, rows, sort_state))
    return dmc.Stack(children, gap='sm')


def _wowy_chip_stack(chips):
    items = []
    for chip in chips or ():
        dot_color = HOME_DOT if chip.get('side') == 'own' else AWAY_DOT
        is_on = bool(chip.get('on'))
        jersey = str(chip.get('jersey') or '').strip()
        name = str(chip.get('player_name') or chip.get('label') or '')
        full_name = str(chip.get('player_full') or name)
        row_children = [
            html.Span(
                className='oo-wowy-dot',
                style={'backgroundColor': dot_color},
                **{'aria-hidden': 'true'},
            ),
            html.Span(
                'ON' if is_on else 'OFF',
                className='oo-wowy-chip-on' if is_on else 'oo-wowy-chip-off',
            ),
        ]
        if jersey:
            row_children.append(html.Span(f'#{jersey}', className='oo-wowy-jersey'))
        row_children.append(html.Span(name, className='oo-wowy-player-name', title=full_name))
        items.append(
            dmc.Group(
                row_children,
                gap=5,
                wrap='nowrap',
                align='center',
            )
        )
    return dmc.Stack(items, gap=3, className='oo-wowy-combo-stack')


def _wowy_card_paper(card_spec, wowy_rows, sort_state=None):
    card_id = card_spec['id']
    grouped = bool(card_spec.get('grouped'))

    if not grouped:
        metrics = list(card_spec['metrics'])
        header_rows = [
            dmc.TableTr(
                [
                    stat_th(
                        'COMBINATION',
                        'braves-th-single oo-wowy-combo-th',
                        column='combination',
                        card_id=card_id,
                        sort_state=sort_state,
                        sort_type='oo-wowy-sort-th',
                    )
                ]
                + [
                    stat_th(
                        METRIC_SPECS[m]['wowy_header'],
                        'braves-th-single',
                        column=f'{card_id}.{m}',
                        card_id=card_id,
                        sort_state=sort_state,
                        sort_type='oo-wowy-sort-th',
                    )
                    for m in metrics
                ]
            )
        ]
        edges = {'combination'}
    else:
        top_cells = [
            stat_th(
                'COMBINATION',
                'braves-th-span oo-wowy-combo-th',
                span=2,
                column='combination',
                card_id=card_id,
                sort_state=sort_state,
                sort_type='oo-wowy-sort-th',
            )
        ]
        sub_cells = []
        segments = [('single', ('combination',))]
        metrics = []
        for group_label, group_metrics in card_spec['groups']:
            top_cells.append(stat_th(group_label, 'braves-th-group', cols=len(group_metrics)))
            for m in group_metrics:
                sub_cells.append(
                    stat_th(
                        METRIC_SPECS[m]['wowy_header'],
                        'braves-th-sub',
                        column=f'{card_id}.{m}',
                        card_id=card_id,
                        sort_state=sort_state,
                        sort_type='oo-wowy-sort-th',
                    )
                )
                metrics.append(m)
            segments.append(('group', tuple(group_metrics)))
        header_rows = [dmc.TableTr(top_cells), dmc.TableTr(sub_cells)]
        edges = boundary_columns(segments)

    body_rows = []
    for row in wowy_rows or ():
        disp = row.get('display') or {}
        is_empty = bool(row.get('empty'))
        combo_classes = ['oo-wowy-combo-cell']
        if 'combination' in edges:
            combo_classes.append('braves-group-end')
        cells = [
            dmc.TableTd(
                _wowy_chip_stack(row.get('chips')),
                className=' '.join(combo_classes),
                style={'textAlign': 'left'},
            )
        ]
        for metric in metrics:
            text = disp.get(metric, '')
            kwargs = {}
            if metric in edges:
                kwargs['className'] = 'braves-group-end'
            if metric == 'net_rtg' and not is_empty and text:
                kwargs['style'] = _diff_cell_style(row.get('net_rtg_tone', 'neutral'))
            cells.append(dmc.TableTd(text, **kwargs))
        row_cls = 'braves-clean-row oo-wowy-empty-row' if is_empty else 'braves-clean-row'
        body_rows.append(dmc.TableTr(cells, className=row_cls))

    table = dmc.Table(
        [
            html.Colgroup([html.Col(className='oo-wowy-combo-col')]),
            dmc.TableThead(header_rows),
            dmc.TableTbody(body_rows),
        ],
        withTableBorder=False,
        withColumnBorders=False,
        className='braves-clean-table oo-wowy-table',
    )
    card_cls = 'braves-card-wrapper oo-wowy-card-full' if card_spec.get('full_width') else 'braves-card-wrapper'
    return dmc.Paper(
        [
            dmc.Text(
                card_spec['title'],
                size='xs',
                fw=700,
                c='dimmed',
                mb=6,
                style={'letterSpacing': '0.05em', 'textTransform': 'uppercase'},
            ),
            dmc.Box(table, className='braves-table-scroll'),
        ],
        withBorder=True,
        radius='md',
        p='sm',
        shadow='xs',
        className=card_cls,
        id=f'oo-wowy-card-{card_id}',
    )


def render_wowy_view(meta, selected_values, wowy_rows, source_kind='fives', sort_state=None):
    """Render Tab 2 (WOWY): coverage, polarity caption, active-sort bar, and 5-card desktop grid."""
    header_items = [
        dmc.Text(_coverage_text(meta), size='xs', fw=600, c='dimmed', className='oo-coverage'),
    ]
    if source_kind == 'pairs':
        header_items.append(
            dmc.Badge(
                '5v5 overlaps',
                size='xs',
                variant='light',
                color='bravesBlue',
                radius='sm',
                className='oo-wowy-pairs-badge',
            )
        )
    header_items.append(
        dmc.Text(WOWY_POLARITY_NOTE, size='xs', c='dimmed', className='oo-wowy-polarity-note')
    )
    children = [
        dmc.Group(header_items, gap='xs', align='center', wrap='wrap'),
    ]
    if isinstance(sort_state, dict) and sort_state.get('column') and sort_state.get('direction') in ('asc', 'desc'):
        children.append(_sort_bar(wowy_sort_label_for(sort_state), sort_state['direction'], 'oo-wowy-sort-reset'))
    children.append(
        dmc.SimpleGrid(
            [_wowy_card_paper(card_spec, wowy_rows, sort_state=sort_state) for card_spec in WOWY_CARD_SPECS],
            cols={'base': 1, 'lg': 2},
            spacing='12px',
            className='oo-wowy-grid',
        )
    )
    return dmc.Stack(children, gap='sm')
