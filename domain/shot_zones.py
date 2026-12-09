# -*- coding: utf-8 -*-
"""Pure 13-zone half-court shot geometry, basket folding, and eFG% zone math."""
from decimal import Decimal, ROUND_HALF_UP

from domain.clocks import clock_to_seconds
from domain.ids import same_id, shirt_sort_key
from domain.periods import build_period_chips, period_matches
from domain.rates import num, shot_made
from synergy_inbounder.logs import data as log_data
from ui.tokens import AWAY_SLATE, BRAVES_BLUE_PRIMARY, HOT_ZONE_RED

HOT = HOT_ZONE_RED
MID = AWAY_SLATE
COLD = BRAVES_BLUE_PRIMARY
COURT_W = 380.0
HALF_Y = 354.3
_CURVE_STEPS = 24
_EDGE_EPS = 1.0
_OPP_RESCUE_MAX_DIST = 35.0
_HEAVE_CLOCK_MAX_SEC = 4.0
TWO_PT_AREAS = (1, 2, 7, 3, 6, 4, 5)
THREE_PT_AREAS = (12, 8, 11, 9, 10, 13)

# (area, tx, ty, path d or None, rect (w, h) or None). Paths are local to tx,ty.
ZONE_ART = (
    (13, 0, 307, None, (380, 93)),
    (12, 0, 0, "M23.87,76.15h0c-.11-13.66-.51-63.42-.63-76.15H0V81.92l24.03-4.92c-.05-.28-.11-.56-.16-.85", None),
    (8, 344, 0, "M12.84,76.15h-.02c-.05,.31-.12,.61-.17,.91l23.81,4.88V0H12.84V76.15Z", None),
    (11, 0, 77, "M135.93,129.09L45.01,229.87H0V4.92L24.03,0c10.74,59.39,54.63,110.03,111.9,129.09", None),
    (9, 245, 77, "M134.59,4.88V229.81h-43.35L0,128.65C56.74,109.3,100.1,58.99,110.79,0l23.8,4.88Z", None),
    (10, 45, 206, "M145.27,9.34c-18.44,.02-36.77-3.01-54.24-8.96L0,101H292L200.63,0c-17.81,6.2-36.52,9.35-55.36,9.34", None),
    (7, 23, 0, "M.63,76.1c.05,.3,.12,.6,.17,.9l104.95-21.5V0H0C.11,12.47,.52,62.71,.63,76.1Z", None),
    (3, 251, 0, "M0,55.52l105.18,21.54c.56-1.15,0-75.87,.19-77.06H0V55.52Z", None),
    (6, 24, 56, "M104.95,0L0,21.5c8.69,46.58,36.54,87.37,76.75,112.44l28.21-45.44V0Z", None),
    (4, 251, 56, "M105.28,21.54L.1,0V88.48h-.1l28.3,45.59c40.32-25.04,68.25-65.87,76.98-112.53", None),
    (5, 101, 144, "M28.21,0L0,45.44c42.69,26.9,97,32.88,144.6,16.28,11.83-4.1,23.17-9.51,33.81-16.13L150.1,0H28.21Z", None),
    (2, 129, 0, "M0,0V144H121.99V0H0ZM21.39,32H100.6c2.81,56.2-82.01,56.22-79.21,0Z", None),
    (1, 150, 32, "M.07,0C-2.73,56.22,82.09,56.2,79.28,0H.07Z", None),
)

# Shared edges belong to the zone closer to the rim.
CLOSER_FIRST = (1, 2, 7, 3, 6, 4, 5, 12, 8, 11, 9, 10, 13)


def format_fg_percent(makes, attempts):
    """One decimal, half-up. Zero attempts is a dash."""
    if attempts is None or int(attempts) <= 0:
        return "-"
    ratio = (Decimal(int(makes)) / Decimal(int(attempts))) * Decimal(100)
    text = ratio.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{text}%"


