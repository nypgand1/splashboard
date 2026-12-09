# -*- coding: utf-8 -*-
"""Cache Module 2: Unified Finished Fixture Frame Store & Season Bundle State.

Consolidates:
- Per-fixture frames (`playbyplay_df`, `team_df`, `periods_df`, `roster`, `starters`)
- Season bundle state (`schedule`, `totals`, `periods`, `id_table`, `stamp`, `fetched_at`)
- Team rotation per-fixture facts, starters, shirts, and walked rotation summaries
- Pin-based lifecycle eviction (`pin_open` multi-user LRU, `pin_home`, `pin_season`)
- Shared ``SingleflightGroup`` for concurrent fixture downloads
"""
from collections import OrderedDict
from dataclasses import dataclass, field
import threading

from inbound.cache.singleflight import SingleflightGroup
from inbound.cache.wall_clock import elapsed_since, wall_now
from synergy_inbounder.game_status import is_finished_status, normalize_status
from synergy_inbounder.live_budget import SHORT_CACHE_SECONDS

OPEN_PIN_LRU_LIMIT = 8
PIN_OPEN_LIMIT = OPEN_PIN_LRU_LIMIT
HOME_PIN_LRU_LIMIT = 4
REPORT_CACHE_LIMIT = OPEN_PIN_LRU_LIMIT + HOME_PIN_LRU_LIMIT
RAW_PBP_LRU_LIMIT = 24
LINEUP_SUMMARY_LRU_LIMIT = 120
PBP_SUMMARY_LRU_LIMIT = 200
ROTATION_SUMMARY_LRU_LIMIT = 200
SHOT_SUMMARY_LRU_LIMIT = 200
SEASON_BUNDLE_LRU_LIMIT = 12
ON_OFF_SCOPE_LRU_LIMIT = 48

_lock = threading.Lock()
_singleflight = SingleflightGroup()
_frames = {}
_raw_pbp_lru = OrderedDict()
_open_pins = {}
_home_pins = {}
_season_pins = {}
_latest_snapshots = {}
_bundle_version_seq = 0

# Consolidated from team_season._bundles
_bundles = OrderedDict()

# Consolidated from team_rotation (_STARTERS, _SHIRTS, _FACTS, _FACT_ATTEMPTS, _SUMMARIES, _SHIRT_SOURCE)
_starters = {}
_shirts = {}
_facts = {}
_fact_attempts = set()
_summaries = OrderedDict()
_lineup_summaries = OrderedDict()
_pbp_summaries = OrderedDict()
_shot_summaries = OrderedDict()
_on_off_scopes = OrderedDict()
_released_frames = set()
_shirt_source = {}
_STARTERS = _starters
_SHIRTS = _shirts
_FACTS = _facts
_FACT_ATTEMPTS = _fact_attempts
_SUMMARIES = _summaries
_LINEUP_SUMMARIES = _lineup_summaries
_PBP_SUMMARIES = _pbp_summaries
_SHOT_SUMMARIES = _shot_summaries
_SHIRT_SOURCE = _shirt_source


@dataclass(frozen=True)
class LatestSeasonSnapshot:
    """Immutable 2-slot RAM snapshot for one active latest season (PLG or EASL)."""
    org_id: str
    season_id: str
    data_version: int
    synced_at_epoch: float
    content_hash: str
    stamp: str
    bundle: dict
    totals_by_key: dict = field(default_factory=dict)
    periods_by_key: dict = field(default_factory=dict)
    entities_by_fixture: dict = field(default_factory=dict)
    pbp_summaries: dict = field(default_factory=dict)
    shot_summaries: dict = field(default_factory=dict)
    rotation_summaries: dict = field(default_factory=dict)
    lineup_summaries: dict = field(default_factory=dict)
    facts: dict = field(default_factory=dict)
    starters: dict = field(default_factory=dict)
    shirts: dict = field(default_factory=dict)
    fixtures_meta: dict = field(default_factory=dict)
    sync_warning: str = ''


