import json
import re
import time

from tests.e2e.fixtures import (
    FINISHED_2_ID,
    FINISHED_ID,
    LIVE_ID,
    PENDING_ID,
)


DASH_UPDATE_RE = re.compile(r'/_dash-update-component(\?|$)')


def _wait(page, selector, timeout=20000):
    page.wait_for_selector(selector, timeout=timeout)


def _pause_now(page):
    now_ms = page.evaluate('() => Date.now()')
    # Playwright Python clock.pause_at() takes epoch seconds; add 500ms cushion so
    # real-time elapsed between evaluate() and pause_at() never triggers "past" error.
    page.clock.pause_at((now_ms + 500) / 1000.0)
    return now_ms + 500


def _step(page, ms, chunk=1000):
    remaining = int(ms)
    while remaining > 0:
        slice_ms = min(remaining, chunk)
        page.clock.run_for(slice_ms)
        remaining -= slice_ms


def _payload(request):
    try:
        data = request.post_data_json
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _is_poll_tick(payload, interval_id):
    changed = payload.get('changedPropIds') or []
    return changed == [f'{interval_id}.n_intervals']


def _is_home_mount(payload):
    changed = payload.get('changedPropIds') or []
    inputs = payload.get('inputs') or []
    n_val = next(
        (item.get('value') for item in inputs if item.get('id') == 'home-interval' and item.get('property') == 'n_intervals'),
        None,
    )
    return (len(changed) == 0 and n_val == 0) or ('home-scope-store.data' in changed)


def _is_game_mount(payload):
    output = str(payload.get('output') or '')
    if 'interval-component.interval' not in output:
        return False
    changed = payload.get('changedPropIds') or []
    inputs = payload.get('inputs') or []
    n_val = next(
        (item.get('value') for item in inputs if item.get('id') == 'interval-component' and item.get('property') == 'n_intervals'),
        None,
    )
    return (
        (len(changed) == 0 and n_val == 0)
        or ('game_id.children' in changed)
        or ('game_league.children' in changed)
    )


def _mock_json_response(route, payload, headers=None, status=200):
    hdrs = {'content-type': 'application/json'}
    if headers:
        hdrs.update(headers)
    route.fulfill(status=status, headers=hdrs, body=json.dumps(payload))


def _cleanup_routes(page, held_routes=()):
    for route in held_routes:
        try:
            route.abort('aborted')
        except Exception:
            pass
    page.unroute_all(behavior='ignoreErrors')


def _set_hidden(page, hidden):
    page.evaluate(
        """(isHidden) => {
            Object.defineProperty(document, 'hidden', {
                configurable: true,
                get: () => isHidden,
            });
            document.dispatchEvent(new Event('visibilitychange'));
        }""",
        bool(hidden),
    )


def _set_online(page, online, fire_event=True):
    page.evaluate(
        """([isOnline, fire]) => {
            Object.defineProperty(navigator, 'onLine', {
                configurable: true,
                get: () => isOnline,
            });
            if (fire) {
                window.dispatchEvent(new Event(isOnline ? 'online' : 'offline'));
            }
        }""",
        [bool(online), bool(fire_event)],
    )


