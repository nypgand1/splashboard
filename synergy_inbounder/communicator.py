# -*- coding: utf-8 -*-
import contextvars
import re
import threading
import time
import urllib.parse

import requests
import requests_cache

from inbound.cache.wall_clock import wall_now
from synergy_inbounder.game_status import normalize_status
from synergy_inbounder.settings import LOGGER
from synergy_inbounder.live_budget import (
    BUDGET, SHORT_CACHE_SECONDS, LONG_CACHE_SECONDS, LIVE_ROUTE_LIMIT, live_route,
)
from synergy_inbounder.logs import budget as budget_log
from synergy_inbounder.runtime_cache import LIVE_PBP_HTTP_TTL_SECONDS
from synergy_inbounder.settings import SYNERGY_TOKEN_URL, \
        SYNERGY_SEASON_GAME_LIST_URL, \
        SYNERGY_SEASON_TEAM_TOTALS_URL, SYNERGY_SEASON_TEAM_PERIODS_URL, \
        SYNERGY_PLAY_BY_PLAY_URL, SYNERGY_PLAY_BY_PLAY_LIVE_URL, \
        SYNERGY_PLAYER_STATS_URL, SYNERGY_PLAYER_STATS_LIVE_URL, \
        SYNERGY_PLAYER_STATS_PERIODS_URL, SYNERGY_PLAYER_STATS_PERIODS_LIVE_URL, \
        SYNERGY_TEAM_STATS_URL, SYNERGY_TEAM_STATS_LIVE_URL, \
        SYNERGY_TEAM_STATS_PERIODS_URL, SYNERGY_TEAM_STATS_PERIODS_LIVE_URL, \
        SYNERGY_FIXTURE_ROSTER_URL, SYNERGY_FIXTURE_LIVE_SUMMARY_URL, \
        SYNERGY_ORG_PERSONS_URL, SYNERGY_ORG_ENTITIES_URL, \
        SYNERGY_ORG_VENUES_URL, \
        SYNERGY_ORGANIZATION_ID, SYNERGY_EASL_ORGANIZATION_ID, \
        get_synergy_credentials

TOKEN_EXPIRY_SKEW_SECONDS = 60
TOKEN_HTTP_TIMEOUT = (5, 15)
LIVE_HTTP_TIMEOUT = (5, 15)
OFFICIAL_HTTP_TIMEOUT = (5, 30)
MAX_DATACORE_LIMIT = 1000
MAX_PBP_DATACORE_LIMIT = 2000
MAX_DATACORE_PAGES = 25
_SAFE_FIXTURE_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')


def is_valid_fixture_id(game_id):
    raw = str(game_id or '').strip()
    return bool(_SAFE_FIXTURE_ID_RE.match(raw))


def validate_fixture_id(game_id):
    raw = str(game_id or '').strip()
    if not _SAFE_FIXTURE_ID_RE.match(raw):
        raise SynergyApiError('Invalid fixture id')
    return urllib.parse.quote(raw, safe='')


def validate_season_id(season_id):
    raw = str(season_id or '').strip()
    if not _SAFE_FIXTURE_ID_RE.match(raw):
        raise SynergyApiError('Invalid season id')
    return urllib.parse.quote(raw, safe='')

def _catalog_ttl(org_id):
    return {
        SYNERGY_ORG_PERSONS_URL.format(organizationId=org_id): LONG_CACHE_SECONDS,
        SYNERGY_ORG_ENTITIES_URL.format(organizationId=org_id): LONG_CACHE_SECONDS,
        SYNERGY_ORG_VENUES_URL.format(organizationId=org_id): LONG_CACHE_SECONDS,
    }


urls_expire_after = {'*/playbyplay/live': LIVE_PBP_HTTP_TTL_SECONDS}
for _org_id in (SYNERGY_ORGANIZATION_ID, SYNERGY_EASL_ORGANIZATION_ID):
    urls_expire_after.update(_catalog_ttl(_org_id))

requests_cache.install_cache(
        'synergy_communicator_cache',
        expire_after=SHORT_CACHE_SECONDS,
        urls_expire_after=urls_expire_after,
        allowable_codes=(200,),
        check_same_thread=False,
        timeout=30.0,
        wal=True,
        busy_timeout=5000,
)

_token_locks_guard = threading.Lock()
_org_token_locks = {}
_token_slots = {}
_active_org = None
_token_local = threading.local()
_wave_local = threading.local()
_cache_hits = contextvars.ContextVar('synergy_cache_hits', default=None)
_force_expire = contextvars.ContextVar('synergy_force_expire', default=None)
_force_refresh = contextvars.ContextVar('synergy_force_refresh', default=False)


