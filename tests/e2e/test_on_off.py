# -*- coding: utf-8 -*-
import json
import time

from auth.cookie import COOKIE_NAME, sign_session
from tests.e2e.auth_env import E2E_SESSION_SECRET
from tests.e2e.fixtures import AWAY, HOME


def _wait_tab1_ready(page):
    errors = []
    page.on('pageerror', lambda err: errors.append(f'pageerror: {err}'))
    page.on('response', lambda res: errors.append(f'http {res.status} {res.url}') if res.status >= 400 else None)
    try:
        page.wait_for_function(
            '''() => document.querySelectorAll('#oo-tab1-body .braves-clean-table').length === 9''',
            timeout=20000,
        )
    except Exception as exc:
        state = page.evaluate(
            '''() => ({
                tables: document.querySelectorAll('#oo-tab1-body .braves-clean-table').length,
                skeletons: document.querySelectorAll('#oo-tab1-body .mantine-Skeleton-root').length,
                alerts: document.querySelectorAll('#oo-tab1-body [role="alert"]').length,
                teamVal: document.getElementById('oo-team')?.value || '',
                stamp: document.getElementById('oo-stamp')?.innerText.trim() || '',
            })'''
        )
        raise AssertionError(f'tab1 not ready: state={state} errors={errors}') from exc


def _select_mantine_option(page, input_selector, option_text):
    page.locator(input_selector).click()
    option = page.locator('[role="option"]').filter(has_text=option_text).first
    option.wait_for(state='visible', timeout=10000)
    option.click()


def _open_wowy_popover(page):
    dropdown = page.locator('.oo-wowy-popover-dropdown')
    if not dropdown.is_visible():
        trigger = page.locator('#oo-wowy-trigger')
        box = trigger.bounding_box()
        trigger.click(position={'x': max(2, box['width'] - 10), 'y': box['height'] / 2})
        dropdown.wait_for(state='visible', timeout=20000)
        page.wait_for_function(
            "() => parseFloat(document.querySelector('.oo-wowy-popover-dropdown')?.style.maxHeight || '0') > 0",
            timeout=5000,
        )


def _close_wowy_popover(page):
    dropdown = page.locator('.oo-wowy-popover-dropdown')
    if dropdown.is_visible():
        page.keyboard.press('Escape')
        dropdown.wait_for(state='hidden', timeout=20000)


def _pick_wowy_options(page, labels):
    _open_wowy_popover(page)
    dropdown = page.locator('.oo-wowy-popover-dropdown')
    for text in labels:
        cb_label = dropdown.locator('label').filter(has_text=text).first
        cb_label.wait_for(state='visible', timeout=20000)
        cb_label.click()
    _close_wowy_popover(page)


def _attach_error_listeners(page):
    errors = []
    page.on('pageerror', lambda err: errors.append(f'pageerror: {err}'))

    def _on_console(msg):
        if msg.type != 'error':
            return
        text = msg.text or ''
        # Ignore offline sandbox Iconify CDN fetches and Dash 4 use_pages _pages_dummy startup quirk.
        if 'ERR_INTERNET_DISCONNECTED' in text:
            return
        if "Cannot read properties of undefined (reading 'apply')" in text and 'dash_renderer' in text:
            return
        errors.append(f'console.error: {text}')

    page.on('console', _on_console)
    return errors


def _arm_skeleton_observer(page):
    page.evaluate(
        '''() => {
            if (window.__ooSkelObs) {
                window.__ooSkelObs.disconnect();
            }
            window.__ooSkelState = {
                tab1: false,
                tab2: false,
                controlsEnabled: false,
            };
            function check() {
                const t1 = document.querySelectorAll('#oo-tab1-body .mantine-Skeleton-root').length > 0;
                const t2 = document.querySelectorAll('#oo-tab2-body .mantine-Skeleton-root').length > 0;
                if (t1) window.__ooSkelState.tab1 = true;
                if (t2) window.__ooSkelState.tab2 = true;
                if (t1 || t2) {
                    const ids = ['oo-season', 'oo-team', 'oo-opponent', 'oo-stadium'];
                    const enabled = ids.every((id) => {
                        const el = document.getElementById(id);
                        return !el || !el.disabled;
                    });
                    if (enabled) window.__ooSkelState.controlsEnabled = true;
                }
            }
            const obs = new MutationObserver(check);
            ['oo-tab1-body', 'oo-tab2-body'].forEach((id) => {
                const el = document.getElementById(id);
                if (el) obs.observe(el, { childList: true, subtree: true });
            });
            window.__ooSkelObs = obs;
        }'''
    )


def _read_skeleton_observer(page):
    return page.evaluate(
        '''() => {
            if (window.__ooSkelObs) {
                window.__ooSkelObs.disconnect();
                window.__ooSkelObs = null;
            }
            return window.__ooSkelState || { tab1: false, tab2: false, controlsEnabled: false };
        }'''
    )