class FixtureFrame(object):
    def __init__(self, organization_id, fixture_id):
        self.organization_id = organization_id
        self.fixture_id = str(fixture_id)
        self.status = ''
        self.playbyplay_df = None
        self.evicted_pbp_id = None
        self.team_df = None
        self.periods_df = None
        self.roster = None
        self.starters = None
        self.pbp_failed = False
        self.times = {}


def _key(organization_id, fixture_id):
    return (organization_id, str(fixture_id))


def _fact_key(organization_id, fixture_id):
    return (str(organization_id), str(fixture_id))


def clear():
    """Clear all fixture frames, pins, season bundles, latest snapshots, and rotation facts."""
    global _bundle_version_seq
    with _lock:
        _frames.clear()
        _raw_pbp_lru.clear()
        _open_pins.clear()
        _home_pins.clear()
        _season_pins.clear()
        _latest_snapshots.clear()
        _bundles.clear()
        _bundle_version_seq = 0
        _starters.clear()
        _shirts.clear()
        _facts.clear()
        _fact_attempts.clear()
        _summaries.clear()
        _lineup_summaries.clear()
        _pbp_summaries.clear()
        _shot_summaries.clear()
        _on_off_scopes.clear()
        _released_frames.clear()
        _shirt_source.clear()
    _singleflight.clear()


def clear_team_stats_cache():
    with _lock:
        _bundles.clear()
        _latest_snapshots.clear()


def clear_latest_snapshots():
    with _lock:
        _latest_snapshots.clear()


def get_latest_snapshot(org_id, season_id):
    key = (str(org_id), str(season_id))
    with _lock:
        return _latest_snapshots.get(key)


def set_latest_snapshot(org_id, season_id, snapshot):
    key = (str(org_id), str(season_id))
    with _lock:
        prev = _latest_snapshots.get(key)
        _latest_snapshots[key] = snapshot
        if prev is not None and getattr(prev, 'data_version', None) != getattr(snapshot, 'data_version', None):
            _invalidate_on_off_scopes_locked(key[0], key[1])


def _latest_fixture_lookup_locked(org_id, fixture_id, attr_name):
    org_str = str(org_id)
    fid = str(fixture_id)
    for (s_org, _s_id), snap in _latest_snapshots.items():
        if s_org != org_str:
            continue
        table = getattr(snap, attr_name, None)
        if isinstance(table, dict) and fid in table:
            val = table[fid]
            if val is not None:
                return val
    return None


def _invalidate_on_off_scopes_locked(org_str, season_str=None):
    for skey in list(_on_off_scopes.keys()):
        if not skey or str(skey[0]) != org_str:
            continue
        if season_str is not None and (len(skey) < 2 or str(skey[1]) != season_str):
            continue
        _on_off_scopes.pop(skey, None)


def invalidate_on_off_scopes(org_id, season_id=None):
    with _lock:
        _invalidate_on_off_scopes_locked(
            str(org_id),
            None if season_id is None else str(season_id),
        )


def clear_rotation_cache():
    with _lock:
        _starters.clear()
        _shirts.clear()
        _facts.clear()
        _fact_attempts.clear()
        _summaries.clear()
        _lineup_summaries.clear()
        _pbp_summaries.clear()
        _shot_summaries.clear()
        _on_off_scopes.clear()
        _released_frames.clear()
        _shirt_source.clear()


def _seasons_containing_fixture_locked(org_str, fid):
    affected = set()
    for (org, sid), fids in _season_pins.items():
        if str(org) == org_str and fid in fids:
            affected.add(str(sid))
    for (org, sid), entry in _bundles.items():
        if str(org) != org_str:
            continue
        for row in (entry or {}).get('schedule') or ():
            if str((row or {}).get('fixtureId') or '') == fid:
                affected.add(str(sid))
                break
    for (org, sid), snap in _latest_snapshots.items():
        if str(org) != org_str:
            continue
        if fid in (getattr(snap, 'fixtures_meta', None) or {}):
            affected.add(str(sid))
    return affected


