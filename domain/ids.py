# -*- coding: utf-8 -*-
"""Entity/person ID comparison, player-name, and shirt-number sorting helpers."""
import math
import re

_LABEL_KEY = re.compile(r'^((?:[A-Z]\.)+)(.+)$')


def _is_missing(value):
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    try:
        return bool(value != value)
    except TypeError:
        return True


def same_id(left, right):
    """Compare two entity or person IDs safely across int/str/NaN representations."""
    if _is_missing(left) or _is_missing(right):
        return False
    return str(left) == str(right)


def player_sort_key(label):
    """Family, then initials, so J.Lee sorts with K.Lee."""
    text = '' if label is None else str(label).strip()
    match = _LABEL_KEY.match(text)
    if not match:
        return (text.casefold(), '')
    return (match.group(2).casefold(), match.group(1).casefold())


def shirt_sort_key(shirt_number):
    """Sort numeric jersey numbers first, then non-numeric strings, then missing."""
    if shirt_number is None:
        return (2, 0, '')
    text = str(shirt_number).strip()
    if not text:
        return (2, 0, '')
    try:
        return (0, int(text), '')
    except ValueError:
        return (1, 0, text)


def shirt_label(person_id, id_table, roster_by_id):
    """Format `#shirt Name` when a shirt number is known, otherwise `Name`."""
    from synergy_inbounder.names import person_name

    name = person_name(id_table, person_id)
    shirt = (roster_by_id.get(person_id) or roster_by_id.get(str(person_id)) or {}).get('shirtNumber')
    if shirt not in (None, ''):
        return f'#{shirt} {name}'
    return name
