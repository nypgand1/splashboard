# -*- coding: utf-8 -*-
"""Pre-tipoff Minimal Game-Day Roster view for PENDING / WARM_UP Game pages."""
import dash_mantine_components as dmc
from dash import html

from domain.ids import shirt_sort_key
from synergy_inbounder.names import person_full_name, person_name, shirt_text
from ui_kit import ERROR_GAME, empty_state, error_alert

PREGAME_NOTE = 'Tip-off pending — live stats will appear automatically once the game starts.'
PREGAME_EMPTY = 'Game-day roster not published yet.'
PREGAME_EMPTY_NEXT = 'Check back closer to tip-off.'
_AWAY_DOT = '#94a3b8'
_HOME_DOT = '#00b4d8'


def _is_starter(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or '').strip().lower() in ('true', '1', 'yes', 'y')


def _roster_entry(row, id_table):
    person_id = row.get('personId') or row.get('person_id')
    bib = shirt_text(row.get('bib') if row.get('bib') is not None else row.get('shirtNumber'))
    short = person_name(id_table, person_id) if person_id is not None else str(row.get('name') or '').strip()
    full = person_full_name(id_table, person_id) if person_id is not None else short
    return {
        'person_id': '' if person_id is None else str(person_id),
        'bib': bib,
        'name': short or full or str(person_id or ''),
        'full_name': full or short or str(person_id or ''),
        'starter': _is_starter(row.get('starter')),
    }


def _side_roster(rows, team_id, team_name, id_table):
    target = '' if team_id is None else str(team_id)
    starters = []
    bench = []
    seen = set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        entity = row.get('entityId')
        if target and str(entity or '') != target:
            continue
        entry = _roster_entry(row, id_table)
        dedup = entry['person_id'] or (entry['bib'], entry['name'])
        if dedup in seen:
            continue
        seen.add(dedup)
        target_list = starters if entry['starter'] else bench
        target_list.append({
            'bib': entry['bib'],
            'name': entry['name'],
            'full_name': entry['full_name'],
        })
    sort_fn = lambda item: (shirt_sort_key(item['bib']), item['bib'], item['name'].lower())
    starters.sort(key=sort_fn)
    bench.sort(key=sort_fn)
    return {
        'team_name': str(team_name or ''),
        'starters': starters,
        'bench': bench,
    }


def build_pregame_roster_payload(
    roster_rows,
    id_table,
    away_id,
    away_name,
    home_id,
    home_name,
    error=False,
):
    """Build JSON-serializable Away/Home Starters + Bench payload from /roster rows."""
    names = id_table or {}
    return {
        'away': _side_roster(roster_rows, away_id, away_name, names),
        'home': _side_roster(roster_rows, home_id, home_name, names),
        'error': bool(error),
    }


def pregame_roster_skeleton():
    """Loading skeleton matching the two-column pre-tipoff roster layout."""
    def _card():
        return dmc.Paper(
            dmc.Stack(
                [
                    dmc.Skeleton(height=18, width=160, radius='sm'),
                    dmc.Skeleton(height=12, width=80, radius='sm'),
                    dmc.Skeleton(height=24, radius='sm'),
                    dmc.Skeleton(height=24, radius='sm'),
                    dmc.Skeleton(height=24, radius='sm'),
                ],
                gap='xs',
            ),
            withBorder=True,
            radius='md',
            p='md',
            shadow='xs',
            className='braves-card-wrapper',
        )

    return dmc.Stack(
        [
            dmc.Skeleton(height=14, width=280, radius='sm'),
            dmc.SimpleGrid(
                [_card(), _card()],
                cols={'base': 1, 'md': 2},
                spacing='md',
            ),
        ],
        gap='sm',
    )


def pregame_roster_error(message=ERROR_GAME):
    """Recoverable error alert for failed pre-tipoff roster loads."""
    return error_alert(message or ERROR_GAME)


def _player_row(player):
    bib = shirt_text(player.get('bib'))
    name = str(player.get('name') or '')
    full = str(player.get('full_name') or name)
    parts = []
    if bib:
        parts.append(
            dmc.Text(
                f'#{bib}',
                size='sm',
                fw=600,
                c='#64748b',
                style={'minWidth': '34px', 'fontVariantNumeric': 'tabular-nums'},
                span=True,
            )
        )
    parts.append(
        html.Span(
            name,
            title=full,
            style={'fontWeight': 600, 'color': '#1e293b', 'fontSize': '14px'},
        )
    )
    return dmc.Group(parts, gap='xs', align='center', wrap='nowrap')


def _roster_group(heading, players):
    if not players:
        return None
    return dmc.Stack(
        [
            dmc.Text(
                heading,
                size='xs',
                fw=700,
                tt='uppercase',
                c='dimmed',
                style={'letterSpacing': '0.4px'},
            ),
            dmc.Stack([_player_row(player) for player in players], gap=6),
        ],
        gap=6,
    )


def _team_roster_card(side_data, dot_color, fallback_title):
    team_name = str((side_data or {}).get('team_name') or fallback_title)
    starters = list((side_data or {}).get('starters') or [])
    bench = list((side_data or {}).get('bench') or [])
    dot = html.Span(
        style={
            'display': 'inline-block',
            'width': '8px',
            'height': '8px',
            'borderRadius': '999px',
            'backgroundColor': dot_color,
            'flexShrink': 0,
        },
        **{'aria-hidden': 'true'},
    )
    header = dmc.Group(
        [dot, dmc.Text(team_name, fw=700, size='md', c='#0f172a')],
        gap=8,
        align='center',
        wrap='nowrap',
    )
    sections = [header]
    if starters or bench:
        if starters:
            sections.append(_roster_group('Starters', starters))
        if bench:
            sections.append(_roster_group('Bench' if starters else 'Roster', bench))
    else:
        sections.append(dmc.Text(PREGAME_EMPTY, size='sm', c='dimmed'))
    return dmc.Paper(
        dmc.Stack(sections, gap='sm'),
        withBorder=True,
        radius='md',
        p='md',
        shadow='xs',
        className='braves-card-wrapper pregame-roster-card',
    )


def render_pregame_roster_view(roster_payload, info=None):
    """Render the pre-tipoff note plus Away and Home Game-Day Roster cards."""
    if not isinstance(roster_payload, dict):
        return pregame_roster_skeleton()
    if roster_payload.get('error'):
        return pregame_roster_error()
    away = roster_payload.get('away') or {}
    home = roster_payload.get('home') or {}
    away_has = bool((away.get('starters') or []) or (away.get('bench') or []))
    home_has = bool((home.get('starters') or []) or (home.get('bench') or []))
    note = dmc.Text(PREGAME_NOTE, size='sm', c='dimmed', className='pregame-pending-note')
    if not away_has and not home_has:
        return dmc.Stack(
            [note, empty_state(PREGAME_EMPTY, PREGAME_EMPTY_NEXT)],
            gap='sm',
            className='pregame-roster-view',
        )
    away_title = (info or {}).get('away_team') or 'Away'
    home_title = (info or {}).get('home_team') or 'Home'
    grid = dmc.SimpleGrid(
        [
            _team_roster_card(away, _AWAY_DOT, away_title),
            _team_roster_card(home, _HOME_DOT, home_title),
        ],
        cols={'base': 1, 'md': 2},
        spacing='md',
    )
    return dmc.Stack([note, grid], gap='sm', className='pregame-roster-view')