def _purge_lineup_summary_locked(organization_id, fixture_id, season_id=None):
    """Drop one fixture's lineup summary and affected (org_id, season_id) On/Off scopes."""
    org_str = str(organization_id)
    fid = str(fixture_id)
    lkey = (org_str, fid)
    _lineup_summaries.pop(lkey, None)
    if season_id is not None:
        _invalidate_on_off_scopes_locked(org_str, str(season_id))
        return
    affected = _seasons_containing_fixture_locked(org_str, fid)
    if affected:
        for sid in affected:
            _invalidate_on_off_scopes_locked(org_str, sid)
    else:
        latest_seasons = {sid for (o, sid) in _latest_snapshots.keys() if o == org_str}
        for skey in list(_on_off_scopes.keys()):
            if not skey or str(skey[0]) != org_str:
                continue
            if len(skey) >= 2 and str(skey[1]) in latest_seasons:
                continue
            _on_off_scopes.pop(skey, None)


def _purge_summaries_locked(organization_id, fixture_id, drop_confirmed=True):
    """Drop summaries keyed on this fixture.

    When ``drop_confirmed`` is False (used by ``_drop_released`` during
    ``pin_season`` eviction), finalized ``CONFIRMED`` lineup summaries stay in
    the bounded ``_lineup_summaries`` LRU while raw frames, other season
    summaries, and unconfirmed entries are released.
    """
    org_str = str(organization_id)
    fid = str(fixture_id)
    lkey = (org_str, fid)
    for cache in (_summaries, _pbp_summaries, _shot_summaries):
        cache.pop(lkey, None)
    if drop_confirmed:
        _purge_lineup_summary_locked(org_str, fid)
    else:
        entry = _lineup_summaries.get(lkey)
        if entry is not None and not entry.get('confirmed'):
            _lineup_summaries.pop(lkey, None)


def _summary_matches_frame_locked(org_id, fixture_id, pbp_id):
    frame = _frames.get(_key(org_id, fixture_id))
    if frame is None:
        frame = _frames.get(_key(str(org_id), fixture_id))
    if frame is None:
        return (str(org_id), str(fixture_id)) not in _released_frames
    if frame.playbyplay_df is not None:
        return id(frame.playbyplay_df) == pbp_id
    return frame.evicted_pbp_id is not None and frame.evicted_pbp_id == pbp_id


def _get_summary_locked(cache, org_id, fixture_id, pbp_id=None, allow_confirmed=False):
    lkey = (str(org_id), str(fixture_id))
    entry = cache.get(lkey)
    if entry is None:
        return None
    matches_pbp = pbp_id is not None and entry.get('pbp_id') == pbp_id
    matches_confirmed = bool(allow_confirmed and entry.get('confirmed'))
    if not matches_pbp and not matches_confirmed:
        return None
    cache.move_to_end(lkey)
    return entry.get('summary')


def _set_summary_locked(cache, limit, org_id, fixture_id, pbp_id, summary, confirmed=False):
    lkey = (str(org_id), str(fixture_id))
    if pbp_id is not None and not _summary_matches_frame_locked(org_id, fixture_id, pbp_id):
        return
    cache[lkey] = {
        'pbp_id': pbp_id,
        'confirmed': bool(confirmed),
        'summary': summary,
    }
    cache.move_to_end(lkey)
    while len(cache) > limit:
        cache.popitem(last=False)


def _protected_report_ids_locked(organization_id):
    pinned = set()
    open_lru = _open_pins.get(organization_id)
    if isinstance(open_lru, OrderedDict):
        pinned.update(open_lru.keys())
    elif open_lru:
        pinned.add(str(open_lru))
    home_lru = _home_pins.get(organization_id)
    if isinstance(home_lru, OrderedDict):
        pinned.update(home_lru.keys())
    elif home_lru:
        pinned.update(home_lru)
    return pinned