def zone_appearance(twos_made, threes_made, attempts, court_attempts):
    """FG label, make/attempt line, eFG fill, and share opacity for one zone."""
    attempts_n = int(attempts or 0)
    if attempts_n <= 0:
        return {"fg": "-", "count": "", "fill": None, "opacity": None}
    twos_n = int(twos_made or 0)
    threes_n = int(threes_made or 0)
    numer = 2 * twos_n + 3 * threes_n
    if numer >= attempts_n:
        fill = HOT
    elif 5 * numer >= 4 * attempts_n:
        fill = MID
    else:
        fill = COLD
    court_n = int(court_attempts or 0)
    share = attempts_n / court_n if court_n else 0
    opacity = min(0.45, max(0.20, share / 0.25)) if court_n else None
    return {
        "fg": format_fg_percent(twos_n + threes_n, attempts_n),
        "count": f"{twos_n + threes_n} / {attempts_n}",
        "fill": fill,
        "opacity": opacity,
    }


def period_chips(period_ids):
    """Box Score chip order from play-by-play period ids."""
    return build_period_chips(period_ids)


def player_options(events, team_id):
    """All, then players with a full-game 2pt or 3pt attempt, jersey order."""
    found = {}
    for row in _shot_rows(events):
        if not same_id(row["team"], team_id) or row["person"] is None:
            continue
        key = str(row["person"])
        slot = found.get(key)
        if slot is None:
            found[key] = {"id": key, "shirt": row["shirt"], "name": row["name"] or key}
            continue
        if slot["shirt"] in (None, "") and row["shirt"] not in (None, ""):
            slot["shirt"] = row["shirt"]
        if row["name"] and slot["name"] == key:
            slot["name"] = row["name"]
    people = sorted(found.values(), key=lambda person: (shirt_sort_key(person["shirt"]), person["name"]))
    options = [{"value": "all", "label": "All"}]
    for person in people:
        shirt = person["shirt"]
        if shirt in (None, ""):
            label = str(person["name"])
        else:
            label = f"#{shirt} {person['name']}"
        options.append({"value": person["id"], "label": label})
    return options


def _blank_totals():
    return {area: {"two_m": 0, "three_m": 0, "attempts": 0} for area in range(1, 14)}


def _appearances(totals, placed):
    zones = []
    for area in range(1, 14):
        bucket = totals[area]
        look = zone_appearance(bucket["two_m"], bucket["three_m"], bucket["attempts"], placed)
        look["area"] = area
        zones.append(look)
    return zones


def court_totals(events, team_id, period="all", player_id="all", fixture_id=None):
    """Makes and attempts for one team after period and player filters.

    Basket side is voted from that team's shots in the period, before the
    player filter. A tie with both sides greater than zero logs one warning
    and still uses the right basket. Opposite-half 2pt attempts and non-heave
    3pt attempts within 35% of the opposite baseline fold onto the opposite
    basket; remaining opposite-half 3pt heaves land in area 13.
    """
    rows = [row for row in _shot_rows(events) if same_id(row["team"], team_id) and row["x"] is not None and row["y"] is not None]
    grouped = {}
    for row in rows:
        grouped.setdefault(row["period"], []).append(row)
    sides = {}
    for period_id, group in grouped.items():
        lefts, rights = _side_counts(group)
        _log_tied_basket(fixture_id, team_id, period_id, lefts, rights)
        sides[period_id] = "right" if rights >= lefts else "left"
    totals = _blank_totals()
    placed = 0
    for row in rows:
        if not period_matches(row["period"], period) or not _player_ok(row["person"], player_id):
            continue
        area = _classify_shot(row, sides.get(row["period"], "right"))
        if area is None:
            continue
        bucket = totals[area]
        bucket["attempts"] += 1
        placed += 1
        if row["made"]:
            if row["kind"] == "3pt":
                bucket["three_m"] += 1
            else:
                bucket["two_m"] += 1
    return totals, placed


def court_zones(events, team_id, period="all", player_id="all", fixture_id=None):
    """Thirteen zones for one team after period and player filters."""
    totals, placed = court_totals(
        events, team_id, period=period, player_id=player_id, fixture_id=fixture_id,
    )
    return _appearances(totals, placed)


def _add_totals(total, part):
    for area, bucket in part.items():
        slot = total[area]
        slot["two_m"] += bucket["two_m"]
        slot["three_m"] += bucket["three_m"]
        slot["attempts"] += bucket["attempts"]


