# -*- coding: utf-8 -*-
"""Stats possessions from a play-by-play frame, in the frame's own row order."""
import pandas as pd

from synergy_inbounder.logs import data as log_data

_IGNORE = {
    'main', 'substitution', 'videoReview', 'timeOut', 'fixture',
    'possessionArrow', 'assist', 'block', 'possession', 'foul', 'steal',
}
_LAST_FT = {'1Of1', '2Of2', '3Of3'}
_EARLIER_FT = {'1Of2', '1Of3', '2Of3'}
_FT_ORDINAL = {
    '1Of1': (1, 1),
    '1Of2': (2, 1),
    '2Of2': (2, 2),
    '1Of3': (3, 1),
    '2Of3': (3, 2),
    '3Of3': (3, 3),
}
_NON_POSSESSION_FOUL = {'technical', 'unsportsmanlike'}
_BARRIER_TYPES = {'2pt', '3pt', 'turnover', 'jumpBall', 'period'}
_FOUL_STOP = {'2pt', '3pt', 'rebound', 'turnover', 'jumpBall', 'period'}


def _missing(value):
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _made(value):
    return value == 1 or value is True


def _normalize_ft_slice(records, slice_indices, after_foul):
    """Return a virtual visit permutation for one barrier-free same-clock slice."""
    ft_positions = []
    ft_teams = set()
    for pos, idx in enumerate(slice_indices):
        rec = records[idx]
        if rec.get('eventType') != 'freeThrow':
            continue
        sub_type = rec.get('subType')
        entity = rec.get('entityId')
        if sub_type not in _FT_ORDINAL or _missing(entity):
            return slice_indices
        ft_positions.append(pos)
        ft_teams.add(str(entity))
    if not ft_positions or len(ft_teams) != 1:
        return slice_indices

    ordered = list(slice_indices)
    ft_team = records[slice_indices[ft_positions[0]]].get('entityId')
    sorted_ft_indices = sorted(
        (slice_indices[pos] for pos in ft_positions),
        key=lambda idx: _FT_ORDINAL[records[idx].get('subType')],
    )
    for pos, idx in zip(ft_positions, sorted_ft_indices):
        ordered[pos] = idx

    last_ft_slot = ft_positions[-1]
    last_ft_idx = ordered[last_ft_slot]
    last_ft_rec = records[last_ft_idx]
    last_ft_missed = (
        last_ft_rec.get('subType') in _LAST_FT
        and not _made(last_ft_rec.get('success'))
    )
    if last_ft_missed:
        moved_rebs = []
        kept_before = []
        for pos in range(last_ft_slot):
            idx = ordered[pos]
            rec = records[idx]
            if rec.get('eventType') == 'rebound':
                sub_type = rec.get('subType')
                entity = rec.get('entityId')
                is_opp_dreb = (
                    sub_type == 'defensive'
                    and not _missing(entity)
                    and not _same_id(entity, ft_team)
                )
                is_post_foul_oreb = (
                    after_foul
                    and sub_type == 'offensive'
                    and _same_id(entity, ft_team)
                )
                if is_opp_dreb or is_post_foul_oreb:
                    moved_rebs.append(idx)
                    continue
            kept_before.append(idx)
        if moved_rebs:
            ordered = kept_before + [last_ft_idx] + moved_rebs + ordered[last_ft_slot + 1:]

    if ordered != slice_indices:
        first = records[slice_indices[0]]
        log_data.debug(
            'possessions normalized same-clock FT cluster periodId=%s clock=%s raw=%s virtual=%s',
            first.get('periodId'),
            first.get('clock'),
            slice_indices,
            ordered,
        )
    return ordered