def _open_desktop_report(page, e2e_server, game_id=FINISHED_ID):
    page.set_viewport_size({'width': 1400, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{game_id}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    page.locator('#pane-bs table').first.wait_for(state='attached', timeout=20000)
    page.locator('#report-tab').wait_for(state='visible', timeout=20000)
    for _ in range(8):
        page.evaluate(
            "() => window.dash_clientside && window.dash_clientside.set_props && window.dash_clientside.set_props('tabs', {value: 'tab-report'})"
        )
        try:
            page.locator('#report-tab').click(force=True, timeout=1500)
        except Exception:
            pass
        if page.locator('#wrap-report').is_visible() and page.locator('#report-workspace').count():
            break
        time.sleep(0.3)
    page.locator('#report-papers [data-text-block]').first.wait_for(state='attached', timeout=20000)


def test_poll_guard_defaults_ring_buffer_and_distinct_tab_id(context, page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    _wait(page, '#home-game-list a')

    defaults = page.evaluate('() => window.dash_clientside.poll_guard.getDefaults()')
    assert defaults['GAME_TIMEOUT_MS'] == 15000
    assert defaults['GAME_COLD_TIMEOUT_MS'] == 30000
    assert defaults['HOME_TIMEOUT_MS'] == 45000
    assert defaults['WATCHDOG_FLOOR_MS'] == 75000
    assert defaults['POST_WAKE_GRACE_MS'] == 35000
    assert defaults['STALL_ESCALATE_MS'] == 120000
    assert defaults['WAKE_DEBOUNCE_MS'] == 400
    assert defaults['WAKE_COOLDOWN_MS'] == 5000
    assert defaults['RING_MAX_ENTRIES'] == 80

    # Mutating getDefaults() / getLog() returns must not mutate closure state
    snap = page.evaluate(
        """() => {
            const pg = window.dash_clientside.poll_guard;
            const d = pg.getDefaults();
            d.HOME_TIMEOUT_MS = 1;
            const log1 = pg.getLog();
            if (log1.entries.length) {
                log1.entries[0].ev = 'MUTATED';
            }
            log1.entries.push({ev: 'FAKE'});
            const log2 = pg.getLog();
            return {
                homeTimeout: pg.getDefaults().HOME_TIMEOUT_MS,
                len1: log1.entries.length,
                len2: log2.entries.length,
                firstEv: log2.entries.length ? log2.entries[0].ev : null,
                tabId: log2.tab_id,
            };
        }"""
    )
    assert snap['homeTimeout'] == 45000
    assert snap['firstEv'] != 'MUTATED'
    assert snap['len2'] == snap['len1'] - 1
    assert re.fullmatch(r'[a-f0-9]{8}', snap['tabId'])

    # Push > 80 events via synthetic settled ticks -> capped at <= 80
    count = page.evaluate(
        """() => {
            const pg = window.dash_clientside.poll_guard;
            for (let i = 0; i < 95; i += 1) {
                const d = pg.beforePollDispatch('/', {kind: 'home', isMount: false, nIntervals: i + 10, expectedIntervalMs: 35000});
                pg.registerController(d.token, new AbortController(), {epoch: d.epoch, deadlineMono: 9999999, deadlineWall: 9999999999999, startedHidden: false, pg: 'home', seq: i + 10});
                pg.onPollSettled(d.token, {status: 500, ok: false, aborted: false, abortReason: null, bodyError: false, headers: null, ms: 10});
            }
            return pg.getLog().entries.length;
        }"""
    )
    assert count <= 80

    page2 = context.new_page()
    try:
        page2.goto(e2e_server + '/', wait_until='domcontentloaded')
        _wait(page2, '#home-game-list a')
        tab2 = page2.evaluate('() => window.dash_clientside.poll_guard.getLog().tab_id')
        assert re.fullmatch(r'[a-f0-9]{8}', tab2)
        assert tab2 != snap['tabId']
    finally:
        page2.close()


def test_home_hidden_tab_repause_and_resume(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.clock.install()
    network_ticks = []

    def _route(route):
        payload = _payload(route.request)
        changed = payload.get('changedPropIds') or []
        if _is_poll_tick(payload, 'home-interval') or (
            'home-scope-store.data' in changed
            and 'home-interval.disabled' in str(payload.get('output') or '')
            and page.evaluate('() => document.hidden')
        ):
            if _is_poll_tick(payload, 'home-interval'):
                network_ticks.append(payload)
            _mock_json_response(
                route,
                {'multi': True, 'response': {'home-interval': {'disabled': False}}},
                headers={'X-Poll-Has-Live': '1', 'X-Poll-Cadence-S': '35', 'X-Poll-Delayed': '0'},
            )
            return
        route.continue_()

    page.route(DASH_UPDATE_RE, _route)
    try:
        page.goto(e2e_server + '/', wait_until='domcontentloaded')
        _wait(page, '#home-game-list a')
        page.wait_for_function("() => document.body.getAttribute('data-home-poll-active') === '1'")

        page.evaluate(
            """() => {
                window.__setPropsCalls = [];
                const orig = window.dash_clientside.set_props;
                window.dash_clientside.set_props = function(id, props) {
                    window.__setPropsCalls.push({id, props});
                    return orig.apply(this, arguments);
                };
            }"""
        )
        _set_hidden(page, True)
        assert page.evaluate("() => document.body.getAttribute('data-home-poll-active')") == '1'
        page.evaluate('() => { window.__setPropsCalls = []; }')

        # Late response carrying home-interval.disabled: false while hidden re-applies disabled: true
        page.evaluate(
            """async () => {
                const body = JSON.stringify({
                    output: '..home-game-list.children...home-filter-store.data...home-interval.disabled..',
                    changedPropIds: ['home-scope-store.data'],
                    inputs: [{id: 'home-interval', property: 'n_intervals', value: 1}],
                    state: [],
                });
                const res = await fetch('/_dash-update-component', {
                    method: 'POST',
                    headers: {'content-type': 'application/json'},
                    body,
                });
                await res.json();
            }"""
        )
        # Re-pause runs on setTimeout(..., 0)
        page.clock.run_for(50)
        calls = page.evaluate('() => window.__setPropsCalls')
        assert any(c['id'] == 'home-interval' and c['props'].get('disabled') is True for c in calls)

        # Hidden regular tick aborts locally with zero network POST
        before_count = len(network_ticks)
        aborted_hidden = page.evaluate(
            """async () => {
                try {
                    await fetch('/_dash-update-component', {
                        method: 'POST',
                        headers: {'content-type': 'application/json'},
                        body: JSON.stringify({
                            output: '..home-game-list.children...home-filter-store.data...home-interval.disabled..',
                            changedPropIds: ['home-interval.n_intervals'],
                            inputs: [{id: 'home-interval', property: 'n_intervals', value: 2}],
                            state: [],
                        }),
                    });
                    return false;
                } catch (err) {
                    return err && err.name === 'AbortError';
                }
            }"""
        )
        assert aborted_hidden is True
        assert len(network_ticks) == before_count

        events = page.evaluate('() => window.dash_clientside.poll_guard.getLog().entries')
        assert any(e['ev'] == 'req_abort' and e['r'] == 'hidden_pause' for e in events)

        _set_hidden(page, False)
        _pause_now(page)
        _step(page, 600, chunk=200)
        events_after = page.evaluate('() => window.dash_clientside.poll_guard.getLog().entries')
        assert any(e['ev'] == 'wake_event' and e['r'] == 'wake_visible' for e in events_after)
    finally:
        page.unroute_all(behavior='ignoreErrors')


def test_game_hidden_tab_set_interval_disabled_repause(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.clock.install()

    def _route(route):
        payload = _payload(route.request)
        if payload.get('output') == 'interval-component.disabled':
            _mock_json_response(route, {'multi': False, 'response': {'props': {'disabled': False}}})
            return
        route.continue_()

    page.route(DASH_UPDATE_RE, _route)
    try:
        page.goto(e2e_server + f'/game/plg/{LIVE_ID}', wait_until='domcontentloaded')
        _wait(page, '.game-info-banner')
        page.wait_for_function("() => document.body.getAttribute('data-game-poll-active') === '1'")

        page.evaluate(
            """() => {
                window.__setPropsCalls = [];
                const orig = window.dash_clientside.set_props;
                window.dash_clientside.set_props = function(id, props) {
                    window.__setPropsCalls.push({id, props});
                    return orig.apply(this, arguments);
                };
            }"""
        )
        _set_hidden(page, True)
        page.evaluate('() => { window.__setPropsCalls = []; }')
        page.evaluate(
            """async () => {
                const res = await fetch('/_dash-update-component', {
                    method: 'POST',
                    headers: {'content-type': 'application/json'},
                    body: JSON.stringify({
                        output: 'interval-component.disabled',
                        changedPropIds: ['match_info_store.data'],
                        inputs: [{id: 'match_info_store', property: 'data', value: '{}'}],
                        state: [],
                    }),
                });
                await res.json();
            }"""
        )
        page.clock.run_for(50)
        calls = page.evaluate('() => window.__setPropsCalls')
        assert any(c['id'] == 'interval-component' and c['props'].get('disabled') is True for c in calls)
    finally:
        page.unroute_all(behavior='ignoreErrors')


def test_game_hung_poll_aborts_cleanly_and_recovers(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.clock.install()
    mode = {'hang_cold': True, 'hang_tick': False}
    hung_cold = []
    hung_tick = []
    seen_headers = []

    def _route(route):
        payload = _payload(route.request)
        if _is_poll_tick(payload, 'interval-component') or _is_game_mount(payload):
            seen_headers.append(dict(route.request.headers))
            if mode['hang_cold']:
                hung_cold.append(route)
                return
            if mode['hang_tick']:
                hung_tick.append(route)
                return
            route.continue_()
            return
        route.continue_()

    page.route(DASH_UPDATE_RE, _route)
    try:
        page.goto(e2e_server + f'/game/plg/{LIVE_ID}', wait_until='domcontentloaded')
        page.wait_for_selector('#game-poll-status', state='attached', timeout=20000)
        deadline = time.time() + 20.0
        while not hung_cold and time.time() < deadline:
            page.wait_for_timeout(100)
        assert len(hung_cold) >= 1

        # Pause interval-component while stepping virtual time so 400ms retries don't flood hung routes.
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {disabled: true})")
        # Cold-mount / pre-success poll uses 30s timeout (not aborted at 16s, aborted at 31s)
        _pause_now(page)
        _step(page, 16000, chunk=1000)
        early = page.evaluate('() => window.dash_clientside.poll_guard.getLog().entries')
        assert not any(e['ev'] == 'req_abort' and e['r'] == 'timeout' and e['pg'] == 'game' for e in early)

        _step(page, 15000, chunk=1000)
        after_cold = page.evaluate('() => window.dash_clientside.poll_guard.getLog().entries')
        assert any(e['ev'] == 'req_abort' and e['r'] == 'timeout' and e['pg'] == 'game' for e in after_cold)

        # Resume and allow a real poll to succeed so steady-state timeout drops to 15s
        mode['hang_cold'] = False
        page.clock.resume()
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {disabled: false})")
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 100})")
        _wait(page, '.game-info-banner')
        page.locator('#pane-bs table').first.wait_for(state='attached', timeout=20000)
        page.wait_for_function(
            "() => window.dash_clientside.poll_guard.getLog().entries.some((e) => e.ev === 'req_ok' && e.pg === 'game')",
            timeout=10000,
        )
        prior_aborts = page.evaluate(
            "() => window.dash_clientside.poll_guard.getLog().entries.filter((e) => e.ev === 'req_abort' && e.r === 'timeout').length"
        )

        # Hold steady-state tick and verify 15s timeout abort with zero Dash overlays
        mode['hang_tick'] = True
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 101})")
        deadline = time.time() + 10.0
        while not hung_tick and time.time() < deadline:
            page.wait_for_timeout(100)
        assert len(hung_tick) >= 1

        page.evaluate("() => window.dash_clientside.set_props('interval-component', {disabled: true})")
        _pause_now(page)
        _step(page, 16000, chunk=1000)
        entries = page.evaluate('() => window.dash_clientside.poll_guard.getLog().entries')
        aborts = [e for e in entries if e['ev'] == 'req_abort' and e['r'] == 'timeout' and e['pg'] == 'game']
        assert len(aborts) >= prior_aborts + 1
        assert page.locator('.dash-debug-menu').count() == 0
        assert page.locator('.dash-fe-error').count() == 0
        assert 'Updating...' not in page.title()

        # Next tick recovers cleanly and preserves Box Score tab
        mode['hang_tick'] = False
        page.clock.resume()
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {disabled: false})")
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 102})")
        page.wait_for_function(
            "() => window.dash_clientside.poll_guard.getLog().entries.slice(-3).some((e) => e.ev === 'req_ok')",
            timeout=10000,
        )
        assert page.locator('#pane-bs').is_visible()
        assert any(h.get('x-poll-reason') == 'timeout' for h in seen_headers)
    finally:
        _cleanup_routes(page, hung_cold + hung_tick)