def test_on_off_desktop_and_mobile_layout_sort_played_in_and_zero_refetch(page, e2e_server):
    page_errors = _attach_error_listeners(page)
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/on-off', wait_until='domcontentloaded')
    _wait_tab1_ready(page)

    # Auto-selected default team (Taipei Fubon Braves), no All Teams
    team_val = page.locator('#oo-team').input_value()
    assert team_val == HOME

    # 9 Tab 1 cards in exact order + PACE header + Box Score # / PLAYER styling & full-name tooltip
    info = page.evaluate(
        '''() => {
            const titles = [...document.querySelectorAll('#oo-tab1-body .braves-card-wrapper > p')]
                .map((p) => p.innerText.trim().toLowerCase());
            const overviewGroups = [...document.querySelectorAll('#oo-card-overview thead tr:first-child th.braves-th-group')]
                .map((th) => th.innerText.trim());
            const basicOffGroups = [...document.querySelectorAll('#oo-card-basic_off thead tr:first-child th.braves-th-group')]
                .map((th) => th.innerText.trim());
            const basicDefGroups = [...document.querySelectorAll('#oo-card-basic_def thead tr:first-child th.braves-th-group')]
                .map((th) => th.innerText.trim());
            const jerseyTd = document.querySelector('#oo-card-overview tbody td:first-child');
            const playerTd = document.querySelector('#oo-card-overview tbody td:nth-child(2)');
            const playerSpan = playerTd ? playerTd.querySelector('span[title]') : null;
            return {
                titles,
                overviewGroups,
                basicOffGroups,
                basicDefGroups,
                jerseyText: jerseyTd ? jerseyTd.innerText.trim() : '',
                jerseyColor: jerseyTd ? getComputedStyle(jerseyTd).color : '',
                jerseyWeight: jerseyTd ? getComputedStyle(jerseyTd).fontWeight : '',
                playerText: playerSpan ? playerSpan.innerText.trim() : '',
                playerColor: playerTd ? getComputedStyle(playerTd).color : '',
                playerWeight: playerTd ? getComputedStyle(playerTd).fontWeight : '',
                tooltip: playerSpan ? playerSpan.getAttribute('title') : '',
                stamp: document.getElementById('oo-stamp')?.innerText.trim() || '',
                allTeamsPresent: (document.getElementById('oo-team-probes')?.innerText || '').includes('All Teams'),
            };
        }'''
    )
    assert info['allTeamsPresent'] is False
    assert info['titles'] == [
        'overview',
        'four factors — offense',
        'four factors — defense',
        'advanced — offense',
        'advanced — defense',
        'key stats — offense',
        'key stats — defense',
        'basic — offense',
        'basic — defense',
    ]
    assert info['overviewGroups'][-1] == 'PACE'
    assert info['basicOffGroups'] == ['2PT%', '3PT%', 'Opp ST%', 'Opp BS%']
    assert info['basicDefGroups'] == ['Opp 2PT%', 'Opp 3PT%', 'ST%', 'BS%']
    assert not info['jerseyText'].startswith('#')
    assert info['jerseyColor'] == 'rgb(100, 116, 139)'  # #64748b
    assert int(info['jerseyWeight']) == 600
    assert info['playerColor'] == 'rgb(30, 41, 59)'  # #1e293b
    assert int(info['playerWeight']) == 700
    assert info['tooltip'] == info['playerText']
    assert 'On:' not in info['tooltip']
    initial_stamp = info['stamp']
    assert 'Last Update:' in initial_stamp

    # Track /_dash-update-component payloads during Tab 1 interactions (zero scope refetch)
    dash_outputs = []

    def _on_request(req):
        if req.url.endswith('/_dash-update-component') and req.method == 'POST':
            try:
                body = json.loads(req.post_data or '{}')
                dash_outputs.append(str(body.get('output') or ''))
            except Exception:
                pass

    page.on('request', _on_request)

    # Check #1 Lin Off Min before Played-In toggle (td[0]=#, td[1]=PLAYER, td[2]=On Min, td[3]=Off Min)
    def _lin_off_min():
        return page.evaluate(
            '''() => {
                const rows = [...document.querySelectorAll('#oo-card-overview tbody tr')];
                for (const tr of rows) {
                    const cells = [...tr.querySelectorAll('td')].map((td) => td.innerText.trim());
                    if (cells[1] && cells[1].includes('Lin')) return cells[3];
                }
                return null;
            }'''
        )

    assert _lin_off_min() == '18:00'

    # Toggle Played-In Games Only -> #1 Lin Off Min becomes 6:00
    page.locator('#oo-played-in').click()
    page.wait_for_function(
        '''() => {
            const rows = [...document.querySelectorAll('#oo-card-overview tbody tr')];
            for (const tr of rows) {
                const cells = [...tr.querySelectorAll('td')].map((td) => td.innerText.trim());
                if (cells[1] && cells[1].includes('Lin')) return cells[3] === '6:00';
            }
            return false;
        }''',
        timeout=20000,
    )
    # Toggle back off
    page.locator('#oo-played-in').click()
    page.wait_for_function(
        '''() => {
            const rows = [...document.querySelectorAll('#oo-card-overview tbody tr')];
            for (const tr of rows) {
                const cells = [...tr.querySelectorAll('td')].map((td) => td.innerText.trim());
                if (cells[1] && cells[1].includes('Lin')) return cells[3] === '18:00';
            }
            return false;
        }''',
        timeout=20000,
    )

    # Click # sort on Overview -> asc-first numeric sort across all 7 cards
    page.locator('#oo-card-overview thead th.oo-col-jersey button.ts-sort-hit').click()
    page.locator('.oo-sort-bar').wait_for(state='visible', timeout=20000)
    jersey_sort = page.evaluate(
        '''() => {
            const bar = document.querySelector('.oo-sort-bar')?.innerText.trim() || '';
            const cardJerseys = [...document.querySelectorAll('#oo-tab1-body .braves-card-wrapper')].map((card) =>
                [...card.querySelectorAll('tbody tr td:first-child')].map((td) => td.innerText.trim())
            );
            return { bar, cardJerseys };
        }'''
    )
    assert 'Sorted by: # ↑' in jersey_sort['bar']
    assert len(jersey_sort['cardJerseys']) == 9
    assert all(order == jersey_sort['cardJerseys'][0] for order in jersey_sort['cardJerseys'])
    assert jersey_sort['cardJerseys'][0][0] == '1'

    # Click Card 9 PLAYER sort -> canonical 'Sorted by: Player ↑', then Card 1 PLAYER advances to desc
    page.locator('#oo-card-basic_def thead th.oo-col-player button.ts-sort-hit').click()
    page.wait_for_function(
        '''() => (document.querySelector('.oo-sort-bar')?.innerText || '').includes('Sorted by: Player ↑')''',
        timeout=20000,
    )
    page.locator('#oo-card-overview thead th.oo-col-player button.ts-sort-hit').click()
    page.wait_for_function(
        '''() => (document.querySelector('.oo-sort-bar')?.innerText || '').includes('Sorted by: Player ↓')''',
        timeout=20000,
    )

    # Click Reset -> sort bar gone, default On Min desc restored (#1 Lin last with 6:00)
    page.locator('.oo-sort-bar button', has_text='Reset').click()
    page.wait_for_function(
        '''() => !document.querySelector('.oo-sort-bar')''',
        timeout=20000,
    )
    default_last = page.evaluate(
        '''() => {
            const rows = [...document.querySelectorAll('#oo-card-overview tbody tr td:nth-child(2)')]
                .map((td) => td.innerText.trim());
            return rows[rows.length - 1];
        }'''
    )
    assert default_last == 'Lin'

    # Confirm zero scope reloads during Played-In toggle, sort, and reset
    assert page.locator('#oo-stamp').inner_text().strip() == initial_stamp
    assert not any('oo-scope-store' in out or 'oo-stamp' in out or 'oo-job' in out for out in dash_outputs)

    # Desktop wide (>768px) dual-sticky check on widest card (Overview)
    page.set_viewport_size({'width': 820, 'height': 900})
    page.wait_for_timeout(150)
    desktop_sticky = page.evaluate(
        '''() => {
            const scroller = document.querySelector('#oo-card-overview .braves-table-scroll');
            scroller.scrollLeft = 0;
            const c1 = document.querySelector('#oo-card-overview tbody td:first-child');
            const c2 = document.querySelector('#oo-card-overview tbody td:nth-child(2)');
            const c3 = document.querySelector('#oo-card-overview tbody td:nth-child(3)');
            const r1b = c1.getBoundingClientRect();
            const r2b = c2.getBoundingClientRect();
            const r3b = c3.getBoundingClientRect();
            scroller.scrollLeft = 180;
            const r1a = c1.getBoundingClientRect();
            const r2a = c2.getBoundingClientRect();
            const r3a = c3.getBoundingClientRect();
            return {
                c1Pinned: Math.abs(r1a.left - r1b.left) <= 2,
                c2Pinned: Math.abs(r2a.left - r2b.left) <= 2,
                noGapOrOverlap: Math.abs(r2a.left - r1a.right) <= 2,
                c3Scrolled: r3a.left < r3b.left - 40,
            };
        }'''
    )
    assert desktop_sticky['c1Pinned'] is True
    assert desktop_sticky['c2Pinned'] is True
    assert desktop_sticky['noGapOrOverlap'] is True
    assert desktop_sticky['c3Scrolled'] is True

    # Mobile 375px layout & dual-sticky checks
    page.set_viewport_size({'width': 375, 'height': 812})
    page.wait_for_timeout(300)
    mobile = page.evaluate(
        '''() => {
            const tabs = [...document.querySelectorAll('#oo-tabs .mantine-Tabs-tab')];
            const r0 = tabs[0].getBoundingClientRect();
            const r1 = tabs[1].getBoundingClientRect();
            const seasonFz = parseFloat(getComputedStyle(document.getElementById('oo-season')).fontSize);
            const teamFz = parseFloat(getComputedStyle(document.getElementById('oo-team')).fontSize);
            const scroller = document.querySelector('#oo-card-overview .braves-table-scroll');
            scroller.scrollLeft = 0;
            const c1 = document.querySelector('#oo-card-overview tbody td:first-child');
            const c2 = document.querySelector('#oo-card-overview tbody td:nth-child(2)');
            const c3 = document.querySelector('#oo-card-overview tbody td:nth-child(3)');
            const span = c2.querySelector('span');
            const r1b = c1.getBoundingClientRect();
            const r2b = c2.getBoundingClientRect();
            const r3b = c3.getBoundingClientRect();
            scroller.scrollLeft = 180;
            const r1a = c1.getBoundingClientRect();
            const r2a = c2.getBoundingClientRect();
            const r3a = c3.getBoundingClientRect();
            return {
                overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 4,
                tabsSameRow: Math.abs(r0.top - r1.top) <= 2 && r0.right <= r1.left + 2,
                seasonFz,
                teamFz,
                c1Pinned: Math.abs(r1a.left - r1b.left) <= 2,
                c2Pinned: Math.abs(r2a.left - r2b.left) <= 2,
                noGapOrOverlap: Math.abs(r2a.left - r1a.right) <= 2,
                c3Scrolled: r3a.left < r3b.left - 40,
                spanWidth: span ? span.getBoundingClientRect().width : 999,
            };
        }'''
    )
    assert mobile['overflow'] is False
    assert mobile['tabsSameRow'] is True
    assert mobile['seasonFz'] >= 16
    assert mobile['teamFz'] >= 16
    assert mobile['c1Pinned'] is True
    assert mobile['c2Pinned'] is True
    assert mobile['noGapOrOverlap'] is True
    assert mobile['c3Scrolled'] is True
    assert mobile['spanWidth'] <= 101

    # Switch to Tab 2 ('WOWY') at 375px and verify trigger font-size >= 16px
    page.locator('#oo-tabs [role="tab"]').filter(has_text='WOWY').click()
    page.locator('#oo-wowy-trigger').wait_for(state='visible', timeout=10000)
    trigger_fz = page.evaluate(
        '''() => parseFloat(getComputedStyle(document.getElementById('oo-wowy-trigger')).fontSize)'''
    )
    assert trigger_fz >= 16
    assert page_errors == []


