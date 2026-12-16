import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

from auth.cookie import COOKIE_NAME, sign_session
from tests.e2e.auth_env import E2E_EMAIL, E2E_SESSION_SECRET

REPO = __file__.rsplit('/tests/', 1)[0]

_ICONIFY_HOSTS = frozenset({'api.iconify.design', 'api.simplesvg.com', 'api.unisvg.com'})
_EXTERNAL_HTTP_RE = re.compile(
    r'^https?://(?!127\.0\.0\.1(?::|/|$)|localhost(?::|/|$)|\[::1\](?::|/|$))',
    re.IGNORECASE,
)
_STUB_ICON_BODY = '<path fill="none" stroke="currentColor" stroke-width="2" d="M4 12h16"/>'


def _iconify_payload(parsed):
    prefix = parsed.path.rsplit('/', 1)[-1]
    if prefix.endswith('.json'):
        prefix = prefix[:-5]
    names = []
    for chunk in urllib.parse.parse_qs(parsed.query).get('icons', []):
        for item in chunk.split(','):
            name = item.strip()
            if name:
                names.append(name)
    return {
        'prefix': prefix or 'tabler',
        'icons': {
            name: {'body': _STUB_ICON_BODY, 'width': 24, 'height': 24}
            for name in names
        },
        'width': 24,
        'height': 24,
    }


def _free_port():
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _wait_http(url, timeout=40):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2)
            return
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last = exc
            time.sleep(0.25)
    raise RuntimeError(f'e2e server did not start: {last}')


@pytest.fixture(scope='session')
def e2e_server():
    port = _free_port()
    harness = os.path.join(REPO, 'tests', 'e2e', 'harness.py')
    proc = subprocess.Popen(
        [sys.executable, harness, str(port)],
        cwd=REPO,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    url = f'http://127.0.0.1:{port}'
    try:
        _wait_http(url)
        yield url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(autouse=True)
def e2e_auth_cookie(context, e2e_server):
    value = sign_session(
        {
            'email': E2E_EMAIL,
            'role': 'admin',
            'issued_at': int(time.time()),
        },
        E2E_SESSION_SECRET,
    )
    context.add_cookies([{
        'name': COOKIE_NAME,
        'value': value,
        'url': e2e_server,
        'httpOnly': True,
        'sameSite': 'Lax',
    }])


@pytest.fixture(autouse=True)
def e2e_offline_routes(context, e2e_server):
    def _handle_external(route):
        url = route.request.url
        if url.startswith(e2e_server):
            route.continue_()
            return
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or '').lower()
        if host in _ICONIFY_HOSTS:
            route.fulfill(
                status=200,
                content_type='application/json; charset=utf-8',
                headers={'access-control-allow-origin': '*'},
                body=json.dumps(_iconify_payload(parsed)),
            )
            return
        route.abort('blockedbyclient')

    context.route(_EXTERNAL_HTTP_RE, _handle_external)