def test_home_cold_mount_and_scope_switch_45s_timeout_and_watchdog_recovery(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.clock.install()
    state = {
        'hang_mount': True,
        'hang_scope': False,
        'mount_calls': 0,
        'scope_calls': 0,
        'tick_calls': 0,
        'tick_n': [],
    }
    held = []

    def _route(route):
        payload = _payload(route.request)
        changed = payload.get('changedPropIds') or []
        if 'home-scope-store.data' in changed and state['hang_scope']:
            state['scope_calls'] += 1
            held.append(route)
            return
        if _is_home_mount(payload):
            state['mount_calls'] += 1
            if state['hang_mount']:
                held.append(route)
                return
            route.continue_()
            return
        if _is_poll_tick(payload, 'home-interval'):
            state['tick_calls'] += 1
            inputs = payload.get('inputs') or []
            n_val = next((i.get('value') for i in inputs if i.get('id') == 'home-interval'), None)
            state['tick_n'].append(n_val)
            route.continue_()
            return
        route.continue_()

    page.route(DASH_UPDATE_RE, _route)
    try:
        page.goto(e2e_server + '/', wait_until='domcontentloaded')
        page.wait_for_function("() => !!window.dash_clientside && !!window.dash_clientside.poll_guard")
        page.wait_for_function("() => document.getElementById('home-poll-status') !== null")
        # Wait until the initial mount POST has actually hit the route interceptor before pausing
        deadline = time.time() + 10.0
        while state['mount_calls'] < 1 and time.time() < deadline:
            page.wait_for_timeout(100)
        assert state['mount_calls'] >= 1
        # Pause the browser's 35s dcc.Interval while keeping data-home-poll-active="1"
        # so the 75s watchdog kick (not a normal 35s tick) is exercised deterministically.
        page.evaluate("() => window.dash_clientside.set_props('home-interval', {disabled: true})")
        _pause_now(page)
        # Step past 45s timeout
        _step(page, 46000, chunk=1000)
        entries = page.evaluate('() => window.dash_clientside.poll_guard.getLog().entries')
        assert any(e['ev'] == 'req_abort' and e['r'] == 'timeout' and e['pg'] == 'home' for e in entries)

        # Watchdog kicks n_intervals = 1 past max(2 * 35s + 15s, 75s) = 85s and Home loads (loaded was false)
        _step(page, 41000, chunk=1000)
        entries2 = page.evaluate('() => window.dash_clientside.poll_guard.getLog().entries')
        assert any(e['ev'] == 'watchdog_kick' and e['pg'] == 'home' for e in entries2)
        state['hang_mount'] = False
        page.clock.resume()
        deadline = time.time() + 5.0
        while state['tick_calls'] < 1 and time.time() < deadline:
            page.wait_for_timeout(100)
        assert state['tick_calls'] >= 1
        assert 1 in state['tick_n']
        _wait(page, '#home-game-list a', timeout=15000)

        # Verify home-scope-store.data switch (EASL) also uses 45s timeout
        prior_aborts = page.evaluate(
            "() => window.dash_clientside.poll_guard.getLog().entries.filter((e) => e.ev === 'req_abort' && e.r === 'timeout').length"
        )
        state['hang_scope'] = True
        page.locator('#home-league').get_by_text('EASL', exact=True).click()
        deadline = time.time() + 10.0
        while state['scope_calls'] < 1 and time.time() < deadline:
            page.wait_for_timeout(100)
        assert state['scope_calls'] >= 1
        _pause_now(page)
        _step(page, 16000, chunk=1000)
        mid_aborts = page.evaluate(
            "() => window.dash_clientside.poll_guard.getLog().entries.filter((e) => e.ev === 'req_abort' && e.r === 'timeout').length"
        )
        assert mid_aborts == prior_aborts
        _step(page, 30000, chunk=1000)
        end_aborts = page.evaluate(
            "() => window.dash_clientside.poll_guard.getLog().entries.filter((e) => e.ev === 'req_abort' && e.r === 'timeout').length"
        )
        assert end_aborts >= prior_aborts + 1
        state['hang_scope'] = False
        page.clock.resume()
        page.evaluate("() => window.dash_clientside.set_props('home-interval', {n_intervals: 100})")
        page.wait_for_function("() => document.body.innerText.includes('TBD')", timeout=15000)
    finally:
        _cleanup_routes(page, held)


def test_auth_401_cancels_timer_no_state_a_flash(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.clock.install()
    login_urls = []

    def _login_route(route):
        login_urls.append(route.request.url)
        route.abort('aborted')

    def _api_route(route):
        payload = _payload(route.request)
        if _is_poll_tick(payload, 'interval-component'):
            route.fulfill(status=401, content_type='application/json', body='{"error":"unauth"}')
            return
        route.continue_()

    page.route('**/login*', _login_route)
    page.route(DASH_UPDATE_RE, _api_route)
    try:
        page.goto(e2e_server + f'/game/plg/{LIVE_ID}', wait_until='domcontentloaded')
        _wait(page, '.game-info-banner')
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 100})")
        deadline = time.time() + 10.0
        while not login_urls and time.time() < deadline:
            page.wait_for_timeout(100)
        assert any('/login?next=' in u for u in login_urls)
        entries = page.evaluate('() => window.dash_clientside.poll_guard.getLog().entries')
        auth_entries = [e for e in entries if e['ev'] == 'auth_401_redirect']
        assert len(auth_entries) >= 1
        assert auth_entries[-1]['f'] == 0
        assert page.evaluate("() => (document.getElementById('game-poll-status')?.textContent || '').trim()") == ''
        _pause_now(page)
        _step(page, 20000, chunk=2000)
        entries_after = page.evaluate('() => window.dash_clientside.poll_guard.getLog().entries')
        assert not any(e['ev'] == 'req_abort' and e['r'] == 'timeout' for e in entries_after)
    finally:
        page.unroute_all(behavior='ignoreErrors')