class force_body_refresh(object):
    """Force the next official reads to hit Synergy and cache them briefly.

    ``expire_after`` alone does not bypass a ``CONFIRMED`` body that was stored
    with the two-hour lifetime. ``force_refresh`` rewrites that entry. The
    follow-up parse then reads the short-lived copy and does not fetch again.
    """

    def __init__(self, seconds):
        self.seconds = seconds
        self._expire = None
        self._refresh = None

    def __enter__(self):
        self._expire = _force_expire.set(self.seconds)
        self._refresh = _force_refresh.set(True)
        return self

    def __exit__(self, exc_type, exc, tb):
        _force_expire.reset(self._expire)
        _force_refresh.reset(self._refresh)
        return False


def fixture_body_expire(status, live=False):
    """CONFIRMED official bodies stay cached for two hours. Everything else stays short."""
    if live:
        return None
    if normalize_status(status) == 'CONFIRMED':
        return LONG_CACHE_SECONDS
    return None


def _note_cache_hit(response):
    box = getattr(_wave_local, 'cache_hits', None)
    if box is None:
        box = _cache_hits.get()
    if box is not None:
        box.append(bool(getattr(response, 'from_cache', False)))


def _empty_slot():
    return {'bearer': None, 'generation': 0, 'expires_at': 0.0}


def _token_lock_for(org_id):
    with _token_locks_guard:
        lock = _org_token_locks.get(org_id)
        if lock is None:
            lock = threading.Lock()
            _org_token_locks[org_id] = lock
        return lock


def _token_slot(org_id):
    slot = _token_slots.get(org_id)
    if slot is None:
        slot = _empty_slot()
        _token_slots[org_id] = slot
    return slot

class BearerAuth(requests.auth.AuthBase):
    def __init__(self, token):
        self.token = token
    def __call__(self, r):
        r.headers['authorization'] = 'Bearer ' + self.token
        return r

class SynergyApiError(RuntimeError):
    pass


class SynergyAuthError(SynergyApiError):
    pass


class LiveBudgetWait(Exception):
    """This game has no snapshot because the shared live slot is not open."""


class LiveBudgetExhaustedError(SynergyApiError):
    pass


def drop_cached_live_urls(game_id):
    """Drop partial /live HTTP hits for one fixture so the next bundle is one generation."""
    if not game_id:
        return
    try:
        cache = requests_cache.get_cache()
        if cache is None:
            return
        marker = '/{game_id}'.format(game_id=game_id)
        urls = []
        for url in cache.urls():
            path = (url or '').split('?', 1)[0]
            if not path.endswith('/live') or path.endswith('/summary/live'):
                continue
            start = path.find(marker)
            if start < 0:
                continue
            end = start + len(marker)
            if end == len(path) or path[end] == '/':
                urls.append(url)
        if urls:
            cache.delete(urls=urls)
    except Exception as exc:
        from synergy_inbounder.logs import unexpected
        unexpected.exception('drop live http cache failed: %s', exc)
        return


def payload_from_response(response, url=''):
    status = getattr(response, 'status_code', None)
    if status in (requests.codes.unauthorized, requests.codes.forbidden):
        raise SynergyAuthError('Synergy {status} for {url}'.format(status=status, url=url or getattr(response, 'url', '')))
    if status != requests.codes.ok:
        raise SynergyApiError('Synergy {status} for {url}'.format(status=status, url=url or getattr(response, 'url', '')))
    try:
        payload = response.json()
    except ValueError as exc:
        raise SynergyApiError('Synergy returned non-JSON for {url}'.format(url=url)) from exc
    if not isinstance(payload, dict) or 'data' not in payload:
        raise SynergyApiError('Synergy payload missing data for {url}'.format(url=url))
    return payload