def _evict_raw_pbp_locked():
    """Cap raw playbyplay_df DataFrames in RAM to RAW_PBP_LRU_LIMIT on CONFIRMED unpinned fixtures."""
    if len(_raw_pbp_lru) <= RAW_PBP_LRU_LIMIT:
        return
    for key in list(_raw_pbp_lru.keys()):
        if len(_raw_pbp_lru) <= RAW_PBP_LRU_LIMIT:
            break
        org_id, fid = key
        if fid in _protected_report_ids_locked(org_id):
            continue
        frame = _frames.get(key)
        if frame is None:
            _raw_pbp_lru.pop(key, None)
            continue
        if normalize_status(frame.status) != 'CONFIRMED':
            continue
        if frame.playbyplay_df is not None:
            frame.evicted_pbp_id = id(frame.playbyplay_df)
        frame.playbyplay_df = None
        frame.times.pop('playbyplay_df', None)
        _raw_pbp_lru.pop(key, None)


def peek(organization_id, fixture_id):
    key = _key(organization_id, fixture_id)
    with _lock:
        frame = _frames.get(key)
        if frame is not None and frame.playbyplay_df is not None and key in _raw_pbp_lru:
            _raw_pbp_lru.move_to_end(key)
        return frame


def invalidate_piece(organization_id, fixture_id, piece):
    """Drop one parsed piece so the next read does not treat it as fresh."""
    with _lock:
        if piece == 'playbyplay_df':
            _purge_lineup_summary_locked(organization_id, fixture_id)
        frame = _frames.get(_key(organization_id, fixture_id))
        if frame is None:
            return
        setattr(frame, piece, None)
        frame.times.pop(piece, None)
        if piece == 'playbyplay_df':
            frame.evicted_pbp_id = None
            frame.pbp_failed = False
            _raw_pbp_lru.pop(_key(organization_id, fixture_id), None)
            _purge_summaries_locked(organization_id, fixture_id, drop_confirmed=True)


def mark_stale(organization_id, fixture_id):
    """Drop parsed pieces so a watched official refetch is not served from memory.

    ``piece_fresh`` treats a ``CONFIRMED`` piece as fresh whenever the value is
    present, so clearing the timestamp alone does not bypass it.
    """
    with _lock:
        _purge_lineup_summary_locked(organization_id, fixture_id)
        frame = _frames.get(_key(organization_id, fixture_id))
        if frame is None:
            return
        frame.playbyplay_df = None
        frame.evicted_pbp_id = None
        _raw_pbp_lru.pop(_key(organization_id, fixture_id), None)
        frame.team_df = None
        frame.periods_df = None
        frame.roster = None
        frame.times.clear()
        frame.pbp_failed = False
        _purge_summaries_locked(organization_id, fixture_id, drop_confirmed=True)


def piece_fresh(frame, piece, now=None):
    """True when the piece should not be downloaded again."""
    if frame is None:
        return False
    moment = wall_now() if now is None else now
    if piece == 'playbyplay_df' and frame.pbp_failed:
        fetched = frame.times.get(piece)
        return fetched is not None and elapsed_since(fetched, now=moment) < SHORT_CACHE_SECONDS
    value = getattr(frame, piece, None)
    if value is None:
        return False
    if normalize_status(frame.status) == 'CONFIRMED':
        return True
    fetched = frame.times.get(piece)
    if fetched is None:
        return False
    return elapsed_since(fetched, now=moment) < SHORT_CACHE_SECONDS