def fixture_shot_summary(events, fixture_id=None):
    """Per-team, per-period 13-zone totals for one fixture's play-by-play.

    Votes each team's basket per period using all shots in that period, then
    aggregates ``{two_m, three_m, attempts}`` per ``(team_str, period_int)``
    so season shot charts can aggregate past raw play-by-play LRU eviction.
    """
    all_rows = [
        row for row in _shot_rows(events)
        if row["team"] is not None and row["x"] is not None and row["y"] is not None
    ]
    by_team_period = {}
    for row in all_rows:
        team_key = str(row["team"])
        by_team_period.setdefault(team_key, {}).setdefault(row["period"], []).append(row)
    by_team = {}
    for team_key, period_groups in by_team_period.items():
        per_period = {}
        for period_id, group in period_groups.items():
            lefts, rights = _side_counts(group)
            _log_tied_basket(fixture_id, team_key, period_id, lefts, rights)
            side = "right" if rights >= lefts else "left"
            totals = _blank_totals()
            placed = 0
            for row in group:
                area = _classify_shot(row, side)
                if area is None:
                    continue
                bucket = totals[area]
                bucket["attempts"] += 1
                placed += 1
                if row["made"]:
                    if row["kind"] == "3pt":
                        bucket["three_m"] += 1
                    else:
                        bucket["two_m"] += 1
            per_period[period_id] = {"totals": totals, "placed": placed}
        by_team[team_key] = per_period
    return {"by_team": by_team}


def _sum_summary_periods(summary, team_key, period):
    totals = _blank_totals()
    placed = 0
    per_period = ((summary or {}).get("by_team") or {}).get(str(team_key)) or {}
    for period_id, entry in per_period.items():
        if not period_matches(period_id, period):
            continue
        _add_totals(totals, entry.get("totals") or {})
        placed += int(entry.get("placed") or 0)
    return totals, placed


def season_zones_with_coverage(games, team_id, period="all"):
    """Sum one team's zones and the other side's zones across games, with coverage counts.

    Each game votes its own baskets, then the makes and attempts are added.
    Uses ``game["shot_summary"]`` when raw ``pbp`` was evicted. Returns
    ``(own_zones, opp_zones, games_ok, games_matched)``.
    """
    own_totals = _blank_totals()
    opp_totals = _blank_totals()
    own_placed = 0
    opp_placed = 0
    own = str(team_id)
    matched = 0
    ok = 0
    for game in games or []:
        home = "" if game.get("home") is None else str(game.get("home"))
        away = "" if game.get("away") is None else str(game.get("away"))
        if own == home:
            other = away
        elif own == away:
            other = home
        else:
            continue
        matched += 1
        events = game.get("pbp")
        summary = game.get("shot_summary")
        if events is None and summary is None:
            continue
        ok += 1
        fixture_id = game.get("fixture_id")
        if events is not None:
            part, placed = court_totals(events, own, period=period, fixture_id=fixture_id)
        else:
            part, placed = _sum_summary_periods(summary, own, period)
        _add_totals(own_totals, part)
        own_placed += placed
        if not other:
            continue
        if events is not None:
            part, placed = court_totals(events, other, period=period, fixture_id=fixture_id)
        else:
            part, placed = _sum_summary_periods(summary, other, period)
        _add_totals(opp_totals, part)
        opp_placed += placed
    return _appearances(own_totals, own_placed), _appearances(opp_totals, opp_placed), ok, matched


def season_zones(games, team_id, period="all"):
    """Sum one team's zones and the other side's zones across games.

    Each game votes its own baskets, then the makes and attempts are added.
    A game with neither play-by-play nor a cached shot summary is skipped.
    """
    own_zones, opp_zones, _ok, _matched = season_zones_with_coverage(
        games, team_id, period=period,
    )
    return own_zones, opp_zones


def _rows(events):
    if events is None:
        return []
    if hasattr(events, "to_dict"):
        return events.to_dict("records")
    return list(events)


def _shot_rows(events):
    rows = []
    for item in _rows(events):
        kind = str(item.get("eventType") or "").strip().lower()
        if kind not in ("2pt", "3pt"):
            continue
        period = num(item.get("periodId"))
        if period is None:
            continue
        person = item.get("personId")
        if person is None or (isinstance(person, float) and person != person):
            person = None
        elif person is not None:
            person = str(person)
        name = item.get("Player")
        if name is None or (isinstance(name, float) and name != name):
            name = item.get("player")
        if isinstance(name, float) and name != name:
            name = None
        shirt = item.get("shirtNumber")
        if shirt is None or (isinstance(shirt, float) and shirt != shirt) or shirt == "":
            shirt = None
        else:
            shirt = str(shirt).strip()
            if shirt.endswith(".0") and shirt[:-2].isdigit():
                shirt = shirt[:-2]
        rows.append({
            "team": None if item.get("entityId") is None or (isinstance(item.get("entityId"), float) and item.get("entityId") != item.get("entityId")) else str(item.get("entityId")),
            "person": person,
            "name": None if name is None else str(name),
            "shirt": shirt,
            "period": int(period),
            "kind": kind,
            "made": shot_made(item.get("success")),
            "x": num(item.get("x")),
            "y": num(item.get("y")),
            "clock_seconds": clock_to_seconds(item.get("clock")),
        })
    return rows


