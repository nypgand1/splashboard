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
            '''() => document.querySelectorAll('#oo-tab1-body .braves-clean-table').length === 7''',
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


def _pick_multiselect_option(page, option_text):
    ms = page.locator('#oo-wowy-players')
    ms.click()
    option = page.locator('[role="option"]').filter(has_text=option_text).first
    option.wait_for(state='visible', timeout=10000)
    option.click()
    # Close dropdown cleanly if still open
    page.keyboard.press('Escape')


def test_on_off_desktop_and_mobile_layout_sort_played_in_and_zero_refetch(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/on-off', wait_until='domcontentloaded')
    _wait_tab1_ready(page)

    # Auto-selected default team (Taipei Fubon Braves), no All Teams
    team_val = page.locator('#oo-team').input_value()
    assert team_val == HOME

    # 7 Tab 1 cards in exact order + tooltip on player span
    info = page.evaluate(
        '''() => {
            const titles = [...document.querySelectorAll('#oo-tab1-body .braves-card-wrapper > p')]
                .map((p) => p.innerText.trim().toLowerCase());
            const firstSpan = document.querySelector('#oo-card-overview tbody td:first-child span[title]');
            return {
                titles,
                tooltip: firstSpan ? firstSpan.getAttribute('title') : '',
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
    ]
    assert 'On:' in info['tooltip'] and 'Off:' in info['tooltip']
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

    # Check #1 Lin Off Min before Played-In toggle (Game 1: 6:00 Off + Game 2: 12:00 Off = 18:00)
    def _lin_off_min():
        return page.evaluate(
            '''() => {
                const rows = [...document.querySelectorAll('#oo-card-overview tbody tr')];
                for (const tr of rows) {
                    const cells = [...tr.querySelectorAll('td')].map((td) => td.innerText.trim());
                    if (cells[0] && cells[0].includes('Lin')) return cells[2];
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
                if (cells[0] && cells[0].includes('Lin')) return cells[2] === '6:00';
            }
            return false;
        }''',
        timeout=10000,
    )
    # Toggle back off
    page.locator('#oo-played-in').click()
    page.wait_for_function(
        '''() => {
            const rows = [...document.querySelectorAll('#oo-card-overview tbody tr')];
            for (const tr of rows) {
                const cells = [...tr.querySelectorAll('td')].map((td) => td.innerText.trim());
                if (cells[0] && cells[0].includes('Lin')) return cells[2] === '18:00';
            }
            return false;
        }''',
        timeout=10000,
    )

    # Click Card 7 (Key Stats — Defense) Player sort button -> synced across all 7 cards + sort bar visible
    page.locator('#oo-card-key_def thead button.ts-sort-hit', has_text='PLAYER').click()
    page.locator('.oo-sort-bar').wait_for(state='visible', timeout=10000)
    sort_state = page.evaluate(
        '''() => {
            const bar = document.querySelector('.oo-sort-bar')?.innerText.trim() || '';
            const cardOrders = [...document.querySelectorAll('#oo-tab1-body .braves-card-wrapper')].map((card) =>
                [...card.querySelectorAll('tbody tr td:first-child')].map((td) => td.innerText.trim())
            );
            return { bar, cardOrders };
        }'''
    )
    assert 'Sorted by: Key Stats — Defense · Player' in sort_state['bar']
    assert len(sort_state['cardOrders']) == 7
    assert all(order == sort_state['cardOrders'][0] for order in sort_state['cardOrders'])
    assert sort_state['cardOrders'][0][0].startswith('#1 Lin')

    # Click Reset -> sort bar gone, default On Min desc restored (#1 Lin last with 6:00)
    page.locator('.oo-sort-bar button', has_text='Reset').click()
    page.wait_for_function(
        '''() => !document.querySelector('.oo-sort-bar')''',
        timeout=10000,
    )
    default_last = page.evaluate(
        '''() => {
            const rows = [...document.querySelectorAll('#oo-card-overview tbody tr td:first-child')]
                .map((td) => td.innerText.trim());
            return rows[rows.length - 1];
        }'''
    )
    assert default_last.startswith('#1 Lin')

    # Confirm zero scope reloads during Played-In toggle, sort, and reset
    assert page.locator('#oo-stamp').inner_text().strip() == initial_stamp
    assert not any('oo-scope-store' in out or 'oo-stamp' in out for out in dash_outputs)

    # Mobile 375px layout checks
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
            const stickyBefore = document.querySelector('#oo-card-overview tbody td:first-child').getBoundingClientRect().left;
            const secondBefore = document.querySelector('#oo-card-overview tbody td:nth-child(2)').getBoundingClientRect().left;
            scroller.scrollLeft = 180;
            const stickyAfter = document.querySelector('#oo-card-overview tbody td:first-child').getBoundingClientRect().left;
            const secondAfter = document.querySelector('#oo-card-overview tbody td:nth-child(2)').getBoundingClientRect().left;
            return {
                overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 4,
                tabsSameRow: Math.abs(r0.top - r1.top) <= 2 && r0.right <= r1.left + 2,
                seasonFz,
                teamFz,
                stickyKept: Math.abs(stickyAfter - stickyBefore) <= 2,
                scrolled: secondAfter < secondBefore - 40,
            };
        }'''
    )
    assert mobile['overflow'] is False
    assert mobile['tabsSameRow'] is True
    assert mobile['seasonFz'] >= 16
    assert mobile['teamFz'] >= 16
    assert mobile['stickyKept'] is True
    assert mobile['scrolled'] is True

    # Switch to Tab 2 at 375px and verify MultiSelect inputField font-size >= 16px
    page.locator('#oo-tabs [role="tab"]').filter(has_text='Combinations (WOWY)').click()
    page.locator('#oo-wowy-players').wait_for(state='visible', timeout=10000)
    ms_fz = page.evaluate(
        '''() => {
            const el = document.querySelector('.mantine-MultiSelect-inputField')
                || document.getElementById('oo-wowy-players');
            return parseFloat(getComputedStyle(el).fontSize);
        }'''
    )
    assert ms_fz >= 16


def test_on_off_wowy_fives_pairs_and_opponent_pruning(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/on-off', wait_until='domcontentloaded')
    _wait_tab1_ready(page)

    page.locator('#oo-tabs [role="tab"]').filter(has_text='Combinations (WOWY)').click()
    page.locator('#oo-tab2-body').get_by_text('Select 2 to 4 players.').wait_for(state='visible', timeout=10000)
    assert page.locator('#oo-wowy-hint').is_visible() is True

    # Pick 3 own players -> 8 rows across 4 cards (fives, no 5v5 overlaps badge)
    _pick_multiselect_option(page, '#1 Lin')
    _pick_multiselect_option(page, '#2 Wu')
    _pick_multiselect_option(page, '#6 Tsai')
    page.wait_for_function(
        '''() => document.querySelectorAll('#oo-wowy-card-overview tbody tr').length === 8''',
        timeout=10000,
    )
    assert page.locator('#oo-tab2-body .braves-clean-table').count() == 4
    assert page.locator('.oo-wowy-pairs-badge').count() == 0
    assert page.locator('#oo-wowy-card-overview tbody tr.oo-wowy-empty-row').count() >= 1

    # Select single Opponent -> hint hides, pick 1 opponent player -> 16 rows + 5v5 overlaps badge
    _select_mantine_option(page, '#oo-opponent', f'vs {AWAY}')
    page.wait_for_function(
        '''() => {
            const hint = document.getElementById('oo-wowy-hint');
            return hint && getComputedStyle(hint).display === 'none';
        }''',
        timeout=15000,
    )
    _pick_multiselect_option(page, '#11 Chen')
    page.wait_for_function(
        '''() => document.querySelectorAll('#oo-wowy-card-overview tbody tr').length === 16''',
        timeout=10000,
    )
    assert page.locator('.oo-wowy-pairs-badge').is_visible() is True

    # Switch Opponent back to vs All Teams -> opponent player pruned, 8 rows restored cleanly
    _select_mantine_option(page, '#oo-opponent', 'vs All Teams')
    page.wait_for_function(
        '''() => document.querySelectorAll('#oo-wowy-card-overview tbody tr').length === 8''',
        timeout=15000,
    )
    assert page.locator('.oo-wowy-pairs-badge').count() == 0
    assert page.locator('#oo-tab2-body [role="alert"]').count() == 0


def test_on_off_auth_gate_member_allowed_and_anonymous_redirect(context, page, e2e_server):
    member_email = 'member-on-off@example.com'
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

    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/on-off', wait_until='domcontentloaded')
    _wait_tab1_ready(page)
    assert page.locator('.app-page-link.app-section-on-off').get_attribute('aria-current') == 'page'

    # Unauthenticated visit redirects to /login?next=%2Fon-off
    context.clear_cookies()
    page.goto(e2e_server + '/on-off', wait_until='domcontentloaded')
    page.wait_for_url('**/login?next=%2Fon-off', timeout=10000)