def store(organization_id, fixture_id, status=None, playbyplay_df=None, team_df=None,
          periods_df=None, roster=None, starters=None, pbp_failed=False, touch=None):
    """Merge pieces into a FixtureFrame. ``touch`` names pieces whose timestamp moves."""
    touched = set(touch or ())
    now = wall_now()
    with _lock:
        key = _key(organization_id, fixture_id)
        _released_frames.discard((str(organization_id), str(fixture_id)))
        frame = _frames.get(key)
        if frame is None:
            frame = FixtureFrame(organization_id, fixture_id)
            _frames[key] = frame
        if status:
            incoming = normalize_status(status)
            if incoming == 'CONFIRMED' or not frame.status:
                frame.status = incoming
        if playbyplay_df is not None:
            if frame.playbyplay_df is not playbyplay_df:
                _purge_summaries_locked(organization_id, fixture_id, drop_confirmed=True)
            frame.playbyplay_df = playbyplay_df
            frame.evicted_pbp_id = None
            frame.pbp_failed = False
            if 'playbyplay_df' in touched:
                frame.times['playbyplay_df'] = now
            _raw_pbp_lru[key] = True
            _raw_pbp_lru.move_to_end(key)
            _evict_raw_pbp_locked()
        if pbp_failed:
            _purge_summaries_locked(organization_id, fixture_id, drop_confirmed=True)
            frame.pbp_failed = True
            frame.playbyplay_df = None
            frame.evicted_pbp_id = None
            _raw_pbp_lru.pop(key, None)
            if 'playbyplay_df' in touched:
                frame.times['playbyplay_df'] = now
        if team_df is not None:
            frame.team_df = team_df
            if 'team_df' in touched:
                frame.times['team_df'] = now
        if periods_df is not None:
            frame.periods_df = periods_df
            if 'periods_df' in touched:
                frame.times['periods_df'] = now
        if roster is not None:
            frame.roster = roster
        if starters is not None:
            frame.starters = starters
        return frame


def _pinned_ids(organization_id):
    pinned = set()
    open_lru = _open_pins.get(organization_id)
    if isinstance(open_lru, OrderedDict):
        pinned.update(open_lru.keys())
    elif open_lru:
        pinned.add(str(open_lru))
    home_lru = _home_pins.get(organization_id)
    if isinstance(home_lru, OrderedDict):
        pinned.update(home_lru.keys())
    elif home_lru:
        pinned.update(home_lru)
    for (org, _season_id), fixture_ids in _season_pins.items():
        if org == organization_id:
            pinned.update(fixture_ids)
    return pinned


def _drop_released(organization_id, released):
    """Drop frames and rotation summaries released by a pin update."""
    pinned = _pinned_ids(organization_id)
    org_str = str(organization_id)
    for fixture_id in released:
        fid = str(fixture_id)
        if fid not in pinned:
            _frames.pop(_key(organization_id, fid), None)
            _raw_pbp_lru.pop(_key(organization_id, fid), None)
            _released_frames.add((org_str, fid))
            fkey = _fact_key(organization_id, fid)
            _starters.pop(fkey, None)
            _facts.pop(fkey, None)
            _fact_attempts.discard(fkey)
            _purge_summaries_locked(org_str, fid, drop_confirmed=False)


def pin_open(organization_id, fixture_id, max_open=OPEN_PIN_LRU_LIMIT):
    """Pin an open game in a bounded per-org LRU so concurrent users don't evict each other."""
    if not organization_id or not fixture_id:
        return
    fid = str(fixture_id)
    limit = max(1, int(max_open))
    with _lock:
        lru = _open_pins.get(organization_id)
        if not isinstance(lru, OrderedDict):
            lru = OrderedDict()
            _open_pins[organization_id] = lru
        if fid in lru:
            lru.move_to_end(fid)
            return
        lru[fid] = True
        released = set()
        while len(lru) > limit:
            oldest, _ = lru.popitem(last=False)
            released.add(str(oldest))
        if released:
            _drop_released(organization_id, released)