def _player_ok(person, selected):
    if selected in (None, "", "all"):
        return True
    return str(person) == str(selected)


def _side_counts(rows):
    rights = sum(1 for row in rows if row["x"] is not None and row["x"] >= 50)
    lefts = sum(1 for row in rows if row["x"] is not None and row["x"] < 50)
    return lefts, rights


def _log_tied_basket(fixture_id, team_id, period_id, lefts, rights):
    if lefts <= 0 or lefts != rights:
        return
    log_data.warning(
        "shot chart basket tied fixture=%s team=%s period=%s left=%s right=%s",
        "" if fixture_id is None else fixture_id,
        team_id,
        period_id,
        lefts,
        rights,
    )


def _offensive_side(rows):
    lefts, rights = _side_counts(rows)
    return "right" if rights >= lefts else "left"


def _clamp_percent(value):
    return max(0.0, min(100.0, float(value)))


def _fold(x, y, side):
    xc = _clamp_percent(x)
    yc = _clamp_percent(y)
    if side == "right":
        if xc < 50.0:
            return None
        distance = 100.0 - xc
        y_norm = yc
    else:
        if xc > 50.0:
            return None
        distance = xc
        y_norm = 100.0 - yc
    if distance > 50.0:
        return None
    return (y_norm / 100.0) * COURT_W, (distance / 50.0) * HALF_Y


def _classify_shot(row, side):
    x = row["x"]
    y = row["y"]
    kind = row.get("kind")
    point = _fold(x, y, side)
    if point is not None:
        return _zone_for_kind(point[0], point[1], kind)
    xc = _clamp_percent(x)
    opp_side = "left" if side == "right" else "right"
    dist_opp = xc if side == "right" else (100.0 - xc)
    clock_seconds = row.get("clock_seconds")
    if kind == "2pt" or (
        dist_opp < _OPP_RESCUE_MAX_DIST
        and (clock_seconds is None or clock_seconds > _HEAVE_CLOCK_MAX_SEC)
    ):
        opp_point = _fold(x, y, opp_side)
        if opp_point is None:
            return None
        return _zone_for_kind(opp_point[0], opp_point[1], kind)
    return 13


def _read_number(text, index):
    size = len(text)
    while index < size and text[index] in " ,\t\r\n":
        index += 1
    if index >= size:
        raise ValueError("svg path ended early")
    start = index
    if text[index] in "+-":
        index += 1
    if index >= size or (not text[index].isdigit() and text[index] != "."):
        raise ValueError("svg path expected a number")
    seen_dot = False
    while index < size and (text[index].isdigit() or (text[index] == "." and not seen_dot)):
        if text[index] == ".":
            seen_dot = True
        index += 1
    return float(text[start:index]), index


def _cubic(p0, p1, p2, p3):
    points = []
    for step in range(1, _CURVE_STEPS + 1):
        t = step / _CURVE_STEPS
        u = 1 - t
        points.append((
            (u ** 3) * p0[0] + 3 * (u ** 2) * t * p1[0] + 3 * u * (t ** 2) * p2[0] + (t ** 3) * p3[0],
            (u ** 3) * p0[1] + 3 * (u ** 2) * t * p1[1] + 3 * u * (t ** 2) * p2[1] + (t ** 3) * p3[1],
        ))
    return points