class Communicator:
    @staticmethod
    def get(url, params=None, headers=None, cached=True, expire_after=None, force_refresh=False, **kwargs):
        session = getattr(_wave_local, 'session', None)
        getter = session.get if session is not None else requests.get
        request_kwargs = dict(kwargs)
        if headers:
            request_kwargs['headers'] = headers
        if 'timeout' not in request_kwargs:
            request_kwargs['timeout'] = LIVE_HTTP_TIMEOUT if live_route(url) else OFFICIAL_HTTP_TIMEOUT
        if cached and expire_after is not None:
            request_kwargs['expire_after'] = expire_after
        if cached and force_refresh:
            request_kwargs['force_refresh'] = True
        t0 = time.monotonic()
        r = None
        err_name = None
        try:
            if cached:
                r = getter(url, params, **request_kwargs)
            else:
                uncached_kwargs = dict(kwargs)
                if headers:
                    uncached_kwargs['headers'] = headers
                if 'timeout' not in uncached_kwargs:
                    uncached_kwargs['timeout'] = LIVE_HTTP_TIMEOUT if live_route(url) else OFFICIAL_HTTP_TIMEOUT
                with requests_cache.disabled():
                    r = getter(url, params, **uncached_kwargs)
            _note_cache_hit(r)
            return r
        except Exception as exc:
            err_name = type(exc).__name__
            raise
        finally:
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            status_or_err = r if r is not None else (err_name or 'ERR')
            from_cache = bool(getattr(r, 'from_cache', False)) if r is not None else False
            LOGGER.info(
                '{status} GET {url} cached={cached} ms={ms:.0f}'.format(
                    status=status_or_err,
                    url=url,
                    cached=from_cache,
                    ms=elapsed_ms,
                )
            )

    @staticmethod
    def post_synergy_for_token(org_id=None):
        url = SYNERGY_TOKEN_URL
        org_id = org_id or getattr(_token_local, 'org_id', None) or _active_org or SYNERGY_ORGANIZATION_ID
        credential_id, credential_secret = get_synergy_credentials(org_id)
        r = requests.post(url, json={
                'credentialId': credential_id,
                'credentialSecret': credential_secret,
                'sport': 'basketball',
                'organization': {'id': [org_id]},
                'scopes': ['read:organization', 'read:organization_live']
            },
            timeout=TOKEN_HTTP_TIMEOUT,
        )
        LOGGER.info('{r} POST {url}'.format(r=r, url=url))
        return r

    @staticmethod
    def _token_is_fresh(slot):
        return bool(slot['bearer']) and wall_now() < slot['expires_at']

    @staticmethod
    def _current_token(org_id):
        with _token_lock_for(org_id):
            slot = _token_slot(org_id)
            if Communicator._token_is_fresh(slot):
                return slot['bearer'], slot['generation']
            return None, slot['generation']

    @staticmethod
    def _set_token(org_id, token, expires_in):
        slot = _token_slot(org_id)
        slot['bearer'] = token
        slot['generation'] += 1
        try:
            lifetime = float(expires_in)
        except (TypeError, ValueError):
            lifetime = 0.0
        if lifetime > 0:
            slot['expires_at'] = wall_now() + max(1.0, lifetime - TOKEN_EXPIRY_SKEW_SECONDS)
        else:
            slot['expires_at'] = wall_now() + 3600.0
        LOGGER.info('Refreshed Synergy bearer token (generation {g})'.format(g=slot['generation']))

    @staticmethod
    def _refresh_token(org_id, seen_generation=None):
        global _active_org
        with _token_lock_for(org_id):
            slot = _token_slot(org_id)
            if seen_generation is None and Communicator._token_is_fresh(slot):
                return slot['bearer'], slot['generation']
            if seen_generation is not None and slot['generation'] != seen_generation:
                return slot['bearer'], slot['generation']
            _token_local.org_id = org_id
            _active_org = org_id
            try:
                r = Communicator.post_synergy_for_token()
            finally:
                _token_local.org_id = None
            status = getattr(r, 'status_code', requests.codes.ok)
            if status in (requests.codes.unauthorized, requests.codes.forbidden):
                raise SynergyAuthError('Synergy token {status}'.format(status=status))
            if status != requests.codes.ok:
                raise SynergyApiError('Synergy token {status}'.format(status=status))
            try:
                payload = r.json() or {}
            except ValueError as exc:
                raise SynergyApiError('Synergy token returned non-JSON') from exc
            data = payload.get('data') if isinstance(payload, dict) else None
            token = data.get('token') if isinstance(data, dict) else None
            if not token:
                raise SynergyApiError('Synergy token refresh returned no token')
            Communicator._set_token(org_id, token, data.get('expiresIn'))
            slot = _token_slot(org_id)
            return slot['bearer'], slot['generation']

    @staticmethod
    def reset_token_state():
        global _active_org
        with _token_locks_guard:
            _token_slots.clear()
            _org_token_locks.clear()
            _active_org = None

    @staticmethod
    def _note_live_response(org_id, url, response):
        route = live_route(url)
        if not route or getattr(response, 'from_cache', False):
            if route and getattr(response, 'from_cache', False):
                BUDGET.refund(org_id, route)
            return response
        if response.status_code == 429:
            headers = getattr(response, 'headers', None) or {}
            retry_after = None
            ratelimit = {}
            for key, value in headers.items():
                lower = str(key).lower()
                if lower == 'retry-after':
                    retry_after = value
                elif lower.startswith('x-ratelimit') or lower.startswith('ratelimit'):
                    ratelimit[lower] = value
            pause = BUDGET.note_429(org_id, retry_after, route=route)
            budget_log.warning(
                'live 429 org=%s route=%s url=%s retry_after=%s cooldown_s=%.1f local_count=%d ratelimit=%s',
                org_id, route, url, retry_after, pause, BUDGET.route_count(org_id, route), ratelimit,
            )
        return response

    @staticmethod
    def get_synergy(url, params=None, headers=None, organization_id=None, cached=True, expire_after=None, prepaid=True, **kwargs):
        params = {} if params is None else params
        headers = {} if headers is None else headers
        org_id = organization_id or SYNERGY_ORGANIZATION_ID
        token, generation = Communicator._current_token(org_id)
        if not token:
            token, generation = Communicator._refresh_token(org_id)
        forced_expire = _force_expire.get()
        if forced_expire is not None:
            expire_after = forced_expire
        force_refresh = bool(_force_refresh.get())
        route = live_route(url)
        if route and not (prepaid and BUDGET.in_hold(org_id, route)):
            if not BUDGET.try_spend(org_id, route):
                if BUDGET.is_cooling(org_id, route):
                    raise SynergyApiError('Live budget paused by 429 cooldown for {url}'.format(url=url))
                raise LiveBudgetExhaustedError('Live budget exhausted for {url}'.format(url=url))
        r = Communicator.get(
            url, params=params, headers=headers, auth=BearerAuth(token), cached=cached,
            expire_after=expire_after, force_refresh=force_refresh, **kwargs,
        )
        r = Communicator._note_live_response(org_id, url, r)

        if r.status_code in (requests.codes.unauthorized, requests.codes.forbidden):
            token, generation = Communicator._refresh_token(org_id, seen_generation=generation)
            if route is None or BUDGET.allow_retry(org_id, route):
                r = Communicator.get(
                    url, params=params, headers=headers, auth=BearerAuth(token), cached=cached,
                    expire_after=expire_after, force_refresh=force_refresh, **kwargs,
                )
                r = Communicator._note_live_response(org_id, url, r)
        if r.status_code >= 500 and route is None:
            r = Communicator.get(
                url, params=params, headers=headers, auth=BearerAuth(token), cached=cached,
                expire_after=expire_after, force_refresh=force_refresh, **kwargs,
            )
            r = Communicator._note_live_response(org_id, url, r)
        return r

    @staticmethod
    def _stats_url(official_url, live_url, live):
        return live_url if live else official_url

    @staticmethod
    def _paged_payload_with_pages(
            org_id, url, params=None, limit=MAX_DATACORE_LIMIT, expire_after=None,
            max_pages=MAX_DATACORE_PAGES, max_limit=MAX_DATACORE_LIMIT):
        page_limit = min(max(1, int(limit)), max_limit)
        base_params = dict(params or {})
        next_url = url
        next_params = dict(base_params, limit=page_limit)
        first_payload = None
        rows = []
        offset = 0
        pages = 0
        has_more = False
        while pages < max_pages:
            pages += 1
            call = {
                'params': next_params,
                'organization_id': org_id,
                'expire_after': expire_after,
            }
            if pages >= 2:
                call['prepaid'] = False
            try:
                r = Communicator.get_synergy(next_url, **call)
            except LiveBudgetExhaustedError as exc:
                exc.page = pages
                raise
            payload = payload_from_response(r, url=next_url)
            if first_payload is None:
                first_payload = payload
            data = payload.get('data')
            if not isinstance(data, list):
                return payload, pages, False
            rows.extend(data)
            links = payload.get('links') if isinstance(payload.get('links'), dict) else {}
            next_link = links.get('next')
            if isinstance(next_link, str) and next_link.strip():
                if not data:
                    break
                if pages >= max_pages:
                    has_more = True
                    break
                next_url = urllib.parse.urljoin(next_url, next_link.strip())
                next_params = None
                continue
            meta = payload.get('meta') if isinstance(payload.get('meta'), dict) else {}
            try:
                count = int(meta.get('count'))
            except (TypeError, ValueError):
                count = None
            try:
                server_limit = int(meta.get('limit'))
            except (TypeError, ValueError):
                server_limit = page_limit
            if server_limit <= 0:
                server_limit = page_limit
            effective = min(page_limit, server_limit)
            offset += len(data)
            if not data or len(data) < effective:
                break
            if count is not None and offset >= count:
                break
            if offset > 20000:
                break
            if pages >= max_pages:
                has_more = True
                break
            next_url = url
            next_params = dict(base_params, limit=page_limit, offset=offset)
        if first_payload is None:
            return {'data': []}, 0, False
        if pages == 1:
            return first_payload, 1, False
        out = dict(first_payload)
        out['data'] = rows
        return out, pages, has_more

    @staticmethod
    def _paged_payload(
            org_id, url, params=None, limit=MAX_DATACORE_LIMIT, expire_after=None,
            max_pages=MAX_DATACORE_PAGES, max_limit=MAX_DATACORE_LIMIT):
        return Communicator._paged_payload_with_pages(
            org_id, url, params=params, limit=limit, expire_after=expire_after,
            max_pages=max_pages, max_limit=max_limit,
        )[0]

    @staticmethod
    def get_season_game_list(org_id, season_id):
        safe_season = validate_season_id(season_id)
        url = SYNERGY_SEASON_GAME_LIST_URL.format(organizationId=org_id, seasonId=safe_season)
        return Communicator._paged_payload(
            org_id, url, params={'sortBy': 'startTimeUTC'}, limit=MAX_DATACORE_LIMIT,
        )

    @staticmethod
    def _paged_rows(org_id, url):
        rows = []
        offset = 0
        limit = 300
        next_url = url
        next_params = {'limit': limit, 'offset': offset}
        pages = 0
        while pages < MAX_DATACORE_PAGES:
            pages += 1
            r = Communicator.get_synergy(next_url, params=next_params, organization_id=org_id)
            payload = payload_from_response(r, url=next_url)
            data = payload.get('data') or []
            if not isinstance(data, list):
                break
            rows.extend(data)
            links = payload.get('links') if isinstance(payload.get('links'), dict) else {}
            next_link = links.get('next')
            if isinstance(next_link, str) and next_link.strip():
                if not data or pages >= MAX_DATACORE_PAGES:
                    break
                next_url = urllib.parse.urljoin(next_url, next_link.strip())
                next_params = None
                continue
            meta = payload.get('meta') if isinstance(payload.get('meta'), dict) else {}
            try:
                count = int(meta.get('count'))
            except (TypeError, ValueError):
                count = None
            offset += len(data)
            if not data or len(data) < limit:
                break
            if count is not None and offset >= count:
                break
            if offset > 20000:
                break
            next_url = url
            next_params = {'limit': limit, 'offset': offset}
        return rows

    @staticmethod
    def get_season_team_totals(org_id, season_id):
        safe_season = validate_season_id(season_id)
        url = SYNERGY_SEASON_TEAM_TOTALS_URL.format(organizationId=org_id, seasonId=safe_season)
        return Communicator._paged_rows(org_id, url)

    @staticmethod
    def get_season_team_periods(org_id, season_id):
        safe_season = validate_season_id(season_id)
        url = SYNERGY_SEASON_TEAM_PERIODS_URL.format(organizationId=org_id, seasonId=safe_season)
        return Communicator._paged_rows(org_id, url)

    @staticmethod
    def get_game_team_stats_synergy(org_id, game_id, live=True, fixture_status=None):
        safe_id = validate_fixture_id(game_id)
        url = Communicator._stats_url(SYNERGY_TEAM_STATS_URL, SYNERGY_TEAM_STATS_LIVE_URL, live)
        url = url.format(organizationId=org_id, fixtureId=safe_id)
        r = Communicator.get_synergy(
            url, organization_id=org_id,
            expire_after=fixture_body_expire(fixture_status, live),
        )
        return payload_from_response(r, url=url)

    @staticmethod
    def get_game_team_stats_periods_synergy(org_id, game_id, live=True, fixture_status=None):
        safe_id = validate_fixture_id(game_id)
        url = Communicator._stats_url(SYNERGY_TEAM_STATS_PERIODS_URL, SYNERGY_TEAM_STATS_PERIODS_LIVE_URL, live)
        url = url.format(organizationId=org_id, fixtureId=safe_id)
        r = Communicator.get_synergy(
            url, organization_id=org_id,
            expire_after=fixture_body_expire(fixture_status, live),
        )
        return payload_from_response(r, url=url)

    @staticmethod
    def get_game_player_stats_synergy(org_id, game_id, live=True, fixture_status=None):
        safe_id = validate_fixture_id(game_id)
        url = Communicator._stats_url(SYNERGY_PLAYER_STATS_URL, SYNERGY_PLAYER_STATS_LIVE_URL, live)
        url = url.format(organizationId=org_id, fixtureId=safe_id)
        return Communicator._paged_payload(
            org_id, url, params={'isPlayer': 'true'}, limit=MAX_DATACORE_LIMIT,
            expire_after=fixture_body_expire(fixture_status, live),
        )

    @staticmethod
    def get_game_player_stats_periods_synergy(org_id, game_id, live=True, fixture_status=None):
        safe_id = validate_fixture_id(game_id)
        url = Communicator._stats_url(
            SYNERGY_PLAYER_STATS_PERIODS_URL,
            SYNERGY_PLAYER_STATS_PERIODS_LIVE_URL,
            live,
        )
        url = url.format(organizationId=org_id, fixtureId=safe_id)
        return Communicator._paged_payload(
            org_id, url, limit=MAX_DATACORE_LIMIT,
            expire_after=fixture_body_expire(fixture_status, live),
        )

    @staticmethod
    def get_game_play_by_play_synergy(org_id, game_id, period_id=None, live=True, fixture_status=None):
        safe_id = validate_fixture_id(game_id)
        url = Communicator._stats_url(SYNERGY_PLAY_BY_PLAY_URL, SYNERGY_PLAY_BY_PLAY_LIVE_URL, live)
        url = url.format(organizationId=org_id, fixtureId=safe_id)
        params = {'periodId': period_id} if period_id else {}
        max_pages = LIVE_ROUTE_LIMIT if live else MAX_DATACORE_PAGES
        try:
            payload, pages, has_more = Communicator._paged_payload_with_pages(
                org_id, url, params=params, limit=MAX_PBP_DATACORE_LIMIT,
                max_limit=MAX_PBP_DATACORE_LIMIT,
                expire_after=fixture_body_expire(fixture_status, live), max_pages=max_pages,
            )
        except LiveBudgetExhaustedError as exc:
            if live and getattr(exc, 'page', 1) >= 2:
                BUDGET.note_pbp_pages(org_id, str(game_id), 2)
            raise
        if live:
            if has_more:
                BUDGET.note_pbp_pages(org_id, str(game_id), 2)
                raise SynergyApiError('Live play-by-play needs more than {n} pages for {game}'.format(
                    n=LIVE_ROUTE_LIMIT, game=game_id))
            BUDGET.note_pbp_pages(org_id, str(game_id), pages)
        return payload

    @staticmethod
    def get_fixture_live_summary(org_id, game_id):
        safe_id = validate_fixture_id(game_id)
        url = SYNERGY_FIXTURE_LIVE_SUMMARY_URL.format(
            organizationId=org_id, fixtureId=safe_id,
        )
        r = Communicator.get_synergy(url, organization_id=org_id)
        return payload_from_response(r, url=url)

    @staticmethod
    def get_fixture_roster_synergy(org_id, game_id, fixture_status=None):
        safe_id = validate_fixture_id(game_id)
        url = SYNERGY_FIXTURE_ROSTER_URL.format(organizationId=org_id, fixtureId=safe_id)
        return Communicator._paged_payload(
            org_id, url, limit=MAX_DATACORE_LIMIT,
            expire_after=fixture_body_expire(fixture_status, live=False),
        )

    @staticmethod
    def get_org_persons_synergy(org_id):
        url = SYNERGY_ORG_PERSONS_URL.format(organizationId=org_id)
        return Communicator._paged_payload(org_id, url, limit=MAX_DATACORE_LIMIT)

    @staticmethod
    def get_org_entities_synergy(org_id):
        url = SYNERGY_ORG_ENTITIES_URL.format(organizationId=org_id)
        return Communicator._paged_payload(org_id, url, limit=MAX_DATACORE_LIMIT)

    @staticmethod
    def get_org_venues_synergy(org_id):
        url = SYNERGY_ORG_VENUES_URL.format(organizationId=org_id)
        return Communicator._paged_payload(org_id, url, limit=MAX_DATACORE_LIMIT)