def pin_home(organization_id, fixture_ids, max_home=HOME_PIN_LRU_LIMIT):
    """Pin Home hotspot fixtures in a bounded per-org LRU (default 4)."""
    if not organization_id:
        return
    limit = max(1, int(max_home))
    incoming = [str(item) for item in fixture_ids or () if item]
    with _lock:
        current = _home_pins.get(organization_id)
        if not isinstance(current, OrderedDict):
            lru = OrderedDict()
            for item in current or ():
                if item:
                    lru[str(item)] = True
            _home_pins[organization_id] = lru
        else:
            lru = current
        if not incoming:
            released = set(lru.keys())
            lru.clear()
            if released:
                _drop_released(organization_id, released)
            return
        for fid in incoming:
            if fid in lru:
                lru.move_to_end(fid)
            else:
                lru[fid] = True
        released = set()
        while len(lru) > limit:
            oldest, _ = lru.popitem(last=False)
            released.add(str(oldest))
        if released:
            _drop_released(organization_id, released)


def report_pinned_ids(organization_id):
    """Fixtures protected by open-game or Home hotspot pins for this organization."""
    with _lock:
        pinned = set()
        open_lru = _open_pins.get(organization_id)
        if isinstance(open_lru, OrderedDict):
            pinned.update(open_lru.keys())
        elif open_lru:
            pinned.add(str(open_lru))
        home_lru = _home_pins.get(organization_id)
        if isinstance(home_lru, OrderedDict):
            pinned.update(home_lru.keys())
        elif home_lru:
            pinned.update(home_lru)
        return pinned


def pin_season(organization_id, season_id, fixture_ids):
    """Replace this season's pin and drop other seasons for the same organization."""
    if not organization_id or not season_id:
        return
    with _lock:
        released = set()
        for key in list(_season_pins):
            if key[0] == organization_id:
                released.update(_season_pins.pop(key) or ())
        _season_pins[(organization_id, season_id)] = {
            str(item) for item in fixture_ids or () if item
        }
        _drop_released(organization_id, released)


def singleflight(key, builder):
    return _singleflight.do(key, builder)


# --- Season Bundle State (formerly team_season._bundles) ---

def get_season_bundle(org_id, season_id):
    key = (org_id, season_id)
    with _lock:
        entry = _bundles.get(key)
        if entry is not None:
            _bundles.move_to_end(key)
        return entry


def has_season_bundle(org_id, season_id):
    with _lock:
        return (org_id, season_id) in _bundles


def store_season_bundle(org_id, season_id, entry):
    global _bundle_version_seq
    schedule = entry.get('schedule') or []
    finished_ids = [
        str(row.get('fixtureId'))
        for row in schedule
        if is_finished_status(row.get('status')) and row.get('fixtureId')
    ]
    key = (org_id, season_id)
    with _lock:
        _bundle_version_seq += 1
        entry['data_version'] = _bundle_version_seq
        _bundles[key] = entry
        _bundles.move_to_end(key)
        while len(_bundles) > SEASON_BUNDLE_LRU_LIMIT:
            _bundles.popitem(last=False)
    pin_season(org_id, season_id, finished_ids)


# --- Team Rotation Facts / Starters / Shirts / Summaries (thread-safe) ---

def get_fixture_starters(org_id, fixture_id):
    with _lock:
        found = _starters.get(_fact_key(org_id, fixture_id))
        if found is not None:
            return found
        return _latest_fixture_lookup_locked(org_id, fixture_id, 'starters')


def set_fixture_starters(org_id, fixture_id, starters):
    with _lock:
        _starters[_fact_key(org_id, fixture_id)] = starters


def get_fixture_facts(org_id, fixture_id):
    with _lock:
        found = _facts.get(_fact_key(org_id, fixture_id))
        if found:
            return list(found)
        snap_facts = _latest_fixture_lookup_locked(org_id, fixture_id, 'facts')
        return list(snap_facts or ())