def _rings(d, tx, ty):
    rings = []
    ring = []
    cx = cy = 0.0
    sx = sy = 0.0
    index = 0
    size = len(d)
    cmd = None

    def end_ring():
        nonlocal ring
        if len(ring) >= 3:
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            rings.append(ring)
        ring = []

    def add(x, y):
        ring.append((x + tx, y + ty))

    while index < size:
        char = d[index]
        if char.isalpha():
            cmd = char
            index += 1
            if cmd in "Zz":
                end_ring()
                cx, cy = sx, sy
            continue
        if char in " ,\t\r\n":
            index += 1
            continue
        if cmd in "Mm":
            x, index = _read_number(d, index)
            y, index = _read_number(d, index)
            nx, ny = (x, y) if cmd == "M" else (cx + x, cy + y)
            end_ring()
            add(nx, ny)
            cx, cy = nx, ny
            sx, sy = nx, ny
            cmd = "L" if cmd == "M" else "l"
            continue
        if cmd in "Ll":
            x, index = _read_number(d, index)
            y, index = _read_number(d, index)
            nx, ny = (x, y) if cmd == "L" else (cx + x, cy + y)
            add(nx, ny)
            cx, cy = nx, ny
            continue
        if cmd in "Hh":
            x, index = _read_number(d, index)
            nx = x if cmd == "H" else cx + x
            add(nx, cy)
            cx = nx
            continue
        if cmd in "Vv":
            y, index = _read_number(d, index)
            ny = y if cmd == "V" else cy + y
            add(cx, ny)
            cy = ny
            continue
        if cmd in "Cc":
            nums = []
            for _ in range(6):
                number, index = _read_number(d, index)
                nums.append(number)
            if cmd == "C":
                p1 = (nums[0], nums[1])
                p2 = (nums[2], nums[3])
                p3 = (nums[4], nums[5])
            else:
                p1 = (cx + nums[0], cy + nums[1])
                p2 = (cx + nums[2], cy + nums[3])
                p3 = (cx + nums[4], cy + nums[5])
            for point in _cubic((cx, cy), p1, p2, p3):
                add(point[0], point[1])
            cx, cy = p3
            continue
        raise ValueError(f"unsupported svg path command {cmd}")
    end_ring()
    return rings


def _seg_dist(px, py, ax, ay, bx, by):
    dx = bx - ax
    dy = by - ay
    length = dx * dx + dy * dy
    if length == 0:
        return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
    qx = ax + t * dx
    qy = ay + t * dy
    return ((px - qx) ** 2 + (py - qy) ** 2) ** 0.5


def _ring_hit(rings, x, y):
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            if _seg_dist(x, y, x1, y1, x2, y2) <= _EDGE_EPS:
                return True
    crossings = 0
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            if (y1 > y) != (y2 > y):
                xint = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
                if xint > x:
                    crossings += 1
    return crossings % 2 == 1


def _rect_hit(tx, ty, width, height, x, y):
    return (tx - _EDGE_EPS) <= x <= (tx + width + _EDGE_EPS) and (ty - _EDGE_EPS) <= y <= (ty + height + _EDGE_EPS)


def _build_art():
    art = {}
    hits = {}
    area_rings = {}
    for area, tx, ty, d, rect in ZONE_ART:
        art[area] = {"tx": tx, "ty": ty, "d": d, "rect": rect}
        if rect:
            width, height = rect
            rings = [[(tx, ty), (tx + width, ty), (tx + width, ty + height), (tx, ty + height), (tx, ty)]]
            area_rings[area] = rings
            hits[area] = lambda x, y, tx=tx, ty=ty, width=width, height=height: _rect_hit(tx, ty, width, height, x, y)
        else:
            rings = _rings(d, tx, ty)
            area_rings[area] = rings
            hits[area] = lambda x, y, rings=rings: _ring_hit(rings, x, y)
    return art, hits, area_rings


ART, _HITS, _AREA_RINGS = _build_art()


def _zone_at(x, y):
    for area in CLOSER_FIRST:
        if _HITS[area](x, y):
            return area
    return None


def _dist_to_area(area, x, y):
    if _HITS[area](x, y):
        return 0.0
    best = float("inf")
    for ring in _AREA_RINGS[area]:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            dist = _seg_dist(x, y, x1, y1, x2, y2)
            if dist < best:
                best = dist
    return best


def _zone_for_kind(x, y, kind):
    raw_area = _zone_at(x, y)
    if kind not in ("2pt", "3pt"):
        return raw_area
    allowed = THREE_PT_AREAS if kind == "3pt" else TWO_PT_AREAS
    if raw_area in allowed:
        return raw_area
    return min(
        allowed,
        key=lambda area: (round(_dist_to_area(area, x, y), 6), CLOSER_FIRST.index(area)),
    )