def test_on_off_wowy_picker_2x2_grid_sorting_and_filter_switching(page, e2e_server):
    page_errors = _attach_error_listeners(page)
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/on-off', wait_until='domcontentloaded')
    _wait_tab1_ready(page)

    page.locator('#oo-tabs [role="tab"]').filter(has_text='WOWY').click()
    page.locator('#oo-tab2-body').get_by_text('Select 2 to 4 players.').wait_for(state='visible', timeout=10000)
    assert page.locator('#oo-wowy-hint').is_visible() is True

    # Open picker: click-only (no text search input), grouped by team, viewport maxHeight set,
    # and 1-team dropdown width sized to max(team name, longest player) rather than 4-pill trigger width
    _open_wowy_popover(page)
    picker_info = page.evaluate(
        '''() => {
            const wrap = document.getElementById('oo-wowy-players-wrap');
            const dd = document.querySelector('.oo-wowy-popover-dropdown');
            const textInputs = [
                ...(wrap ? wrap.querySelectorAll('input[type="text"], input[type="search"]') : []),
                ...(dd ? dd.querySelectorAll('input[type="text"], input[type="search"]') : []),
            ];
            const titles = [...(dd ? dd.querySelectorAll('.oo-wowy-group-title') : [])].map((n) => n.innerText.trim());
            const maxH = dd ? parseFloat(dd.style.maxHeight || '0') : 0;
            const ddW = dd ? dd.getBoundingClientRect().width : 0;
            const trigW = wrap ? wrap.getBoundingClientRect().width : 0;
            return { textInputCount: textInputs.length, titles, maxH, ddW, trigW };
        }'''
    )
    assert picker_info['textInputCount'] == 0
    assert picker_info['titles'] == [HOME]
    assert picker_info['maxH'] >= 128
    assert 80 <= picker_info['ddW'] < picker_info['trigW']
    _close_wowy_popover(page)

    # Pick 3 own players -> immediately paints WOWY skeletons when 2nd/3rd player picked, then settles to 8 rows
    _arm_skeleton_observer(page)
    _pick_wowy_options(page, ['#1 Lin', '#2 Wu', '#6 Tsai'])
    page.wait_for_function(
        '''() => document.querySelectorAll('#oo-wowy-card-overview tbody tr').length === 8''',
        timeout=20000,
    )
    wowy_pick_skel = _read_skeleton_observer(page)
    assert wowy_pick_skel['tab2'] is True
    assert page.locator('#oo-tab2-body .braves-clean-table').count() == 5
    assert page.locator('.oo-wowy-pairs-badge').count() == 0
    assert page.locator('#oo-wowy-card-overview tbody tr.oo-wowy-empty-row').count() >= 1

    # Verify 5-card desktop grid geometry (2x2 + full-width Basic), uppercase headers, uniform COMBINATION width,
    # chip jersey/name styling, and low-sample neutral NetRtg color
    grid_info = page.evaluate(
        '''() => {
            const ids = ['overview', 'ff', 'adv', 'key', 'basic'];
            const cards = ids.map((id) =>
                document.getElementById('oo-wowy-card-' + id).getBoundingClientRect()
            );
            const comboWidths = ids.map((id) =>
                document.querySelector('#oo-wowy-card-' + id + ' tbody tr:first-child td.oo-wowy-combo-cell').getBoundingClientRect().width
            );
            const overviewCols = [...document.querySelectorAll('#oo-wowy-card-overview thead th')].map((th) => th.innerText.trim());
            const ffGroups = [...document.querySelectorAll('#oo-wowy-card-ff thead th.braves-th-group')].map((th) => th.innerText.trim());
            const basicGroups = [...document.querySelectorAll('#oo-wowy-card-basic thead th.braves-th-group')].map((th) => th.innerText.trim());
            const basicSubs = [...document.querySelectorAll('#oo-wowy-card-basic thead th.braves-th-sub')].map((th) => th.innerText.trim());
            const jersey = document.querySelector('#oo-wowy-card-overview .oo-wowy-jersey');
            const name = document.querySelector('#oo-wowy-card-overview .oo-wowy-player-name');
            const firstRowTds = [...document.querySelectorAll('#oo-wowy-card-overview tbody tr:first-child td')];
            const netRtgTd = firstRowTds[5]; // COMBINATION, Min, POSS, ORtg, DRtg, NetRtg
            return {
                row1SameTop: Math.abs(cards[0].top - cards[1].top) <= 4 && cards[0].right <= cards[1].left + 2,
                row2SameTop: Math.abs(cards[2].top - cards[3].top) <= 4 && cards[2].right <= cards[3].left + 2,
                row2BelowRow1: cards[2].top >= Math.min(cards[0].bottom, cards[1].bottom) - 2,
                row3BelowRow2: cards[4].top >= Math.min(cards[2].bottom, cards[3].bottom) - 2,
                basicFullWidth: Math.abs(cards[4].left - cards[0].left) <= 4 && Math.abs(cards[4].right - cards[1].right) <= 4,
                comboWidths,
                overviewCols,
                ffGroups,
                basicGroups,
                basicSubs,
                jerseyText: jersey ? jersey.innerText.trim() : '',
                jerseyColor: jersey ? getComputedStyle(jersey).color : '',
                nameColor: name ? getComputedStyle(name).color : '',
                nameWeight: name ? getComputedStyle(name).fontWeight : '',
                netRtgColor: netRtgTd ? getComputedStyle(netRtgTd).color : '',
            };
        }'''
    )
    assert grid_info['row1SameTop'] is True
    assert grid_info['row2SameTop'] is True
    assert grid_info['row2BelowRow1'] is True
    assert grid_info['row3BelowRow2'] is True
    assert grid_info['basicFullWidth'] is True
    assert all(149 <= w <= 221 for w in grid_info['comboWidths']), grid_info['comboWidths']
    assert max(grid_info['comboWidths']) - min(grid_info['comboWidths']) <= 4, grid_info['comboWidths']
    assert grid_info['overviewCols'][-1] == 'PACE'
    assert grid_info['ffGroups'] == ['OFFENSE', 'DEFENSE']
    assert grid_info['basicGroups'] == ['OFFENSE', 'DEFENSE']
    assert grid_info['basicSubs'] == ['2PT%', '3PT%', 'Opp ST%', 'Opp BS%', 'Opp 2PT%', 'Opp 3PT%', 'ST%', 'BS%']
    assert grid_info['jerseyText'].startswith('#')
    assert grid_info['jerseyColor'] == 'rgb(100, 116, 139)'  # #64748b
    assert grid_info['nameColor'] == 'rgb(30, 41, 59)'  # #1e293b
    assert int(grid_info['nameWeight']) == 700
    assert grid_info['netRtgColor'] == 'rgb(100, 116, 139)'  # low-sample fixture -> neutral

    # Synchronized WOWY sorting (COMBINATION desc -> asc, 0:00 pinned bottom, Reset)
    page.locator('#oo-wowy-card-overview thead button.ts-sort-hit', has_text='COMBINATION').click()
    page.wait_for_function(
        '''() => (document.querySelector('#oo-tab2-body .oo-sort-bar')?.innerText || '').includes('Sorted by: Combination ↓')''',
        timeout=20000,
    )
    page.locator('#oo-wowy-card-ff thead button.ts-sort-hit', has_text='COMBINATION').click()
    page.wait_for_function(
        '''() => (document.querySelector('#oo-tab2-body .oo-sort-bar')?.innerText || '').includes('Sorted by: Combination ↑')''',
        timeout=20000,
    )
    wowy_sort_check = page.evaluate(
        '''() => {
            const rows = [...document.querySelectorAll('#oo-wowy-card-overview tbody tr')];
            const emptyFlags = rows.map((r) => r.classList.contains('oo-wowy-empty-row'));
            const firstEmpty = emptyFlags.indexOf(true);
            const nonEmptyAfterEmpty = firstEmpty >= 0 && emptyFlags.slice(firstEmpty).some((v) => !v);
            const orders = ['overview', 'ff', 'adv', 'key', 'basic'].map((id) =>
                [...document.querySelectorAll('#oo-wowy-card-' + id + ' tbody tr td:first-child')].map((td) => td.innerText.trim())
            );
            return { nonEmptyAfterEmpty, allSynced: orders.every((o) => JSON.stringify(o) === JSON.stringify(orders[0])) };
        }'''
    )
    assert wowy_sort_check['nonEmptyAfterEmpty'] is False
    assert wowy_sort_check['allSynced'] is True
    page.locator('#oo-tab2-body .oo-sort-bar button', has_text='Reset').click()
    page.wait_for_function(
        '''() => !document.querySelector('#oo-tab2-body .oo-sort-bar')''',
        timeout=20000,
    )

    # Select single Opponent -> hint hides, popover shows 2 side-by-side team columns at 1280px
    _select_mantine_option(page, '#oo-opponent', f'vs {AWAY}')
    page.wait_for_function(
        '''() => {
            const hint = document.getElementById('oo-wowy-hint');
            return hint && getComputedStyle(hint).display === 'none'
                && document.querySelectorAll('#oo-tab2-body .mantine-Skeleton-root').length === 0;
        }''',
        timeout=15000,
    )
    _open_wowy_popover(page)
    two_col_info = page.evaluate(
        '''() => {
            const cols = [...document.querySelectorAll('.oo-wowy-popover-dropdown .oo-wowy-group-col')];
            if (cols.length !== 2) return { count: cols.length };
            const r0 = cols[0].getBoundingClientRect();
            const r1 = cols[1].getBoundingClientRect();
            return {
                count: 2,
                sideBySide: Math.abs(r0.top - r1.top) <= 4 && r0.right <= r1.left + 2,
            };
        }'''
    )
    assert two_col_info['count'] == 2
    assert two_col_info['sideBySide'] is True

    # Pick 4th player (opponent #11 Chen) -> 16 rows + 5v5 overlaps badge + unchecked checkboxes disabled
    page.locator('.oo-wowy-popover-dropdown label').filter(has_text='#11 Chen').first.click()
    page.wait_for_function(
        '''() => document.querySelectorAll('#oo-wowy-card-overview tbody tr').length === 16''',
        timeout=20000,
    )
    assert page.locator('.oo-wowy-pairs-badge').is_visible() is True
    disabled_check = page.evaluate(
        '''() => {
            const inputs = [...document.querySelectorAll('.oo-wowy-popover-dropdown input[type="checkbox"]')];
            const checked = inputs.filter((i) => i.checked);
            const unchecked = inputs.filter((i) => !i.checked);
            return {
                checkedCount: checked.length,
                uncheckedCount: unchecked.length,
                allUncheckedDisabled: unchecked.length > 0 && unchecked.every((i) => i.disabled),
            };
        }'''
    )
    assert disabled_check['checkedCount'] == 4
    assert disabled_check['allUncheckedDisabled'] is True

    # Remove pill via × while popover is open -> popover stays open, selection drops to 3, unchecked re-enabled
    page.locator('#oo-wowy-trigger-pills .oo-wowy-pill').filter(has_text='#6 Tsai').locator('.oo-wowy-pill-remove').click()
    page.wait_for_function(
        '''() => document.querySelectorAll('#oo-wowy-card-overview tbody tr').length === 8''',
        timeout=20000,
    )
    assert page.locator('.oo-wowy-popover-dropdown').is_visible() is True
    _close_wowy_popover(page)

    # Clicking #oo-wowy-clear while popover is closed clears selection WITHOUT opening popover
    page.locator('#oo-wowy-clear').click()
    page.locator('#oo-tab2-body').get_by_text('Select 2 to 4 players.').wait_for(state='visible', timeout=20000)
    assert page.locator('.oo-wowy-popover-dropdown').is_visible() is False

    # Re-pick 2 own + 1 opp, then switch Opponent back to vs All Teams -> opp pruned, 4 rows remain
    _pick_wowy_options(page, ['#1 Lin', '#2 Wu', '#11 Chen'])
    page.wait_for_function(
        '''() => document.querySelectorAll('#oo-wowy-card-overview tbody tr').length === 8''',
        timeout=20000,
    )
    _select_mantine_option(page, '#oo-opponent', 'vs All Teams')
    page.wait_for_function(
        '''() => document.querySelectorAll('#oo-wowy-card-overview tbody tr').length === 4''',
        timeout=20000,
    )
    assert page.locator('.oo-wowy-pairs-badge').count() == 0
    assert page.locator('#oo-tab2-body [role="alert"]').count() == 0

    # At 375px: 5 WOWY cards stack to 1 column and COMBINATION caps at <= 155px; when viewport is narrower than two team columns,
    # the 2-team popover stacks to 1 column using the wider team column's width
    _select_mantine_option(page, '#oo-opponent', f'vs {AWAY}')
    page.wait_for_function(
        '''() => getComputedStyle(document.getElementById('oo-wowy-hint')).display === 'none' ''',
        timeout=15000,
    )
    page.set_viewport_size({'width': 375, 'height': 812})
    page.wait_for_timeout(300)
    narrow_stack = page.evaluate(
        '''() => {
            const c0 = document.getElementById('oo-wowy-card-overview').getBoundingClientRect();
            const c1 = document.getElementById('oo-wowy-card-ff').getBoundingClientRect();
            const comboW = document.querySelector('#oo-wowy-card-basic tbody tr:first-child td.oo-wowy-combo-cell').getBoundingClientRect().width;
            return { stacked: c1.top >= c0.bottom - 2, comboW };
        }'''
    )
    assert narrow_stack['stacked'] is True
    assert narrow_stack['comboW'] <= 156, narrow_stack['comboW']
    # Narrow below two-column combined width -> collapses to 1 stacked column
    page.set_viewport_size({'width': 220, 'height': 812})
    page.wait_for_timeout(200)
    _open_wowy_popover(page)
    narrow_popover = page.evaluate(
        '''() => {
            const cols = [...document.querySelectorAll('.oo-wowy-popover-dropdown .oo-wowy-group-col')];
            const dd = document.querySelector('.oo-wowy-popover-dropdown');
            if (cols.length !== 2 || !dd) return { stacked: false, fits: false };
            const r0 = cols[0].getBoundingClientRect();
            const r1 = cols[1].getBoundingClientRect();
            return {
                stacked: r1.top >= r0.bottom - 2,
                fits: dd.getBoundingClientRect().width <= window.innerWidth - 16,
            };
        }'''
    )
    assert narrow_popover['stacked'] is True
    assert narrow_popover['fits'] is True
    _close_wowy_popover(page)

    # Filter responsiveness check: Site, Team, Opponent, League each paint skeletons, keep dropdowns enabled, and settle
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.locator('#oo-tabs [role="tab"]').filter(has_text='Roster On/Off').click()
    _wait_tab1_ready(page)

    _arm_skeleton_observer(page)
    page.locator('#oo-site label').filter(has_text='Home').click()
    page.wait_for_function(
        '''() => Boolean(window.__ooSkelState && window.__ooSkelState.tab1)
            && document.querySelectorAll('#oo-tab1-body .mantine-Skeleton-root').length === 0''',
        timeout=20000,
    )
    skel_site = _read_skeleton_observer(page)
    assert skel_site['tab1'] is True and skel_site['tab2'] is True and skel_site['controlsEnabled'] is True

    _arm_skeleton_observer(page)
    _select_mantine_option(page, '#oo-team', AWAY)
    page.wait_for_function(
        '''(away) => Boolean(window.__ooSkelState && window.__ooSkelState.tab1)
            && document.querySelectorAll('#oo-tab1-body .mantine-Skeleton-root').length === 0
            && document.getElementById('oo-team')?.value === away''',
        arg=AWAY,
        timeout=20000,
    )
    skel_team = _read_skeleton_observer(page)
    assert skel_team['tab1'] is True and skel_team['tab2'] is True and skel_team['controlsEnabled'] is True
    assert page.locator('#oo-team').input_value() == AWAY

    _arm_skeleton_observer(page)
    _select_mantine_option(page, '#oo-opponent', f'vs {HOME}')
    page.wait_for_function(
        '''() => Boolean(window.__ooSkelState && window.__ooSkelState.tab1)
            && document.querySelectorAll('#oo-tab1-body .mantine-Skeleton-root').length === 0''',
        timeout=20000,
    )
    skel_opp = _read_skeleton_observer(page)
    assert skel_opp['tab1'] is True and skel_opp['tab2'] is True and skel_opp['controlsEnabled'] is True

    _arm_skeleton_observer(page)
    page.locator('#oo-league label').filter(has_text='EASL').click()
    page.wait_for_function(
        '''() => Boolean(window.__ooSkelState && window.__ooSkelState.tab1)
            && document.querySelectorAll('#oo-tab1-body .mantine-Skeleton-root').length === 0''',
        timeout=20000,
    )
    skel_league = _read_skeleton_observer(page)
    assert skel_league['tab1'] is True and skel_league['tab2'] is True and skel_league['controlsEnabled'] is True
    assert page.locator('#oo-tab1-body [role="alert"]').count() == 0
    assert page_errors == []