def is_fact_attempted(org_id, fixture_id):
    with _lock:
        if _fact_key(org_id, fixture_id) in _fact_attempts:
            return True
        return _latest_fixture_lookup_locked(org_id, fixture_id, 'fixtures_meta') is not None


def get_team_shirts(team_id):
    tkey = str(team_id)
    with _lock:
        merged = {}
        for snap in _latest_snapshots.values():
            team_map = (getattr(snap, 'shirts', None) or {}).get(tkey)
            if team_map:
                merged.update(team_map)
        legacy = _shirts.get(tkey)
        if legacy:
            merged.update(legacy)
        return merged


def snapshot_all_shirts():
    with _lock:
        merged = {}
        for snap in _latest_snapshots.values():
            for team, people in (getattr(snap, 'shirts', None) or {}).items():
                merged.setdefault(str(team), {}).update(people or {})
        for team, people in _shirts.items():
            merged.setdefault(str(team), {}).update(people or {})
        return merged


def remember_team_shirts(team_id, roster):
    with _lock:
        for row in roster or []:
            if str(row.get('entityId')) != str(team_id) or not row.get('personId'):
                continue
            number = row.get('shirtNumber')
            if number in (None, ''):
                continue
            _shirts.setdefault(str(team_id), {})[str(row['personId'])] = number


def _store_shirt_locked(team_id, person_id, number, source):
    if number in (None, '') or not team_id or not person_id:
        return
    key = (str(team_id), str(person_id))
    if _shirt_source.get(key) == 'roster' and source != 'roster':
        return
    _shirts.setdefault(key[0], {})[key[1]] = number
    _shirt_source[key] = 'roster' if source == 'roster' else 'stats'


def absorb_fixture_facts(org_id, fixture_id, roster_rows, stats_rows, merged_rows):
    fkey = _fact_key(org_id, fixture_id)
    with _lock:
        _facts[fkey] = list(merged_rows or ())
        roster_people = set()
        for row in roster_rows or ():
            person_id = row.get('personId')
            team_id = row.get('entityId')
            number = row.get('shirtNumber')
            if number in (None, '') or not person_id or not team_id:
                continue
            roster_people.add((str(team_id), str(person_id)))
            _store_shirt_locked(team_id, person_id, number, 'roster')
        for row in merged_rows or ():
            team_id = row.get('entityId')
            person_id = row.get('personId')
            if (str(team_id), str(person_id)) in roster_people:
                continue
            _store_shirt_locked(team_id, person_id, row.get('shirtNumber'), 'stats')
        _fact_attempts.add(fkey)


def _get_summary_with_latest_locked(cache, attr_name, org_id, fixture_id, pbp_id=None, allow_confirmed=False):
    if pbp_id is not None:
        exact = _get_summary_locked(
            cache, org_id, fixture_id, pbp_id=pbp_id, allow_confirmed=False,
        )
        if exact is not None:
            return exact
    latest = _latest_fixture_lookup_locked(org_id, fixture_id, attr_name)
    if latest is not None:
        return latest
    return _get_summary_locked(
        cache, org_id, fixture_id, pbp_id=pbp_id, allow_confirmed=allow_confirmed,
    )


def get_rotation_summary(org_id, fixture_id, pbp_id=None, allow_confirmed=False):
    with _lock:
        return _get_summary_with_latest_locked(
            _summaries, 'rotation_summaries',
            org_id, fixture_id, pbp_id=pbp_id, allow_confirmed=allow_confirmed,
        )


def set_rotation_summary(org_id, fixture_id, pbp_id, summary, confirmed=False):
    with _lock:
        _set_summary_locked(
            _summaries, ROTATION_SUMMARY_LRU_LIMIT,
            org_id, fixture_id, pbp_id, summary, confirmed=confirmed,
        )


def get_lineup_summary(org_id, fixture_id, pbp_id=None, allow_confirmed=False):
    with _lock:
        return _get_summary_with_latest_locked(
            _lineup_summaries, 'lineup_summaries',
            org_id, fixture_id, pbp_id=pbp_id, allow_confirmed=allow_confirmed,
        )