def _normalized_order(records, has_clock_cols):
    """Compute a virtual visit order normalizing same-clock FT/rebound glitches."""
    n = len(records)
    if not has_clock_cols or n < 2:
        return list(range(n))

    visit = []
    non_poss_ft = False
    last_barrier_was_foul = False
    cursor = 0
    while cursor < n:
        rec = records[cursor]
        pid = rec.get('periodId')
        clk = rec.get('clock')
        if _missing(pid) or _missing(clk):
            event_type = rec.get('eventType')
            sub_type = rec.get('subType')
            if event_type == 'foul':
                if sub_type in _NON_POSSESSION_FOUL:
                    non_poss_ft = True
                    last_barrier_was_foul = False
                elif sub_type != 'drawn':
                    last_barrier_was_foul = True
            elif event_type == 'freeThrow' and non_poss_ft:
                if sub_type in _LAST_FT:
                    non_poss_ft = False
            elif event_type == 'period' and sub_type == 'end':
                non_poss_ft = False
                last_barrier_was_foul = False
            elif event_type in _BARRIER_TYPES:
                non_poss_ft = False
                last_barrier_was_foul = False
            elif event_type not in _IGNORE and event_type != 'period':
                non_poss_ft = False
            visit.append(cursor)
            cursor += 1
            continue

        block_end = cursor + 1
        while block_end < n:
            nxt = records[block_end]
            if _same_id(nxt.get('periodId'), pid) and nxt.get('clock') == clk:
                block_end += 1
            else:
                break

        slice_indices = []
        slice_after_foul = last_barrier_was_foul
        for idx in range(cursor, block_end):
            row = records[idx]
            event_type = row.get('eventType')
            sub_type = row.get('subType')
            is_foul_barrier = event_type == 'foul' and sub_type != 'drawn'
            is_non_poss_ft_row = event_type == 'freeThrow' and non_poss_ft
            if event_type in _BARRIER_TYPES or is_foul_barrier or is_non_poss_ft_row:
                if slice_indices:
                    visit.extend(_normalize_ft_slice(records, slice_indices, slice_after_foul))
                    slice_indices = []
                visit.append(idx)
                if is_foul_barrier:
                    if sub_type in _NON_POSSESSION_FOUL:
                        non_poss_ft = True
                        last_barrier_was_foul = False
                    else:
                        last_barrier_was_foul = True
                elif is_non_poss_ft_row:
                    if sub_type in _LAST_FT:
                        non_poss_ft = False
                else:
                    if event_type != 'period' or sub_type == 'end':
                        non_poss_ft = False
                    last_barrier_was_foul = False
                slice_after_foul = last_barrier_was_foul
            else:
                if not slice_indices:
                    slice_after_foul = last_barrier_was_foul
                if event_type not in _IGNORE and event_type != 'period':
                    non_poss_ft = False
                slice_indices.append(idx)

        if slice_indices:
            visit.extend(_normalize_ft_slice(records, slice_indices, slice_after_foul))
        cursor = block_end

    return visit