def test_on_off_auth_gate_member_denied_and_anonymous_redirect(context, page, e2e_server):
    member_email = 'member-on-off@example.com'
    page.set_viewport_size({'width': 1280, 'height': 900})

    # Admin sees On/Off in navbar and can load /on-off
    page.goto(e2e_server + '/on-off', wait_until='domcontentloaded')
    _wait_tab1_ready(page)
    assert page.locator('.app-page-link.app-section-on-off').get_attribute('aria-current') == 'page'

    page.goto(e2e_server + '/admin', wait_until='domcontentloaded')
    page.locator('#admin-email').wait_for(state='visible', timeout=15000)
    page.locator('#admin-email').fill(member_email)
    page.locator('#admin-add').click()
    page.wait_for_function(
        f"() => (document.getElementById('admin-roster')?.innerText || '').includes('{member_email}')",
        timeout=10000,
    )

    context.clear_cookies()
    token = sign_session(
        {'email': member_email, 'role': 'member', 'issued_at': int(time.time())},
        E2E_SESSION_SECRET,
    )
    context.add_cookies([{
        'name': COOKIE_NAME,
        'value': token,
        'url': e2e_server,
        'httpOnly': True,
        'sameSite': 'Lax',
    }])

    # Member sees no On/Off link in navbar on Home
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    page.locator('#app-page-nav').wait_for(state='visible', timeout=15000)
    assert page.locator('.app-page-link.app-section-on-off').count() == 0

    # Member navigating directly to /on-off gets access-denied view and no On/Off UI
    page.goto(e2e_server + '/on-off', wait_until='domcontentloaded')
    body = page.locator('.app-main-content')
    body.wait_for(state='visible', timeout=15000)
    page.get_by_text("You don't have access to this page.", exact=False).wait_for(state='visible', timeout=15000)
    assert page.locator('.app-page-link.app-section-on-off').count() == 0
    assert page.locator('#oo-tabs').count() == 0
    assert page.locator('#oo-tab1-body').count() == 0

    # Forged POST /_dash-update-component targeting oo-* callbacks fails closed with zero data
    forged = page.evaluate(
        """async () => {
            const resp = await fetch('/_dash-update-component', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    output: 'oo-chrome-candidate.data',
                    outputs: {id: 'oo-chrome-candidate', property: 'data'},
                    inputs: [{id: 'oo-intent', property: 'data', value: {nonce: 1}}],
                    changedPropIds: ['oo-intent.data'],
                    state: [
                        {id: 'oo-league', property: 'value', value: 'PLG'},
                        {id: 'oo-season', property: 'value', value: null},
                        {id: 'oo-game-type', property: 'value', value: null},
                        {id: 'oo-team', property: 'value', value: null},
                        {id: 'oo-opponent', property: 'value', value: 'all'},
                        {id: 'oo-stadium', property: 'value', value: 'all'},
                        {id: 'oo-site', property: 'value', value: 'all'},
                        {id: 'oo-applied', property: 'data', value: null}
                    ]
                })
            });
            return {status: resp.status, body: await resp.json()};
        }"""
    )
    assert forged['status'] == 200
    cand = forged['body']['response']['oo-chrome-candidate']['data']
    assert cand['scope_candidate']['scope_store']['meta']['status'] == 'error'
    assert cand['scope_candidate']['scope_store']['meta']['message'] == "You don't have access to this page."
    assert cand['scope_candidate']['scope_store']['players_own'] == []

    # Unauthenticated visit redirects to /login?next=%2Fon-off
    context.clear_cookies()
    page.goto(e2e_server + '/on-off', wait_until='domcontentloaded')
    page.wait_for_url('**/login?next=%2Fon-off', timeout=10000)