def set_lineup_summary(org_id, fixture_id, pbp_id, summary, confirmed=False):
    with _lock:
        _set_summary_locked(
            _lineup_summaries, LINEUP_SUMMARY_LRU_LIMIT,
            org_id, fixture_id, pbp_id, summary, confirmed=confirmed,
        )


def get_on_off_scope(key, expected_stamp=None, expected_version=None):
    with _lock:
        entry = _on_off_scopes.get(key)
        if entry is None:
            return None
        if expected_version is not None:
            if entry.get('version') != expected_version:
                return None
        elif expected_stamp is not None and entry.get('stamp') != expected_stamp:
            return None
        _on_off_scopes.move_to_end(key)
        return entry.get('payload')


def set_on_off_scope(key, stamp, payload, version=None):
    with _lock:
        _on_off_scopes[key] = {
            'stamp': stamp,
            'version': version,
            'payload': payload,
        }
        _on_off_scopes.move_to_end(key)
        while len(_on_off_scopes) > ON_OFF_SCOPE_LRU_LIMIT:
            _on_off_scopes.popitem(last=False)


def get_pbp_summary(org_id, fixture_id, pbp_id=None, allow_confirmed=False):
    with _lock:
        return _get_summary_with_latest_locked(
            _pbp_summaries, 'pbp_summaries',
            org_id, fixture_id, pbp_id=pbp_id, allow_confirmed=allow_confirmed,
        )


def set_pbp_summary(org_id, fixture_id, pbp_id, summary, confirmed=False):
    with _lock:
        _set_summary_locked(
            _pbp_summaries, PBP_SUMMARY_LRU_LIMIT,
            org_id, fixture_id, pbp_id, summary, confirmed=confirmed,
        )


def get_shot_summary(org_id, fixture_id, pbp_id=None, allow_confirmed=False):
    with _lock:
        return _get_summary_with_latest_locked(
            _shot_summaries, 'shot_summaries',
            org_id, fixture_id, pbp_id=pbp_id, allow_confirmed=allow_confirmed,
        )


def set_shot_summary(org_id, fixture_id, pbp_id, summary, confirmed=False):
    with _lock:
        _set_summary_locked(
            _shot_summaries, SHOT_SUMMARY_LRU_LIMIT,
            org_id, fixture_id, pbp_id, summary, confirmed=confirmed,
        )


def store_shirt(team_id, person_id, number, source):
    with _lock:
        _store_shirt_locked(team_id, person_id, number, source)


def open_pinned_keys():
    with _lock:
        out = []
        for org_id, lru in _open_pins.items():
            if isinstance(lru, OrderedDict):
                for fid in lru.keys():
                    out.append((org_id, str(fid)))
            elif lru:
                out.append((org_id, str(lru)))
        return out


def put_frame(organization_id, fixture_id, frame, pin=None):
    with _lock:
        _released_frames.discard((str(organization_id), str(fixture_id)))
        _purge_summaries_locked(organization_id, fixture_id)
        _frames[_key(organization_id, fixture_id)] = frame
    if pin == 'open':
        pin_open(organization_id, fixture_id)


def get_frame(organization_id, fixture_id):
    return peek(organization_id, fixture_id)


def clear_frames():
    clear()


def put_bundle(key, value):
    with _lock:
        _bundles[key] = value
        _bundles.move_to_end(key)
        while len(_bundles) > SEASON_BUNDLE_LRU_LIMIT:
            _bundles.popitem(last=False)


def get_bundle(key):
    with _lock:
        entry = _bundles.get(key)
        if entry is not None:
            _bundles.move_to_end(key)
        return entry


def clear_bundles():
    clear_team_stats_cache()


def put_rotation_facts(key, value):
    with _lock:
        _facts[key] = value


def rotation_facts(key):
    with _lock:
        return _facts.get(key)