def test_offline_online_recovery_and_escalated_reload_keeps_report_edits(page, e2e_server):
    # Part 1: Offline latch cleared by HTTP 200 and re-armed on next offline event
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.clock.install()
    page.goto(e2e_server + f'/game/plg/{LIVE_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 100})")
    page.wait_for_function(
        "() => window.dash_clientside.poll_guard.getLog().entries.some((e) => e.ev === 'req_ok')",
        timeout=10000,
    )
    _set_online(page, False, fire_event=True)
    text_off = page.locator('#game-poll-status').inner_text()
    assert 'Offline — showing last update.' in text_off
    assert 'Retrying' not in text_off
    assert page.locator('#game-poll-status .poll-reload-btn').count() == 0

    # HTTP 200 latches offlineSuppressed even while navigator.onLine remains false
    page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 101})")
    page.wait_for_function("() => (document.getElementById('game-poll-status').textContent || '').trim() === ''", timeout=10000)

    # Next offline event clears latch
    _set_online(page, False, fire_event=True)
    assert 'Offline — showing last update.' in page.locator('#game-poll-status').inner_text()
    _set_online(page, True, fire_event=True)
    assert page.locator('#game-poll-status').inner_text().strip() == ''

    # Part 2: Escalated 3-failure Reload page button preserves FINISHED Report edits
    fail_mode = {'on': False}

    def _fail_route(route):
        payload = _payload(route.request)
        if fail_mode['on'] and _is_poll_tick(payload, 'interval-component'):
            route.fulfill(status=503, content_type='application/json', body='{"error":"down"}')
            return
        route.continue_()

    page.route(DASH_UPDATE_RE, _fail_route)
    try:
        _open_desktop_report(page, e2e_server, FINISHED_ID)
        _set_online(page, True, fire_event=False)
        note = page.locator('#report-papers [data-text-block]').first
        note.click()
        page.keyboard.type('Keep this note')
        page.evaluate('() => document.activeElement && document.activeElement.blur && document.activeElement.blur()')
        page.wait_for_timeout(300)

        fail_mode['on'] = True
        for idx, n_val in enumerate((100, 101, 102), start=1):
            page.evaluate(f"() => window.dash_clientside.set_props('interval-component', {{n_intervals: {n_val}}})")
            page.wait_for_function(
                f"() => window.dash_clientside.poll_guard.getLog().entries.filter((e) => e.ev === 'req_error').length >= {idx}",
                timeout=10000,
            )
        status_text = page.locator('#game-poll-status').inner_text()
        assert 'Update check stalled — retrying...' in status_text
        assert 'Copy diagnostics' not in status_text
        btn = page.locator('#game-poll-status .poll-reload-btn')
        assert btn.is_visible()
        assert btn.inner_text().strip() == 'Reload page'

        fail_mode['on'] = False
        with page.expect_navigation(wait_until='domcontentloaded'):
            btn.click()
        _open_desktop_report(page, e2e_server, FINISHED_ID)
        note_after = page.locator('#report-papers [data-text-block]').first
        assert 'Keep this note' in (note_after.inner_text() or '')
    finally:
        page.unroute_all(behavior='ignoreErrors')


