# -*- coding: utf-8 -*-
"""Pure-ASGI polling observability middleware and response metadata context.

Keeps zero imports from ``auth``, ``domain``, ``ui``, or ``pages``.
"""
import asyncio
import contextvars
import logging
import re
import secrets
import sys
import time

from starlette.datastructures import MutableHeaders

from inbound.cache.wall_clock import wall_now

BOOT_ID = secrets.token_hex(4)
MAX_REQ_HEADER_BYTES = 64
SLOW_GAME_MS = 3000
SLOW_HOME_MS = 8000
VALID_ROUTES = frozenset({'home', 'game'})
VALID_REASONS = frozenset({
    'normal',
    'mount',
    'timeout',
    'error',
    'wake_visible',
    'wake_pageshow',
    'wake_focus',
    'wake_online',
    'watchdog',
})
_TAB_RE = re.compile(r'[a-f0-9]{8}')
_DIGITS_RE = re.compile(r'[0-9]+')
_RESPONSE_HEADERS = (
    ('has_live', 'X-Poll-Has-Live'),
    ('snap_age_s', 'X-Poll-Snap-Age-S'),
    ('cadence_s', 'X-Poll-Cadence-S'),
    ('cooldown_s', 'X-Poll-Cooldown-S'),
    ('delayed', 'X-Poll-Delayed'),
)
_SILENT_UNAUTH_STATUSES = frozenset({401, 403, 503})

poll_meta_var = contextvars.ContextVar('splashboard_poll_meta', default=None)
_boot_logged = False


def _configure_logger():
    log = logging.getLogger('splashboard.poll')
    log.setLevel(logging.INFO)
    log.propagate = False
    if not log.handlers:
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter('%(levelname)s %(asctime)s %(message)s')
        formatter.converter = time.gmtime
        handler.setFormatter(formatter)
        log.addHandler(handler)
    return log


logger = _configure_logger()


def _valid_int(value, minimum):
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def set_poll_response_meta(**fields):
    """Mutate the per-request metadata dict in place (no-op outside middleware)."""
    meta = poll_meta_var.get()
    if meta is None:
        return
    for key, value in fields.items():
        if key == 'route':
            if value is None:
                meta.pop(key, None)
            elif value in VALID_ROUTES:
                meta[key] = value
        elif key in ('has_live', 'delayed'):
            if value is None:
                meta.pop(key, None)
            elif isinstance(value, int) and not isinstance(value, bool) and value in (0, 1):
                meta[key] = value
        elif key in ('snap_age_s', 'cooldown_s'):
            if value is None:
                meta.pop(key, None)
            elif _valid_int(value, 0):
                meta[key] = value
        elif key == 'cadence_s':
            if value is None:
                meta.pop(key, None)
            elif _valid_int(value, 1):
                meta[key] = value


def _first_header_bytes(scope, target_lower):
    for key, value in scope.get('headers') or ():
        if key.lower() == target_lower:
            return value
    return None


def _decode_bounded(raw):
    if raw is None or len(raw) > MAX_REQ_HEADER_BYTES:
        return None
    try:
        return raw.decode('latin-1')
    except Exception:
        return None


def _parse_int_header(raw, low, high):
    text = _decode_bounded(raw)
    if text is None or not _DIGITS_RE.fullmatch(text):
        return None
    value = int(text)
    if low <= value <= high:
        return value
    return None


def _parse_request_headers(scope):
    raw_tab = _decode_bounded(_first_header_bytes(scope, b'x-poll-tab'))
    tab = raw_tab if (raw_tab is not None and _TAB_RE.fullmatch(raw_tab)) else '-'

    seq_num = _parse_int_header(_first_header_bytes(scope, b'x-poll-seq'), 1, 9999999)
    seq_text = str(seq_num) if seq_num is not None else '-'

    raw_reason = _decode_bounded(_first_header_bytes(scope, b'x-poll-reason'))
    reason = raw_reason if raw_reason in VALID_REASONS else '-'

    fails_num = _parse_int_header(_first_header_bytes(scope, b'x-poll-fails'), 0, 9999)
    fails_text = str(fails_num) if fails_num is not None else '-'

    return tab, seq_num, seq_text, reason, fails_num, fails_text


class PollObservabilityMiddleware:
    """Attach optional ``X-Poll-*`` response headers and emit anomaly-only logs."""

    def __init__(self, asgi_app):
        global _boot_logged
        self.app = asgi_app
        if not _boot_logged:
            _boot_logged = True
            logger.info('poll_boot boot=%s', BOOT_ID)

    async def __call__(self, scope, receive, send):
        if (
            scope.get('type') != 'http'
            or str(scope.get('method') or '').upper() != 'POST'
            or scope.get('path') != '/_dash-update-component'
        ):
            await self.app(scope, receive, send)
            return

        tab, seq_num, seq_text, reason, fails_num, fails_text = _parse_request_headers(scope)
        meta = {}
        token = poll_meta_var.set(meta)
        t0 = wall_now()
        status = 0
        disconnected = 0

        async def _receive():
            nonlocal disconnected
            message = await receive()
            if message.get('type') == 'http.disconnect':
                disconnected = 1
            return message

        async def _send(message):
            nonlocal status
            if message.get('type') == 'http.response.start':
                status = int(message.get('status') or 0)
                snap = dict(meta)
                headers = MutableHeaders(scope=message)
                for field, header_name in _RESPONSE_HEADERS:
                    val = snap.get(field)
                    if val is not None:
                        headers[header_name] = str(val)
            await send(message)

        try:
            await self.app(scope, _receive, _send)
        except asyncio.CancelledError:
            disconnected = 1
            raise
        finally:
            poll_meta_var.reset(token)
            snap = dict(meta)
            ms = int(round(max(0.0, wall_now() - t0) * 1000.0))
            route = snap.get('route') if snap.get('route') in VALID_ROUTES else '-'
            if scope.get('splashboard_authed') is not True:
                if status not in _SILENT_UNAUTH_STATUSES:
                    logger.info(
                        'poll boot=%s status=%d ms=%d disc=%d unauthed=1',
                        BOOT_ID,
                        status,
                        ms,
                        disconnected,
                    )
            else:
                slow_limit = (
                    SLOW_GAME_MS if route == 'game'
                    else (SLOW_HOME_MS if route == 'home' else None)
                )
                should_log = (
                    seq_num == 1
                    or (fails_num is not None and fails_num > 0)
                    or reason not in ('normal', '-')
                    or status != 200
                    or disconnected == 1
                    or (slow_limit is not None and ms >= slow_limit)
                )
                if should_log:
                    logger.info(
                        'poll boot=%s route=%s tab=%s seq=%s r=%s f=%s status=%d ms=%d disc=%d',
                        BOOT_ID,
                        route,
                        tab,
                        seq_text,
                        reason,
                        fails_text,
                        status,
                        ms,
                        disconnected,
                    )