def test_on_off_warm_tab_revisit_zero_requests_and_admin_refresh(page, e2e_server):
    page_errors = _attach_error_listeners(page)
    page.set_viewport_size({'width': 1280, 'height': 900})

    pending_dash = {}
    last_dash_activity = [time.monotonic()]

    def _is_dash_cb(req):
        return '/_dash-update-component' in req.url

    def _track_req(req):
        if _is_dash_cb(req):
            pending_dash[id(req)] = req.post_data or req.url
            last_dash_activity[0] = time.monotonic()

    def _track_done(req):
        if _is_dash_cb(req):
            pending_dash.pop(id(req), None)
            last_dash_activity[0] = time.monotonic()

    def _wait_dash_settled(quiet_ms=500, timeout_s=15.0):
        deadline = time.monotonic() + timeout_s
        quiet_s = quiet_ms / 1000.0
        while time.monotonic() < deadline:
            if not pending_dash and (time.monotonic() - last_dash_activity[0]) >= quiet_s:
                return
            page.wait_for_timeout(50)
        raise AssertionError(
            f'Timed out waiting for Dash callbacks to settle: pending={list(pending_dash.values())}'
        )

    page.on('request', _track_req)
    page.on('requestfinished', _track_done)
    page.on('requestfailed', _track_done)
    try:
        page.goto(e2e_server + '/on-off', wait_until='domcontentloaded')
        _wait_tab1_ready(page)
        page.wait_for_function(
            """() => {
                const t = (document.getElementById('oo-stamp')?.innerText || '').trim();
                return t.startsWith('Last Update:') && t !== 'Last Update: —';
            }""",
            timeout=15000,
        )
        page.wait_for_load_state('load')
        _wait_dash_settled()

        # Latest season (2026-27) shows admin Refresh button
        assert page.locator('#oo-admin-refresh').is_visible() is True

        # Warm Tab 2 once with explicit response + settlement synchronization
        with page.expect_response(
            lambda r: (
                '/_dash-update-component' in r.url
                and r.request.method == 'POST'
                and 'oo-tab2-version' in (r.request.post_data or '')
                and r.status == 200
            ),
            timeout=15000,
        ):
            page.locator('#oo-tabs [role="tab"]').filter(has_text='WOWY').click()
        page.locator('#oo-tab2-body').get_by_text('Select 2 to 4 players.').wait_for(state='visible', timeout=15000)
        _wait_dash_settled()

        # Warm revisits with unchanged filters fire zero /_dash-update-component requests
        dash_requests = []

        def _on_request(req):
            if '/_dash-update-component' in req.url:
                dash_requests.append(req.post_data or '')

        page.on('request', _on_request)
        try:
            page.locator('#oo-tabs [role="tab"]').filter(has_text='Roster On/Off').click()
            page.wait_for_function(
                """() => {
                    const tab = document.querySelector('#oo-tabs [role="tab"][aria-selected="true"]');
                    return (
                        Boolean(tab)
                        && (tab.innerText || '').includes('Roster On/Off')
                        && document.querySelectorAll('#oo-tab1-body .braves-clean-table').length === 9
                    );
                }""",
                timeout=10000,
            )
            page.wait_for_timeout(200)

            page.locator('#oo-tabs [role="tab"]').filter(has_text='WOWY').click()
            page.wait_for_function(
                """() => {
                    const tab = document.querySelector('#oo-tabs [role="tab"][aria-selected="true"]');
                    const body = document.getElementById('oo-tab2-body');
                    return (
                        Boolean(tab)
                        && (tab.innerText || '').includes('WOWY')
                        && Boolean(body)
                        && (body.innerText || '').includes('Select 2 to 4 players.')
                    );
                }""",
                timeout=10000,
            )
            page.wait_for_timeout(200)

            page.locator('#oo-tabs [role="tab"]').filter(has_text='Roster On/Off').click()
            page.wait_for_function(
                """() => {
                    const tab = document.querySelector('#oo-tabs [role="tab"][aria-selected="true"]');
                    return (
                        Boolean(tab)
                        && (tab.innerText || '').includes('Roster On/Off')
                        && document.querySelectorAll('#oo-tab1-body .braves-clean-table').length === 9
                    );
                }""",
                timeout=10000,
            )
            page.wait_for_timeout(200)
        finally:
            page.remove_listener('request', _on_request)

        assert dash_requests == []

        # Clicking admin Refresh triggers skeleton repaint + reload and settles cleanly
        _arm_skeleton_observer(page)
        with page.expect_response(
            lambda r: (
                '/_dash-update-component' in r.url
                and r.request.method == 'POST'
                and 'oo-refresh-seq' in (r.request.post_data or '')
                and r.status == 200
            ),
            timeout=20000,
        ):
            page.locator('#oo-admin-refresh').click()
        page.wait_for_function(
            '''() => Boolean(window.__ooSkelState && window.__ooSkelState.tab1)
                && document.querySelectorAll('#oo-tab1-body .mantine-Skeleton-root').length === 0
                && document.querySelectorAll('#oo-tab1-body .braves-clean-table').length === 9''',
            timeout=20000,
        )
        skel_refresh = _read_skeleton_observer(page)
        assert skel_refresh['tab1'] is True and skel_refresh['tab2'] is True
        _wait_dash_settled()
        assert page.locator('#oo-tab1-body .braves-card-wrapper').count() == 9
        assert page_errors == []
    finally:
        page.remove_listener('request', _track_req)
        page.remove_listener('requestfinished', _track_done)
        page.remove_listener('requestfailed', _track_done)