def test_state_b_adaptive_staleness_precedence_and_exclusions(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.clock.install()
    hdrs = {
        'X-Poll-Has-Live': '1',
        'X-Poll-Snap-Age-S': '180',
        'X-Poll-Cadence-S': '35',
        'X-Poll-Cooldown-S': '0',
        'X-Poll-Delayed': '0',
    }
    mode = {'strip': False, 'mock': False, 'headers': dict(hdrs)}

    def _route(route):
        payload = _payload(route.request)
        if mode['mock'] and (_is_poll_tick(payload, 'interval-component') or _is_poll_tick(payload, 'home-interval')):
            if mode['strip']:
                _mock_json_response(route, {'multi': True, 'response': {}})
            else:
                _mock_json_response(route, {'multi': True, 'response': {}}, headers=mode['headers'])
            return
        route.continue_()

    page.route(DASH_UPDATE_RE, _route)
    try:
        page.goto(e2e_server + f'/game/plg/{LIVE_ID}', wait_until='domcontentloaded')
        _wait(page, '.game-info-banner')
        mode['mock'] = True
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 100})")
        page.wait_for_function(
            "() => (document.getElementById('game-poll-status').textContent || '').includes('No live refresh for 3m (connection OK).')",
            timeout=10000,
        )

        # Post-wake 35s grace suppresses State B until grace expires
        _set_hidden(page, True)
        _set_hidden(page, False)
        _pause_now(page)
        _step(page, 600, chunk=200)
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 105})")
        _step(page, 1000, chunk=200)
        assert page.evaluate("() => (document.getElementById('game-poll-status')?.textContent || '').trim()") == ''
        _step(page, 36000, chunk=2000)
        assert 'No live refresh for' in page.locator('#game-poll-status').inner_text()
        page.clock.resume()

        # Absent X-Poll-Snap-Age-S suppresses State B
        mode['headers'] = {'X-Poll-Has-Live': '1', 'X-Poll-Cadence-S': '35', 'X-Poll-Cooldown-S': '0', 'X-Poll-Delayed': '0'}
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 101})")
        page.wait_for_function("() => (document.getElementById('game-poll-status').textContent || '').trim() === ''", timeout=10000)

        # X-Poll-Delayed: 1 without visible .poll-server-delayed renders fallback and suppresses State B
        mode['headers'] = {'X-Poll-Has-Live': '1', 'X-Poll-Snap-Age-S': '180', 'X-Poll-Cadence-S': '35', 'X-Poll-Cooldown-S': '0', 'X-Poll-Delayed': '1'}
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 102})")
        page.wait_for_function(
            "() => (document.getElementById('game-poll-status').textContent || '').includes('Refresh delayed. Showing the last update.')",
            timeout=10000,
        )

        # Visible .poll-server-delayed node suppresses inline slot
        page.evaluate(
            """() => {
                const el = document.createElement('div');
                el.className = 'poll-server-delayed';
                el.id = '__test_delayed_dom';
                el.textContent = 'Refresh delayed.';
                document.body.appendChild(el);
            }"""
        )
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 103})")
        page.wait_for_function("() => (document.getElementById('game-poll-status').textContent || '').trim() === ''", timeout=10000)
        page.evaluate("() => { const n = document.getElementById('__test_delayed_dom'); if (n) n.remove(); }")

        # Stripped X-Poll-* headers disable State B
        mode['strip'] = True
        page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 104})")
        page.wait_for_function("() => (document.getElementById('game-poll-status').textContent || '').trim() === ''", timeout=10000)

        # Exclusions on pregame, FINISHED, and CONFIRMED
        mode['strip'] = False
        mode['mock'] = False
        mode['headers'] = {'X-Poll-Has-Live': '0', 'X-Poll-Cadence-S': '35', 'X-Poll-Cooldown-S': '0', 'X-Poll-Delayed': '0'}
        for gid in (PENDING_ID, FINISHED_ID, FINISHED_2_ID):
            mode['mock'] = False
            page.goto(e2e_server + f'/game/plg/{gid}', wait_until='domcontentloaded')
            _wait(page, '.game-info-banner')
            mode['mock'] = True
            page.evaluate("() => window.dash_clientside.set_props('interval-component', {n_intervals: 100})")
            page.wait_for_timeout(300)
            assert 'No live refresh' not in (page.locator('#game-poll-status').text_content() or '')

        # Home: stale live headers show State B, switching Show to Results clears immediately
        mode['headers'] = dict(hdrs)
        mode['mock'] = False
        page.goto(e2e_server + '/', wait_until='domcontentloaded')
        _wait(page, '#home-show')
        mode['mock'] = True
        page.evaluate("() => window.dash_clientside.set_props('home-interval', {n_intervals: 100})")
        page.wait_for_function(
            "() => (document.getElementById('home-poll-status').textContent || '').includes('No live refresh for 3m (connection OK).')",
            timeout=10000,
        )
        page.locator('#home-show').get_by_text('Results', exact=True).click()
        page.wait_for_function("() => (document.getElementById('home-poll-status').textContent || '').trim() === ''", timeout=10000)
    finally:
        page.unroute_all(behavior='ignoreErrors')