def annotate_possessions(df):
    """Mark each stats possession in ``df`` without sorting it.

    A frame that already has ``poss_end``, ``poss_team_id``, and ``poss_id``
    is returned as-is. Callers share one annotation per report.

    ``poss_end`` is true on the row that ends a trip which included a shot,
    free throw, or turnover. ``poss_team_id`` is the offense, including when
    the end row is the opponent's defensive rebound. API ``possession`` events
    are not ends. Technical and unsportsmanlike free throws do not end a trip.
    A used trip with no rebound, turnover, or made shot still ends on its last
    row when the other team starts the next ball event. A non-last free throw
    that arrives after its made last free throw already closed the trip keeps
    that trip's id and does not start another.
    """
    ready = df is not None and all(
        name in getattr(df, 'columns', [])
        for name in ('poss_end', 'poss_team_id', 'poss_id')
    )
    if ready:
        return df
    columns = {
        'poss_end': pd.Series(dtype=bool),
        'poss_team_id': pd.Series(dtype=object),
        'poss_id': pd.Series(dtype=object),
    }
    if df is None or len(df) == 0 or 'eventType' not in getattr(df, 'columns', []):
        out = df.copy() if df is not None else pd.DataFrame()
        for name, empty in columns.items():
            out[name] = empty
        return out

    records = df.to_dict('records')
    has_clock_cols = 'periodId' in df.columns and 'clock' in df.columns
    visit_order = _normalized_order(records, has_clock_cols)
    poss_end = [False] * len(records)
    poss_team = [None] * len(records)
    poss_ids = [None] * len(records)
    teams = []
    open_team = None
    used = False
    trip_id = 0
    current_id = None
    last_live = None
    non_poss_ft = False
    attach_id = None
    attach_team = None

    def remember(entity):
        if _missing(entity) or entity in teams:
            return
        teams.append(entity)

    def other(team):
        rest = [item for item in teams if item != team]
        if len(rest) == 1:
            return rest[0]
        return None

    def start(team):
        nonlocal open_team, used, trip_id, current_id, last_live
        trip_id += 1
        current_id = trip_id
        open_team = team
        used = False
        last_live = None

    def close(index, team):
        nonlocal open_team, used, current_id, last_live
        if team is not None and used:
            poss_end[index] = True
            poss_team[index] = team
            poss_ids[index] = current_id
        open_team = None
        used = False
        current_id = None
        last_live = None

    def ensure(team):
        nonlocal open_team
        if open_team is None:
            start(team)
            return
        if open_team != team:
            if used and last_live is not None:
                close(last_live, open_team)
            else:
                open_team = None
            start(team)

    def clear_attach():
        nonlocal attach_id, attach_team
        attach_id = None
        attach_team = None

    def note_live(index):
        nonlocal last_live
        if used and open_team is not None:
            last_live = index

    def next_ball(walk_pos):
        cursor = walk_pos + 1
        while cursor < len(visit_order):
            rec = records[visit_order[cursor]]
            event_type = rec.get('eventType')
            if event_type == 'period' and rec.get('subType') in {'end', 'confirmed', 'pending'}:
                return rec
            if event_type not in _IGNORE and event_type != 'period':
                return rec
            cursor += 1
        return None

    for walk_pos, index in enumerate(visit_order):
        event = records[index]
        event_type = event.get('eventType')
        sub_type = event.get('subType')
        entity = event.get('entityId')
        if event_type == 'foul' and sub_type in _NON_POSSESSION_FOUL:
            non_poss_ft = True
            continue
        if event_type == 'freeThrow' and non_poss_ft:
            if sub_type in _LAST_FT:
                non_poss_ft = False
            continue
        if event_type == 'period':
            clear_attach()
            if sub_type == 'end':
                if open_team is not None:
                    poss_ids[index] = current_id
                    poss_team[index] = open_team
                close(index, open_team)
                non_poss_ft = False
            continue
        if event_type in _IGNORE or _missing(entity):
            continue
        non_poss_ft = False
        remember(entity)
        if current_id is not None and open_team is not None:
            poss_ids[index] = current_id
            poss_team[index] = open_team

        if event_type == 'jumpBall':
            clear_attach()
            if sub_type == 'won':
                ensure(entity)
                poss_ids[index] = current_id
                poss_team[index] = open_team
            continue
        if event_type in ('2pt', '3pt'):
            clear_attach()
            ensure(entity)
            used = True
            note_live(index)
            poss_ids[index] = current_id
            poss_team[index] = open_team
            if _made(event.get('success')):
                nxt = next_ball(walk_pos)
                and_one = (
                    nxt is not None
                    and nxt.get('eventType') == 'freeThrow'
                    and nxt.get('entityId') == entity
                )
                if not and_one:
                    close(index, entity)
            continue
        if event_type == 'freeThrow':
            if (
                sub_type in _EARLIER_FT
                and attach_id is not None
                and entity == attach_team
            ):
                poss_ids[index] = attach_id
                poss_team[index] = attach_team
                continue
            clear_attach()
            ensure(entity)
            used = True
            note_live(index)
            poss_ids[index] = current_id
            poss_team[index] = open_team
            if sub_type in _LAST_FT and _made(event.get('success')):
                closed_id = current_id
                close(index, entity)
                attach_id = closed_id
                attach_team = entity
            continue
        if event_type == 'rebound' and sub_type == 'offensive':
            clear_attach()
            ensure(entity)
            poss_ids[index] = current_id
            poss_team[index] = open_team
            note_live(index)
            continue
        if event_type == 'rebound' and sub_type == 'defensive':
            clear_attach()
            if open_team is not None and open_team != entity:
                close(index, open_team)
                start(entity)
                if not poss_end[index]:
                    poss_ids[index] = current_id
                    poss_team[index] = open_team
            elif open_team is None:
                start(entity)
                poss_ids[index] = current_id
                poss_team[index] = open_team
            else:
                note_live(index)
            continue
        if event_type == 'turnover':
            clear_attach()
            ensure(entity)
            used = True
            note_live(index)
            poss_ids[index] = current_id
            poss_team[index] = open_team
            close(index, entity)
            nxt_team = other(entity)
            if nxt_team is not None:
                start(nxt_team)
            continue

    out = df.copy()
    out['poss_end'] = poss_end
    out['poss_team_id'] = poss_team
    out['poss_id'] = poss_ids
    return out