def test_game_interval_tracking_spa_transitions_popstate_and_isolation(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.clock.install()
    page.goto(e2e_server + f'/game/plg/{FINISHED_2_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    page.wait_for_function("() => document.body.getAttribute('data-game-poll-active') === '0'")

    # Confirm nested response interval tracking across 400 -> 600 -> 800 -> 1200 -> 2000 -> 35000
    def _interval_route(route):
        payload = _payload(route.request)
        if payload.get('output') == 'interval-component.interval':
            step = next((i.get('value') for i in payload.get('inputs', []) if i.get('id') == 'step'), 35000)
            _mock_json_response(
                route,
                {'multi': True, 'response': {'interval-component': {'interval': step}}},
                headers={'X-Poll-Has-Live': '1', 'X-Poll-Cadence-S': '35', 'X-Poll-Delayed': '0'},
            )
            return
        route.continue_()

    page.route(DASH_UPDATE_RE, _interval_route)
    try:
        for val in (400, 600, 800, 1200, 2000, 35000):
            page.evaluate(
                """async (v) => {
                    const r = await fetch('/_dash-update-component', {
                        method: 'POST',
                        headers: {'content-type': 'application/json'},
                        body: JSON.stringify({
                            output: 'interval-component.interval',
                            changedPropIds: ['tabs.value'],
                            inputs: [{id: 'step', property: 'value', value: v}],
                            state: [],
                        }),
                    });
                    await r.json();
                }""",
                val,
            )

        # CONFIRMED game for 90s produces zero watchdog_kick entries
        _pause_now(page)
        _step(page, 90000, chunk=5000)
        entries_conf = page.evaluate('() => window.dash_clientside.poll_guard.getLog().entries')
        assert not any(e['ev'] == 'watchdog_kick' for e in entries_conf)

        # SPA transition CONFIRMED -> /game/plg/live-regular resets stale data-game-poll-active
        page.evaluate(
            """(url) => {
                window.history.pushState({}, '', url);
                window.dash_clientside.page_nav.sync(url);
            }""",
            f'/game/plg/{LIVE_ID}',
        )
        assert page.evaluate("() => document.body.getAttribute('data-game-poll-active')") is None

        # Browser back popstate triggers route change
        page.evaluate(
            """() => {
                window.history.back();
                window.dispatchEvent(new PopStateEvent('popstate'));
            }"""
        )
        entries_back = page.evaluate('() => window.dash_clientside.poll_guard.getLog().entries')
        assert any(e['ev'] == 'route_change' for e in entries_back)

        # Team Stats isolation: zero watchdog_kick after 90s
        page.evaluate(
            """() => {
                window.history.pushState({}, '', '/team-stats');
                window.dash_clientside.page_nav.sync('/team-stats');
            }"""
        )
        _step(page, 90000, chunk=5000)
        entries_ts = page.evaluate('() => window.dash_clientside.poll_guard.getLog().entries')
        assert not any(e['ev'] == 'watchdog_kick' for e in entries_ts)
    finally:
        page.unroute_all(behavior='ignoreErrors')


def test_poll_status_375px_no_overflow_and_print_hidden(page, e2e_server):
    page.set_viewport_size({'width': 375, 'height': 812})
    for path, slot_id in (('/', 'home-poll-status'), (f'/game/plg/{LIVE_ID}', 'game-poll-status')):
        page.goto(e2e_server + path, wait_until='domcontentloaded')
        page.wait_for_selector(f'#{slot_id}', state='attached', timeout=20000)
        page.evaluate(
            """(sid) => {
                const slot = document.getElementById(sid);
                slot.innerHTML = '<div class="poll-status-line poll-status-stalled"><span>Connection issue — retrying...</span><button type="button" class="poll-reload-btn">Reload page</button></div>';
            }""",
            slot_id,
        )
        overflow = page.evaluate('() => document.documentElement.scrollWidth > window.innerWidth + 1')
        assert overflow is False, path
        page.emulate_media(media='print')
        display = page.evaluate(f"() => getComputedStyle(document.getElementById('{slot_id}')).display")
        assert display == 'none', path
        page.emulate_media(media='screen')