def _same_id(left, right):
    if _missing(left) or _missing(right):
        return False
    return left == right or str(left) == str(right)


def lineup_credit_moves(df):
    """Move a free-throw trip's POSS and free throws back to the awarding foul.

    Returns ``(poss_moves, ft_moves)``. Each item is ``(source, destination)``
    using ``df`` index labels. A trip with no free throw is unchanged. When the
    awarding foul cannot be found, that credit stays on its original row.
    """
    if df is None or len(df) == 0:
        return [], []
    if 'poss_id' not in getattr(df, 'columns', []) or 'eventType' not in df.columns:
        return [], []

    labels = list(df.index)
    events = list(df['eventType'])
    if 'subType' in df.columns:
        subtypes = list(df['subType'])
    else:
        subtypes = [None] * len(df)
    poss_ids = list(df['poss_id'])
    if 'poss_end' in df.columns:
        poss_ends = [bool(value) if not _missing(value) else False for value in df['poss_end']]
    else:
        poss_ends = [False] * len(df)
    periods = list(df['periodId']) if 'periodId' in df.columns else [None] * len(df)
    clocks = list(df['clock']) if 'clock' in df.columns else [None] * len(df)

    def _norm_key(poss_id):
        if _missing(poss_id):
            return None
        return poss_id if not isinstance(poss_id, float) else int(poss_id) if poss_id.is_integer() else poss_id

    groups = {}
    order = []
    for pos, poss_id in enumerate(poss_ids):
        key = _norm_key(poss_id)
        if key is None:
            continue
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(pos)

    def awarding_foul(ft_pos, trip_key):
        ft_period = periods[ft_pos]
        ft_clock = clocks[ft_pos]
        has_clock = not _missing(ft_period) and not _missing(ft_clock)
        for pos in range(ft_pos - 1, -1, -1):
            event_type = events[pos]
            if (
                event_type == 'rebound'
                and has_clock
                and _norm_key(poss_ids[pos]) == trip_key
                and _same_id(periods[pos], ft_period)
                and clocks[pos] == ft_clock
            ):
                continue
            if event_type in _FOUL_STOP:
                return None
            if event_type == 'foul' and subtypes[pos] not in _NON_POSSESSION_FOUL:
                return labels[pos]
        return None

    poss_moves = []
    ft_moves = []
    for key in order:
        positions = groups[key]
        ft_positions = [pos for pos in positions if events[pos] == 'freeThrow']
        if not ft_positions:
            continue
        owner = awarding_foul(ft_positions[0], key)
        end_positions = [pos for pos in positions if poss_ends[pos]]
        if owner is not None and end_positions:
            end_label = labels[end_positions[-1]]
            if not _same_id(end_label, owner):
                poss_moves.append((end_label, owner))
        for pos in ft_positions:
            destination = awarding_foul(pos, key)
            source = labels[pos]
            if destination is not None and not _same_id(source, destination):
                ft_moves.append((source, destination))
    return poss_moves, ft_moves


def _period_id(value):
    if _missing(value):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def possession_counts(df, period_ids=None):
    """Map offense entity id to the number of ended possessions."""
    if df is None or len(df) == 0:
        return {}
    annotated = df if 'poss_end' in df.columns else annotate_possessions(df)
    wanted = None if period_ids is None else {int(period) for period in period_ids}
    ends = annotated['poss_end'].tolist()
    teams = annotated['poss_team_id'].tolist()
    periods = annotated['periodId'].tolist() if wanted is not None and 'periodId' in annotated.columns else None
    counts = {}
    if periods is None:
        for end, team in zip(ends, teams):
            if end == True and not _missing(team):  # noqa: E712
                counts[team] = counts.get(team, 0) + 1
    else:
        for end, team, pid in zip(ends, teams, periods):
            if end == True and not _missing(team) and _period_id(pid) in wanted:  # noqa: E712
                counts[team] = counts.get(team, 0) + 1
    return counts
