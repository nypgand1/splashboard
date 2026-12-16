import base64
import json
import time

from tests.e2e.fixtures import (
    AWAY,
    CANCELLED_ID,
    FINISHED_2_ID,
    FINISHED_ID,
    HOME,
    LIVE_ID,
    PENDING_ID,
    PENDING_LIVE_ID,
    PENDING_UNMOVED_ID,
    UPCOMING_ID,
)


def _wait(page, selector, timeout=30000):
    page.wait_for_selector(selector, timeout=timeout)


def _reveal_loading(page, wrap_id):
    page.evaluate(
        """(wrapId) => {
            const wrap = document.getElementById(wrapId);
            if (!wrap) return;
            wrap.style.display = 'block';
            wrap.style.visibility = 'visible';
            wrap.querySelectorAll('*').forEach((el) => {
                el.style.visibility = 'visible';
            });
        }""",
        wrap_id,
    )


def _click_show(page, label):
    page.locator('#home-show').get_by_text(label, exact=True).click()
    time.sleep(0.4)


def _season_label(page):
    return page.locator('#home-season').evaluate(
        """el => {
            if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
                return el.value;
            }
            return (el.innerText || el.textContent || '').trim();
        }"""
    )


def _season_is_not_editable(page):
    return page.locator('#home-season').evaluate(
        """el => {
            const field = (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement)
                ? el
                : el.querySelector('input, textarea');
            if (!field || field.type === 'hidden') return true;
            return Boolean(field.readOnly || field.disabled);
        }"""
    )


def test_home_schedule_filters_and_links(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    _wait(page, '.home-schedule-list')
    _wait(page, '#home-last-update')
    _wait(page, '#home-show')

    assert page.locator('.ag-root').count() == 0
    assert page.locator('.game-info-banner').count() == 0
    listed = page.locator('.home-schedule-list').inner_text()
    assert AWAY in listed
    assert HOME in listed
    assert 'IN_PROGRESS' in listed
    update = page.locator('#home-last-update')
    assert 'Last Update:' in update.inner_text()
    assert update.bounding_box()['y'] < page.locator('#home-show').bounding_box()['y']

    type_wrap = page.locator('#home-game-type-wrap')
    assert type_wrap.count() == 1
    assert type_wrap.evaluate('el => getComputedStyle(el).display') != 'none'
    type_text = page.locator('#home-game-type').inner_text()
    assert 'Regular' in type_text
    assert 'Playoff' in type_text

    assert page.locator('#home-show').inner_text().find('Upcoming') != -1
    hrefs = page.eval_on_selector_all(
        'a.home-schedule-row-clickable',
        'els => els.map(a => a.getAttribute("href"))',
    )
    assert f'/game/plg/{LIVE_ID}' in hrefs
    assert f'/game/plg/{FINISHED_ID}' not in hrefs

    list_text = page.locator('.home-schedule-list').inner_text()
    assert '2026-03-01' in list_text
    assert '19:00' in list_text
    assert 'T19:' not in list_text
    assert 'T17:' not in list_text

    _click_show(page, 'All')
    hrefs = page.eval_on_selector_all(
        'a.home-schedule-row-clickable',
        'els => els.map(a => a.getAttribute("href"))',
    )
    assert f'/game/plg/{FINISHED_ID}' in hrefs
    assert f'/game/plg/{LIVE_ID}' in hrefs
    static_hrefs = page.eval_on_selector_all(
        '.home-schedule-row-static',
        'els => els.map(el => el.getAttribute("href"))',
    )
    assert page.locator(f'a[href="/game/plg/{CANCELLED_ID}"]').count() == 0
    assert page.locator(f'a[href="/game/plg/{UPCOMING_ID}"]').count() == 0
    assert page.locator('.home-schedule-row-static').count() >= 1
    assert all(h in (None, '') for h in static_hrefs)

    path0 = page.url
    page.locator('.home-schedule-row-static').first.click()
    time.sleep(0.3)
    assert page.url == path0

    page.locator(f'a[href="/game/plg/{FINISHED_ID}"]').first.click()
    page.wait_for_url(f'**/game/plg/{FINISHED_ID}', timeout=15000)


def test_home_easl_finished_row_links_to_its_game(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    _wait(page, '#home-league')
    _wait(page, '#home-season')
    assert _season_label(page) == '2026-27'
    assert _season_is_not_editable(page) is True
    assert 'PLG' in page.locator('#home-league').inner_text()

    page.locator('#home-league').get_by_text('EASL', exact=True).click()
    page.wait_for_function(
        "() => document.body.innerText.includes('TBD')",
        timeout=10000,
    )
    draft_hrefs = page.eval_on_selector_all(
        'a',
        'els => els.map((el) => el.getAttribute("href") || "")',
    )
    assert all('easl-draft' not in href for href in draft_hrefs)

    _click_show(page, 'All')
    page.wait_for_function(
        "() => document.body.innerText.includes('Utsunomiya Brex')",
        timeout=10000,
    )
    hrefs = page.eval_on_selector_all(
        'a',
        'els => els.map((el) => el.getAttribute("href") || "")',
    )
    assert '/game/easl/easl-final' in hrefs
    assert all('easl-draft' not in href for href in hrefs)
    assert '90 : 81' in page.locator('.home-schedule-list').inner_text() or \
        '90' in page.locator('.home-schedule-list').inner_text()


def test_home_team_filter_sits_by_season_and_results_label(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    _wait(page, '#home-team')
    _wait(page, '#home-show')
    assert 'Results' in page.locator('#home-show').inner_text()
    assert 'Finished' not in page.locator('#home-show').inner_text()
    assert page.locator('#home-team').input_value() == 'All Teams'
    season_box = page.locator('#home-season').bounding_box()
    team_box = page.locator('#home-team-wrap').bounding_box()
    type_box = page.locator('#home-game-type-wrap').bounding_box()
    assert season_box['x'] + season_box['width'] <= team_box['x'] + 1
    assert team_box['x'] + team_box['width'] <= type_box['x'] + 1
    widths = page.evaluate(
        '''() => {
            const wrap = document.querySelector('#home-team-wrap .select-sizer');
            const probes = [...wrap.querySelectorAll('.select-sizer-probe')];
            const longest = probes.reduce((best, probe) => (
                probe.getBoundingClientRect().width > best.getBoundingClientRect().width
                    ? probe : best
            ));
            const select = wrap.querySelector('.select-sizer-control');
            return {
                probe: longest.getBoundingClientRect().width,
                select: select.getBoundingClientRect().width,
            };
        }'''
    )
    assert abs(widths['select'] - widths['probe']) <= 2
    page.locator('#home-team').click()
    page.get_by_role('option', name='Taipei Fubon Braves', exact=True).click()
    page.wait_for_function(
        "() => document.querySelector('#home-team')?.value === 'Taipei Fubon Braves'",
        timeout=10000,
    )
    clipped = page.evaluate(
        '''() => {
            const host = document.querySelector('#home-team');
            const input = host instanceof HTMLInputElement ? host : host.querySelector('input');
            return input.scrollWidth > input.clientWidth + 1;
        }'''
    )
    assert clipped is False
    assert HOME in page.locator('.home-schedule-list').inner_text()


def test_home_interval_keeps_the_show_filter(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    _wait(page, '#home-show')
    _click_show(page, 'All')
    page.wait_for_function(
        '''() => [...document.querySelectorAll('a.home-schedule-row-clickable')]
            .some((el) => (el.getAttribute('href') || '').includes('/game/plg/fin-regular'))''',
        timeout=10000,
    )
    page.evaluate(
        '''() => {
            window.__homeGen = 0;
            const host = document.getElementById('home-game-list');
            new MutationObserver(() => { window.__homeGen += 1; })
                .observe(host, {childList: true, subtree: true});
        }'''
    )
    page.evaluate(
        '''() => window.dash_clientside.set_props('home-interval', {n_intervals: 2})'''
    )
    page.wait_for_function('() => window.__homeGen > 0', timeout=10000)
    hrefs = page.eval_on_selector_all(
        'a.home-schedule-row-clickable',
        'els => els.map(a => a.getAttribute("href"))',
    )
    assert f'/game/plg/{FINISHED_ID}' in hrefs
    selected = page.locator('#home-show label, #home-show button').filter(has_text='All')
    assert selected.count() >= 1


def _long_team_name_geom(page):
    return page.evaluate(
        '''() => {
            const wide = [...document.querySelectorAll('.team-name-wide')]
                .find((el) => (el.textContent || '').trim() === 'Hong Kong Eastern');
            const narrow = wide && wide.parentElement
                ? wide.parentElement.querySelector('.team-name-narrow')
                : null;
            const ws = wide ? getComputedStyle(wide) : null;
            const ns = narrow ? getComputedStyle(narrow) : null;
            const box = wide ? wide.getBoundingClientRect() : null;
            return {
                found: !!(wide && narrow),
                wideDisplay: ws && ws.display,
                wideVisibility: ws && ws.visibility,
                widePosition: ws && ws.position,
                wideW: box ? box.width : null,
                wideH: box ? box.height : null,
                wideOverflow: ws && ws.overflow,
                narrowDisplay: ns && ns.display,
                narrowText: narrow ? narrow.innerText : '',
            };
        }'''
    )


def test_long_team_name_hides_the_wide_line_on_phone(page, e2e_server):
    page.set_viewport_size({'width': 375, 'height': 812})
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    _wait(page, '#home-league')
    page.locator('#home-league').get_by_text('EASL', exact=True).click()
    page.wait_for_function(
        "() => document.body.innerText.includes('TBD')",
        timeout=10000,
    )
    _click_show(page, 'All')
    page.wait_for_function(
        '''() => [...document.querySelectorAll('.team-name-narrow')]
            .some((el) => {
                const text = el.innerText || '';
                return text.includes('Hong Kong') && text.includes('Eastern');
            })''',
        timeout=10000,
    )
    phone = _long_team_name_geom(page)
    assert phone['found'] is True
    assert phone['wideDisplay'] == 'none'
    assert phone['wideVisibility'] == 'hidden'
    assert phone['widePosition'] == 'absolute'
    assert phone['wideW'] == 0
    assert phone['wideH'] == 0
    assert phone['wideOverflow'] == 'hidden'
    assert phone['narrowDisplay'] == 'flex'
    narrow_lines = [line.strip() for line in phone['narrowText'].splitlines() if line.strip()]
    assert narrow_lines == ['Hong Kong', 'Eastern']
    row = page.locator('.home-schedule-row').filter(has_text='Eastern')
    assert 'Hong Kong Eastern' not in row.inner_text()
    overflow = page.evaluate(
        'document.documentElement.scrollWidth > document.documentElement.clientWidth + 4'
    )
    assert overflow is False

    page.set_viewport_size({'width': 1280, 'height': 900})
    page.wait_for_function(
        '''() => {
            const wide = [...document.querySelectorAll('.team-name-wide')]
                .find((el) => (el.textContent || '').trim() === 'Hong Kong Eastern');
            return !!(wide && getComputedStyle(wide).display !== 'none'
                && wide.getBoundingClientRect().width > 0);
        }''',
        timeout=10000,
    )
    desktop = _long_team_name_geom(page)
    assert desktop['found'] is True
    assert desktop['wideDisplay'] != 'none'
    assert desktop['wideVisibility'] == 'visible'
    assert desktop['widePosition'] != 'absolute'
    assert desktop['wideW'] > 0
    assert desktop['narrowDisplay'] == 'none'
    assert 'Hong Kong Eastern' in row.inner_text()


def test_home_viewports(page, e2e_server):
    page.set_viewport_size({'width': 375, 'height': 812})
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    _wait(page, '.home-schedule-list')
    _wait(page, '#home-last-update')
    box = page.locator('.home-schedule-list').bounding_box()
    assert box and box['width'] > 200
    _wait(page, '#home-season')
    phone_select = page.locator('#home-season').evaluate(
        'el => parseFloat(getComputedStyle(el).fontSize)'
    )
    phone_probe = page.locator('#home-team-wrap .select-sizer-probe').first.evaluate(
        'el => parseFloat(getComputedStyle(el).fontSize)'
    )
    assert phone_select == 16
    assert phone_probe == 16
    assert page.locator('.app-navbar-credit').inner_text() == 'Designed by Wei-Hao Lin'
    overflow = page.evaluate(
        'document.documentElement.scrollWidth > document.documentElement.clientWidth + 4'
    )
    assert page.locator('.ag-root').count() == 0
    assert page.locator('.game-info-banner').count() == 0
    assert overflow is False

    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    _wait(page, '#home-show')
    _wait(page, '#home-last-update')
    assert page.locator('.game-info-banner').count() == 0
    assert page.locator('#home-show').count() == 1
    _wait(page, '#home-season')
    desktop_select = page.locator('#home-season').evaluate(
        'el => parseFloat(getComputedStyle(el).fontSize)'
    )
    assert desktop_select == 12


def _nav_box(page):
    return page.evaluate(
        """() => {
            const brandGroup = document.querySelector('.app-navbar-brand');
            const brand = document.querySelector('.app-navbar-brand-link');
            const credit = document.querySelector('.app-navbar-credit');
            const link = document.querySelector('.app-page-link.app-section-schedule');
            const stats = document.querySelector('.app-page-link.app-section-team-stats');
            const onOff = document.querySelector('.app-page-link.app-section-on-off');
            const header = document.querySelector('.app-navbar');
            const nav = document.querySelector('.app-page-nav');
            const account = document.querySelector('.app-account-menu');
            const bgr = brandGroup.getBoundingClientRect();
            const br = brand.getBoundingClientRect();
            const cr = credit.getBoundingClientRect();
            const lr = link.getBoundingClientRect();
            const sr = stats ? stats.getBoundingClientRect() : null;
            const orr = onOff ? onOff.getBoundingClientRect() : null;
            const hr = header.getBoundingClientRect();
            const nr = nav.getBoundingClientRect();
            const ar = account.getBoundingClientRect();
            const headerStyle = getComputedStyle(header);
            const scheduleStyle = getComputedStyle(link);
            const statsStyle = stats ? getComputedStyle(stats) : null;
            const onOffStyle = onOff ? getComputedStyle(onOff) : null;
            const headerCenterY = hr.top + hr.height / 2;
            const navCenterY = nr.top + nr.height / 2;
            const accountCenterY = ar.top + ar.height / 2;
            const brandCenterY = bgr.top + bgr.height / 2;
            const rightPill = orr || sr;
            return {
                header: Math.round(hr.height),
                borderBottomW: headerStyle.borderBottomWidth,
                borderBottomColor: headerStyle.borderBottomColor,
                creditBelow: cr.top >= br.bottom - 1,
                creditLeft: Math.abs(cr.left - br.left),
                navCentered: Math.abs(navCenterY - headerCenterY) <= 2,
                accountCentered: Math.abs(accountCenterY - headerCenterY) <= 2,
                row1Aligned: Math.abs(brandCenterY - accountCenterY) <= 6,
                navBelowRow1: nr.top >= Math.max(bgr.bottom, ar.bottom) - 1,
                navInsideHeader: nr.left >= hr.left - 1 && nr.right <= hr.right + 1 && nr.bottom <= hr.bottom + 1,
                pillsNoOverlap: !!(sr && orr && lr.right <= sr.left + 1 && sr.right <= orr.left + 1),
                linkGap: Math.round(lr.left - bgr.right),
                pillGap: sr ? Math.round(sr.left - lr.right) : 0,
                accountGap: rightPill ? Math.round(ar.left - rightPill.right) : 0,
                scheduleSize: scheduleStyle.fontSize,
                scheduleWeight: scheduleStyle.fontWeight,
                scheduleColor: scheduleStyle.color,
                scheduleBg: scheduleStyle.backgroundColor,
                scheduleRadius: scheduleStyle.borderTopLeftRadius,
                statsSize: statsStyle ? statsStyle.fontSize : '',
                statsWeight: statsStyle ? statsStyle.fontWeight : '',
                statsColor: statsStyle ? statsStyle.color : '',
                statsBg: statsStyle ? statsStyle.backgroundColor : '',
                statsRadius: statsStyle ? statsStyle.borderTopLeftRadius : '',
                onOffSize: onOffStyle ? onOffStyle.fontSize : '',
            };
        }"""
    )


def test_page_nav_links_menu_and_current_section(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    page.wait_for_function(
        """() => document.querySelector('.app-page-link.app-section-schedule')?.getAttribute('data-current') === 'true'"""
    )
    schedule = page.locator('.app-page-link.app-section-schedule')
    stats = page.locator('.app-page-link.app-section-team-stats')
    on_off = page.locator('.app-page-link.app-section-on-off')
    assert schedule.inner_text() == 'Schedule'
    assert stats.inner_text() == 'Team Stats'
    assert on_off.inner_text() == 'On/Off'
    assert schedule.get_attribute('aria-current') == 'page'
    assert stats.get_attribute('aria-current') is None
    assert on_off.get_attribute('aria-current') is None
    assert page.locator('.app-navbar-menu-button').count() == 0
    box = _nav_box(page)
    assert box['header'] == 60
    assert box['borderBottomW'] == '1px'
    assert box['borderBottomColor'] == 'rgb(226, 232, 240)'
    assert box['creditBelow'] is True
    assert box['creditLeft'] < 2
    assert box['navCentered'] is True
    assert box['accountCentered'] is True
    assert 24 <= box['linkGap'] <= 32
    assert 4 <= box['pillGap'] <= 8
    assert box['scheduleSize'] == '14px'
    assert box['scheduleWeight'] == '700'
    assert box['scheduleColor'] == 'rgb(0, 119, 182)'
    assert box['scheduleBg'] == 'rgb(232, 244, 248)'
    assert box['scheduleRadius'] == '8px'
    assert box['statsSize'] == '14px'
    assert box['statsWeight'] == '600'
    assert box['statsColor'] == 'rgb(71, 85, 105)'
    assert box['statsBg'] in ('rgba(0, 0, 0, 0)', 'transparent')
    assert box['statsRadius'] == '8px'
    assert '|' not in page.locator('#app-page-nav').inner_text()
    stats.hover()
    page.wait_for_function(
        """() => {
            const el = document.querySelector('.app-page-link.app-section-team-stats');
            if (!el) return false;
            const s = getComputedStyle(el);
            return s.color === 'rgb(15, 23, 42)' && s.backgroundColor === 'rgb(241, 245, 249)';
        }""",
        timeout=5000,
    )
    hovered = stats.evaluate(
        'el => { const s = getComputedStyle(el); return [s.color, s.backgroundColor]; }'
    )
    assert hovered == ['rgb(15, 23, 42)', 'rgb(241, 245, 249)']
    schedule.hover()
    current_hover = schedule.evaluate(
        'el => { const s = getComputedStyle(el); return [s.color, s.backgroundColor]; }'
    )
    assert current_hover == ['rgb(0, 119, 182)', 'rgb(232, 244, 248)']

    stats.click()
    page.wait_for_url('**/team-stats', timeout=15000)
    page.wait_for_function(
        """() => document.querySelector('.app-page-link.app-section-team-stats')?.getAttribute('aria-current') === 'page'"""
    )
    assert schedule.get_attribute('aria-current') is None

    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    page.wait_for_function(
        """() => {
            const link = document.querySelector('.app-page-link.app-section-schedule');
            return link && link.getAttribute('data-current') === 'true' && !link.getAttribute('aria-current');
        }"""
    )
    assert page.locator('.app-page-link.app-section-team-stats').get_attribute('data-current') is None

    page.set_viewport_size({'width': 375, 'height': 700})
    assert schedule.is_visible() is True
    assert stats.is_visible() is True
    assert on_off.is_visible() is True
    narrow = _nav_box(page)
    assert narrow['header'] >= 76
    assert narrow['creditBelow'] is True
    assert narrow['row1Aligned'] is True
    assert narrow['navBelowRow1'] is True
    assert narrow['navInsideHeader'] is True
    assert narrow['pillsNoOverlap'] is True
    assert narrow['scheduleSize'] == '13px'
    assert narrow['statsSize'] == '13px'
    assert narrow['onOffSize'] == '13px'
    assert narrow['pillGap'] == 4

    on_off.click()
    page.wait_for_url('**/on-off', timeout=15000)
    page.wait_for_function(
        """() => document.querySelector('.app-page-link.app-section-on-off')?.getAttribute('aria-current') === 'page'"""
    )


def _select_tab(page, name):
    page.locator('[role="tab"]').filter(has_text=name).first.click()
    time.sleep(0.5)


_ROTATION_LANE_JS = '''() => {
    const gd = document.querySelector('#rotation-graph .js-plotly-plot');
    if (!gd || !gd.layout || !gd.layout.margin || !gd.layout.yaxis4) return null;
    const anns = gd.layout.annotations || [];
    const edgeKill = (ann) => !!(ann && ann.y === '3+ STOPS'
        && (ann.text === '3+ STOPS' || ann.text === 'STOPS')
        && typeof ann.xref === 'string' && ann.xref.indexOf('domain') !== -1);
    const rightKill = anns.filter((a) => edgeKill(a) && +a.x === 1);
    const leftKill = anns.filter((a) => edgeKill(a) && +a.x === 0);
    const ticks = []
        .concat((gd.layout.yaxis && gd.layout.yaxis.ticktext) || [])
        .concat((gd.layout.yaxis3 && gd.layout.yaxis3.ticktext) || []);
    const vals = []
        .concat((gd.layout.yaxis && gd.layout.yaxis.tickvals) || [])
        .concat((gd.layout.yaxis3 && gd.layout.yaxis3.tickvals) || []);
    const hoverLin = (gd.data || []).some((trace) => {
        const hover = trace && trace.hovertext;
        if (Array.isArray(hover)) return hover.some((item) => String(item).includes('#7 Lin'));
        return String(hover || '').includes('#7 Lin');
    });
    const joined = ticks.map((item) => String(item == null ? '' : item)).join('\\n');
    return {
        l: gd.layout.margin.l,
        r: gd.layout.margin.r,
        y4: gd.layout.yaxis4.visible !== false,
        rightKillCount: rightKill.length,
        rightKillShown: rightKill.length > 0 && rightKill.every((a) => a.visible !== false && a.text === '3+ STOPS'),
        leftKillCount: leftKill.length,
        leftKillText: leftKill.map((a) => a.text).join(','),
        jerseyTicks: ticks.filter((item) => item).every((item) => /^(● |  )?#\\d+$/.test(String(item))),
        keepsNames: joined.includes('Lin') && joined.includes('Chen'),
        valsHaveShirts: vals.some((item) => String(item).includes('#7 Lin'))
            && vals.some((item) => String(item).includes('#9 Chen')),
        hoverLin: hoverLin,
    };
}'''

_ROTATION_LANE_NARROW = '''() => {
    const lane = (__LANE__)();
    return !!(lane && lane.r === 24 && lane.l === 56 && lane.y4 === false
        && lane.rightKillCount > 0 && lane.rightKillShown === false
        && lane.leftKillCount > 0 && lane.leftKillText.split(',').every((text) => text === 'STOPS')
        && lane.jerseyTicks === true && lane.keepsNames === false
        && lane.valsHaveShirts === true && lane.hoverLin === true);
}'''.replace('__LANE__', _ROTATION_LANE_JS)

_ROTATION_LANE_WIDE = '''() => {
    const lane = (__LANE__)();
    return !!(lane && lane.r === 112 && lane.l === 112 && lane.y4 === true
        && lane.rightKillShown === true
        && lane.leftKillCount > 0 && lane.leftKillText.split(',').every((text) => text === '3+ STOPS')
        && lane.keepsNames === true && lane.hoverLin === true);
}'''.replace('__LANE__', _ROTATION_LANE_JS)


def _game_tab_strip(page):
    return page.evaluate(
        '''() => {
            const list = document.querySelector('.braves-clean-tabs [role="tablist"]')
                || document.querySelector('.braves-clean-tabs .mantine-Tabs-list');
            const tabs = [...document.querySelectorAll('.braves-clean-tabs [role="tab"]')]
                .filter((tab) => getComputedStyle(tab).display !== 'none');
            const listCs = getComputedStyle(list);
            const sample = tabs.find((tab) => (tab.innerText || '').includes('Play-By-Play')) || tabs[0];
            const cs = getComputedStyle(sample);
            const icon = sample.querySelector('[data-position="left"]');
            const iconCs = icon ? getComputedStyle(icon) : null;
            const tops = [...new Set(tabs.map((tab) => Math.round(tab.getBoundingClientRect().top)))];
            return {
                display: listCs.display,
                wrap: listCs.flexWrap,
                fontSize: cs.fontSize,
                padding: cs.padding,
                radius: cs.borderTopLeftRadius + '/' + cs.borderBottomLeftRadius,
                whiteSpace: cs.whiteSpace,
                iconGap: iconCs ? iconCs.marginInlineEnd : '',
                rows: tops.length,
                count: tabs.length,
                fits: sample.scrollWidth <= sample.clientWidth + 1,
                label: (sample.innerText || '').replace(/\\s+/g, ' ').trim(),
            };
        }'''
    )


def _rotation_dnp_place(page):
    place = page.evaluate(
        '''() => {
            const sw = document.getElementById('rotation-show-dnp');
            const wrap = document.getElementById('wrap-rotation');
            const live = document.getElementById('rotation-live');
            const run = document.querySelector('[id*="rotation-run"]');
            if (!sw || !wrap) return null;
            const sr = sw.getBoundingClientRect();
            const wr = wrap.getBoundingClientRect();
            const lr = live ? live.getBoundingClientRect() : null;
            const rr = run ? run.getBoundingClientRect() : null;
            const row = run && run.parentElement ? run.parentElement.getBoundingClientRect() : null;
            return {
                gap: wr.right - sr.right,
                liveDisplay: live ? getComputedStyle(live).display : '',
                liveLeft: lr ? lr.left : null,
                switchLeft: sr.left,
                runTop: rr ? rr.top : null,
                switchBottom: sr.bottom,
                rowWidth: row ? row.width : null,
                wrapWidth: wr.width,
            };
        }'''
    )
    assert place, 'rotation Show DNP is missing'
    assert place['gap'] < 24
    assert place['gap'] > -1
    return place


def _rotation_right_lane(page):
    lane = page.evaluate('(' + _ROTATION_LANE_JS + ')()')
    assert lane, 'rotation plot layout not ready'
    return lane


def test_game_tabs_and_rotation_paper(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    banner = page.locator('.game-info-banner').inner_text()
    assert HOME in banner
    assert 'FINISHED' in banner

    tabs = page.locator('[role="tab"]')
    labels = [tabs.nth(i).inner_text().strip() for i in range(tabs.count())]
    assert labels[:7] == [
        'Box Score', 'Rotation', 'Shot Chart', 'Lineup Stats', 'Matchups', 'Play-By-Play', 'Report',
    ]

    for name in ('Box Score', 'Lineup Stats', 'Play-By-Play', 'Rotation'):
        _select_tab(page, name)
        time.sleep(0.3)

    _reveal_loading(page, 'wrap-rotation')
    page.locator('#wrap-rotation .js-plotly-plot').wait_for(state='visible', timeout=20000)
    page.wait_for_timeout(1500)
    rot = page.evaluate(
        '''() => {
            const graph = document.querySelector('#rotation-graph')
                || document.querySelector('.js-plotly-plot');
            if (!graph) return {missing: true};
            const paper = graph.closest('.braves-card-wrapper, .mantine-Paper-root');
            const wrap = document.querySelector('#wrap-rotation');
            const rect = graph.getBoundingClientRect();
            const cs = paper ? getComputedStyle(paper) : {};
            const runs = [...document.querySelectorAll('#wrap-rotation button')].filter(
                (b) => (b.id || '').includes('rotation-run')
            );
            const gd = document.querySelector('#rotation-graph .js-plotly-plot');
            const ticks = (gd && gd.layout && gd.layout.xaxis3 && gd.layout.xaxis3.ticktext) || [];
            return {
                lastUpdate: !!(wrap && wrap.textContent.includes('Last Update')),
                hasPaper: !!paper,
                hasPeriod: !!document.querySelector('#rotation-period'),
                periodTicks: ticks.map((item) => String(item)),
                dragmode: gd && gd.layout ? gd.layout.dragmode : null,
                xFixed: !!(gd && gd.layout && gd.layout.xaxis && gd.layout.xaxis.fixedrange),
                hasDnp: !!(wrap && wrap.textContent.includes('Show DNP')),
                border: cs.borderTopWidth || '',
                graphW: Math.round(rect.width),
                graphH: Math.round(rect.height),
                vw: window.innerWidth,
                tableScroll: !!(graph.closest('.braves-table-scroll')),
                runsCount: runs.length,
                runsText: runs.map(b => b.textContent),
            };
        }'''
    )
    assert not rot.get('missing')
    assert rot['hasPaper'] is True
    assert rot['lastUpdate'] is True
    assert rot['hasPeriod'] is False
    assert '1Q' in rot['periodTicks']
    assert rot['dragmode'] is False
    assert rot['xFixed'] is True
    assert rot['hasDnp'] is True
    assert rot['tableScroll'] is False
    assert rot['runsCount'] >= 1
    assert any('10' in t and '2' in t for t in rot['runsText'])
    assert rot['graphW'] != 1220
    assert rot['graphW'] > 400
    assert rot['graphH'] > 200
    wide_lane = _rotation_right_lane(page)
    assert wide_lane['r'] == 112
    assert wide_lane['l'] == 112
    assert wide_lane['y4'] is True
    assert wide_lane['rightKillShown'] is True
    assert wide_lane['keepsNames'] is True
    assert wide_lane['leftKillText'] == '3+ STOPS,3+ STOPS'
    finished_wide = _rotation_dnp_place(page)
    assert finished_wide['liveDisplay'] == 'none'
    assert finished_wide['runTop'] >= finished_wide['switchBottom'] - 1
    assert abs(finished_wide['rowWidth'] - finished_wide['wrapWidth']) < 24

    page.set_viewport_size({'width': 375, 'height': 812})
    page.wait_for_timeout(800)
    narrow_tabs = _game_tab_strip(page)
    assert narrow_tabs['count'] == 6
    assert narrow_tabs['rows'] == 2
    assert narrow_tabs['display'] == 'grid'
    assert narrow_tabs['fontSize'] == '13px'
    assert narrow_tabs['padding'] == '8px 6px'
    assert narrow_tabs['radius'] == '10px/10px'
    assert narrow_tabs['whiteSpace'] == 'nowrap'
    assert narrow_tabs['iconGap'] == '4px'
    assert narrow_tabs['fits'] is True
    assert narrow_tabs['label'] == 'Play-By-Play'
    narrow = page.evaluate(
        '''() => {
            const graph = document.querySelector('#rotation-graph')
                || document.querySelector('.js-plotly-plot');
            if (!graph) return {missing: true};
            return {graphW: Math.round(graph.getBoundingClientRect().width), vw: window.innerWidth};
        }'''
    )
    assert not narrow.get('missing')
    assert narrow['graphW'] != 1220
    assert narrow['graphW'] < 400
    finished_narrow = _rotation_dnp_place(page)
    assert finished_narrow['liveDisplay'] == 'none'
    assert finished_narrow['runTop'] >= finished_narrow['switchBottom'] - 1
    page.wait_for_function(_ROTATION_LANE_NARROW)
    before_rev = page.evaluate(
        '''() => {
            const gd = document.querySelector('#rotation-graph .js-plotly-plot');
            return (gd && gd.layout && gd.layout.uirevision) || '';
        }'''
    )
    page.locator('#rotation-show-dnp').click()
    page.wait_for_function(
        '''(before) => {
            const gd = document.querySelector('#rotation-graph .js-plotly-plot');
            if (!gd || !gd.layout || !gd.layout.margin || !gd.layout.yaxis4) return false;
            const anns = gd.layout.annotations || [];
            const rightKill = anns.filter((a) => a && a.text === '3+ STOPS' && +a.x === 1
                && typeof a.xref === 'string' && a.xref.indexOf('domain') !== -1);
            const leftKill = anns.filter((a) => a && +a.x === 0 && a.y === '3+ STOPS'
                && typeof a.xref === 'string' && a.xref.indexOf('domain') !== -1);
            const ticks = []
                .concat((gd.layout.yaxis && gd.layout.yaxis.ticktext) || [])
                .concat((gd.layout.yaxis3 && gd.layout.yaxis3.ticktext) || []);
            const names = ticks.map((item) => String(item == null ? '' : item)).join('\\n');
            const updated = gd.layout.uirevision !== before;
            return updated && gd.layout.margin.r === 24 && gd.layout.margin.l === 56
                && gd.layout.yaxis4.visible === false
                && rightKill.length > 0 && rightKill.every((a) => a.visible === false)
                && leftKill.length > 0 && leftKill.every((a) => a.text === 'STOPS')
                && ticks.filter((item) => item).every((item) => /^(● |  )?#\\d+$/.test(String(item)))
                && !names.includes('Lin') && !names.includes('Chen');
        }''',
        arg=before_rev,
    )

    page.set_viewport_size({'width': 768, 'height': 900})
    page.wait_for_function(_ROTATION_LANE_WIDE)
    page.wait_for_function(
        '''() => {
            const sample = [...document.querySelectorAll('.braves-clean-tabs [role="tab"]')]
                .find((tab) => (tab.innerText || '').includes('Play-By-Play'));
            if (!sample) {
                return false;
            }
            const cs = getComputedStyle(sample);
            const bottom = parseFloat(cs.borderBottomLeftRadius);
            return cs.padding === '8px 18px'
                && cs.borderTopLeftRadius === '10px'
                && bottom < 0.05;
        }''',
        timeout=3000,
    )
    wide_tabs = _game_tab_strip(page)
    assert wide_tabs['display'] == 'flex'
    assert wide_tabs['wrap'] == 'nowrap'
    assert wide_tabs['rows'] == 1
    assert wide_tabs['fontSize'] == '13px'
    assert wide_tabs['padding'] == '8px 18px'
    radius_top, radius_bottom = wide_tabs['radius'].split('/')
    assert radius_top == '10px'
    assert abs(float(radius_bottom.replace('px', ''))) < 0.05


def _playhead_t(page):
    return page.evaluate(
        '''() => {
            const gd = document.querySelector('#rotation-graph .js-plotly-plot');
            if (!gd || !gd.layout) return null;
            const shapes = gd.layout.shapes || [];
            const play = shapes.filter((s) => s && s.line && s.line.color === '#0077b6' && s.x0 === s.x1);
            if (play.length) return play[play.length - 1].x0;
            const verts = shapes.filter((s) => s && s.x0 != null && s.x0 === s.x1);
            return verts.length ? verts[verts.length - 1].x0 : null;
        }'''
    )


def _click_rotation_time(page, t, yaxis='yaxis'):
    coords = page.evaluate(
        '''({t, yaxis}) => {
            const gd = document.querySelector('#rotation-graph .js-plotly-plot');
            if (!gd || !gd._fullLayout) return null;
            const xa = gd._fullLayout.xaxis;
            const ya = gd._fullLayout[yaxis] || gd._fullLayout.yaxis;
            const drags = [...gd.querySelectorAll('.nsewdrag')].filter((el) => {
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
            });
            if (!xa || !ya || !drags.length) return null;
            const yaTop = gd.getBoundingClientRect().top + ya._offset;
            const yaBot = yaTop + ya._length;
            let box = drags[0].getBoundingClientRect();
            for (const el of drags) {
                const r = el.getBoundingClientRect();
                const mid = (r.top + r.bottom) / 2;
                if (mid >= yaTop && mid <= yaBot) { box = r; break; }
            }
            const frac = (t - xa.range[0]) / (xa.range[1] - xa.range[0]);
            return {
                x: box.left + frac * box.width,
                y: box.top + box.height * 0.4,
            };
        }''',
        {'t': t, 'yaxis': yaxis},
    )
    assert coords, 'rotation plot axes not ready'
    page.mouse.click(coords['x'], coords['y'])
    return coords


def test_rotation_show_dnp_stays_right_while_live(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{LIVE_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    _select_tab(page, 'Rotation')
    _reveal_loading(page, 'wrap-rotation')
    page.locator('#rotation-live').wait_for(state='visible', timeout=20000)
    page.locator('#wrap-rotation .js-plotly-plot').wait_for(state='visible', timeout=20000)
    wide = _rotation_dnp_place(page)
    assert wide['liveDisplay'] != 'none'
    assert wide['liveLeft'] < wide['switchLeft']
    assert wide['runTop'] >= wide['switchBottom'] - 1

    page.set_viewport_size({'width': 375, 'height': 812})
    page.wait_for_timeout(400)
    narrow = _rotation_dnp_place(page)
    assert narrow['liveDisplay'] != 'none'
    assert narrow['liveLeft'] < narrow['switchLeft']
    assert narrow['runTop'] >= narrow['switchBottom'] - 1


def test_rotation_playhead_follows_click_time(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    for name in ('Box Score', 'Lineup Stats', 'Play-By-Play', 'Rotation'):
        _select_tab(page, name)
        time.sleep(0.3)
    _reveal_loading(page, 'wrap-rotation')
    page.locator('#rotation-graph .js-plotly-plot').wait_for(state='attached', timeout=20000)
    page.wait_for_timeout(1500)

    _click_rotation_time(page, 30, 'yaxis')
    page.wait_for_function(
        '''() => {
            const gd = document.querySelector('#rotation-graph .js-plotly-plot');
            if (!gd || !gd.layout) return false;
            const shapes = gd.layout.shapes || [];
            const play = shapes.filter((s) => s && s.line && s.line.color === '#0077b6' && s.x0 === s.x1);
            const t = play.length ? play[play.length - 1].x0 : null;
            return t != null && Math.abs(t - 30) < 4 && Math.abs(t - 60) > 10;
        }''',
        timeout=10000,
    )
    on_bar = _playhead_t(page)
    assert abs(on_bar - 30) < 4
    assert abs(on_bar - 60) > 10

    _click_rotation_time(page, 20, 'yaxis3')
    page.wait_for_function(
        '''() => {
            const gd = document.querySelector('#rotation-graph .js-plotly-plot');
            if (!gd || !gd.layout) return false;
            const shapes = gd.layout.shapes || [];
            const play = shapes.filter((s) => s && s.line && s.line.color === '#0077b6' && s.x0 === s.x1);
            const t = play.length ? play[play.length - 1].x0 : null;
            return t != null && Math.abs(t - 20) < 4;
        }''',
        timeout=10000,
    )
    on_empty = _playhead_t(page)
    assert abs(on_empty - 20) < 4


def test_ipad_1366_uses_desktop_rules(page, e2e_server):
    page.set_viewport_size({'width': 1366, 'height': 1024})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    page.locator('#pane-bs table').first.wait_for(state='attached', timeout=20000)
    page.locator('#report-tab').wait_for(state='visible', timeout=20000)
    strip = _game_tab_strip(page)
    assert strip['display'] != 'grid'
    assert strip['rows'] == 1

    for _ in range(8):
        page.evaluate(
            '''() => {
                if (window.dash_clientside && typeof window.dash_clientside.set_props === 'function') {
                    window.dash_clientside.set_props('tabs', {value: 'tab-report'});
                }
            }'''
        )
        try:
            page.locator('#report-tab').click(force=True, timeout=2000)
        except Exception:
            _select_tab(page, 'Report')
        if page.locator('#wrap-report').is_visible() and page.locator('#report-page-list').count():
            break
        time.sleep(0.4)
    page.locator('#report-page-list').wait_for(state='visible', timeout=20000)

    _select_tab(page, 'Lineup Stats')
    lineup = _lineup_frame(page)
    assert lineup['marginLeft'] == '0px'
    assert lineup['marginRight'] == '0px'
    assert lineup['headerW'] == 250
    assert lineup['overflow'] is False
    matchups = page.evaluate(
        '''() => {
            const el = document.getElementById('wrap-matchups');
            const cs = el ? getComputedStyle(el) : null;
            return cs ? {l: cs.marginLeft, r: cs.marginRight} : null;
        }'''
    )
    assert matchups == {'l': '0px', 'r': '0px'}

    _select_tab(page, 'Rotation')
    _reveal_loading(page, 'wrap-rotation')
    page.locator('#wrap-rotation .js-plotly-plot').wait_for(state='visible', timeout=20000)
    page.wait_for_function(_ROTATION_LANE_WIDE, timeout=20000)
    lane = _rotation_right_lane(page)
    assert lane['l'] == 112
    assert lane['r'] == 112
    assert lane['rightKillShown'] is True
    assert lane['keepsNames'] is True
    assert lane['leftKillText'] == '3+ STOPS,3+ STOPS'


def test_report_tab_hidden_on_narrow_viewport(page, e2e_server):
    page.set_viewport_size({'width': 375, 'height': 812})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    page.wait_for_timeout(600)
    assert page.locator('#report-tab').is_visible() is False


def test_report_first_paint_on_desktop(page, e2e_server):
    page.set_viewport_size({'width': 1400, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    page.locator('#pane-bs table').first.wait_for(state='attached', timeout=20000)
    report_tab = page.locator('#report-tab')
    report_tab.wait_for(state='visible', timeout=20000)
    page.wait_for_function(
        '''() => {
            const t = document.querySelector('#report-tab');
            if (!t) return false;
            const s = getComputedStyle(t);
            return s.display !== 'none' && t.getClientRects().length > 0;
        }''',
        timeout=10000,
    )
    for _ in range(8):
        page.evaluate(
            '''() => {
                if (window.dash_clientside && typeof window.dash_clientside.set_props === 'function') {
                    window.dash_clientside.set_props('tabs', {value: 'tab-report'});
                }
            }'''
        )
        try:
            page.locator('#report-tab').click(force=True, timeout=2000)
        except Exception:
            _select_tab(page, 'Report')
        if page.locator('#wrap-report').is_visible() and page.locator('#report-workspace').count():
            break
        time.sleep(0.4)
    page.locator('#report-workspace').wait_for(state='attached', timeout=20000)
    page.locator('#wrap-report').wait_for(state='visible', timeout=20000)
    page.locator('#report-papers .report-js-table').first.wait_for(state='attached', timeout=30000)
    assert page.locator('#report-page-list .report-page-btn[data-page-index]').count() == 4
    table = page.locator('#report-papers .report-js-table').first
    assert table.locator('th').count() >= 1
    assert table.locator('td').count() >= 1


def test_box_score_period_chip_filters_team_box(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    _select_tab(page, 'Box Score')
    page.locator('#pane-bs table').first.wait_for(state='attached', timeout=20000)
    page.locator('#pane-bs td.braves-group-end').first.wait_for(state='attached', timeout=10000)
    assert page.locator('#pane-bs th.braves-group-end').count() == 0
    edge_color = page.locator('#pane-bs td.braves-group-end').first.evaluate(
        'el => getComputedStyle(el).borderRightColor'
    )
    assert edge_color == 'rgb(203, 213, 225)'
    marks = page.evaluate(
        '''() => {
            const api = window.splashboardReport;
            const header = api.groupedHeader(
                ['Team', 'Min', '2M', '2A', '2FG%', 'AST', 'PTS'],
                't_df'
            );
            return {
                tie: api.winningIndexes([20, 20, 20], false),
                shared: api.winningIndexes([20, 18, 20], false),
                blankTie: api.winningIndexes([null, 20, 20], false),
                one: api.winningIndexes([null, 20, null], false),
                low: api.winningIndexes([4, 1, 1], true),
                edges: header.top.map((cell) => !!cell.edge),
                subEdge: header.sub.map((cell) => cell.col + ':' + !!cell.edge),
                paceEdges: api.groupedHeader(
                    ['Team', 'Pace', 'eFG%', 'TO%', 'ORB%', 'FT-R'],
                    't_adv_df'
                ).top.map((cell) => !!cell.edge),
                paceSub: api.groupedHeader(
                    ['Team', 'Pace', 'eFG%', 'TO%', 'ORB%', 'FT-R'],
                    't_adv_df'
                ).sub.map((cell) => cell.col + ':' + !!cell.edge),
                zeros: api.winnerIndex(
                    [{Team: 'A', PTS: 0}, {Team: 'B', PTS: 0}, {Team: 'C', PTS: 5}],
                    ['Team', 'PTS'],
                    't_df'
                ),
                shownZero: api.winnerIndex(
                    [{Team: 'A', '2FG%': '.000'}, {Team: 'B', '2FG%': '.500'}],
                    ['Team', '2FG%'],
                    't_df'
                )
            };
        }'''
    )
    assert marks['tie'] == []
    assert marks['shared'] == [0, 2]
    assert marks['blankTie'] == []
    assert marks['one'] == []
    assert marks['low'] == [1, 2]
    assert marks['edges'] == [False, True, True, False, False]
    assert marks['subEdge'] == ['2M:false', '2A:false', '2FG%:true']
    assert marks['paceEdges'] == [False, True, True]
    assert marks['paceSub'] == ['eFG%:false', 'TO%:false', 'ORB%:false', 'FT-R:true']
    assert marks['zeros'] == {}
    assert marks['shownZero']['2FG%']['1'] is True
    _reveal_loading(page, 'wrap-bs')
    control = page.locator('#bs-period-control')
    control.wait_for(state='visible', timeout=20000)
    page.locator('#pane-bs').get_by_text('88', exact=True).first.wait_for(timeout=10000)
    control.get_by_text('1Q', exact=True).click()
    page.locator('#pane-bs').get_by_text('41', exact=True).first.wait_for(timeout=10000)
    body = page.locator('#pane-bs').inner_text()
    assert '22' in body
    assert page.locator('#pane-bs').get_by_text('88', exact=True).count() == 0
    _select_tab(page, 'Lineup Stats')
    _select_tab(page, 'Box Score')
    page.locator('#pane-bs').get_by_text('41', exact=True).first.wait_for(timeout=10000)
    page.set_viewport_size({'width': 375, 'height': 800})
    assert control.is_visible()
    control.get_by_text('All', exact=True).click()
    page.locator('#pane-bs').get_by_text('88', exact=True).first.wait_for(timeout=10000)


def test_headers_stick_and_starter_column_is_not_pinned(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 640})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    _select_tab(page, 'Box Score')
    page.locator('#bs-team-scroll th').first.wait_for(state='attached', timeout=20000)
    page.locator('#bs-player-grid-0 .ag-header').wait_for(timeout=20000)
    stuck = page.evaluate(
        '''async () => {
            const stick = window.splashboardTableStick;
            const team = document.querySelector('#bs-team-scroll th');
            const table = team.closest('table');
            const teamY = team.getBoundingClientRect().top + window.scrollY;
            window.scrollTo(0, teamY + 20);
            await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            stick.refresh();
            const teamTop = team.getBoundingClientRect().top;
            const tableTop = table.getBoundingClientRect().top;
            const grid = document.querySelector('#bs-player-grid-0');
            const header = grid.querySelector('.ag-header');
            const gridY = header.getBoundingClientRect().top + window.scrollY;
            window.scrollTo(0, gridY + 80);
            await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            stick.refresh();
            return {
                teamTop,
                tableTop,
                gridTop: header.getBoundingClientRect().top,
                gridBoxTop: grid.getBoundingClientRect().top,
                pinnedS: !!grid.querySelector('.ag-pinned-left-header [col-id="S"]'),
                headerS: !!grid.querySelector('.ag-header-cell[col-id="S"]'),
            };
        }'''
    )
    assert stuck['tableTop'] < 0
    assert abs(stuck['teamTop']) <= 2
    assert stuck['gridBoxTop'] < 0
    assert abs(stuck['gridTop']) <= 2
    assert stuck['pinnedS'] is False
    assert stuck['headerS'] is True


def test_box_score_period_keeps_mounted_tables(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    _select_tab(page, 'Box Score')
    page.locator('#bs-score-scroll table').first.wait_for(state='attached', timeout=20000)
    page.locator('#bs-player-grid-0 .ag-header-cell[col-id="PTS"]').wait_for(timeout=20000)
    page.locator('#pane-bs').get_by_text('88', exact=True).first.wait_for(timeout=10000)
    placed = page.evaluate(
        '''() => {
            const score = document.getElementById('bs-score-scroll');
            const grid = document.querySelector('#bs-player-grid-0 .ag-center-cols-viewport');
            const place = (el) => {
                if (!el) return 0;
                const max = el.scrollWidth - el.clientWidth;
                const next = Math.min(48, Math.max(0, max));
                el.scrollLeft = next;
                return el.scrollLeft;
            };
            window.__bsScore = score;
            window.__bsGrid = document.getElementById('bs-player-grid-0');
            window.__bsTeam = document.getElementById('bs-team-scroll');
            return {score: place(score), grid: place(grid)};
        }'''
    )
    assert placed['score'] > 0 or placed['grid'] > 0
    page.locator('#bs-player-grid-0 .ag-header-cell[col-id="PTS"]').click()
    page.wait_for_function(
        '''() => document.querySelector('#bs-player-grid-0 .ag-header-cell[col-id="PTS"]')?.getAttribute('aria-sort') === 'descending' '''
    )
    page.locator('#bs-period-control').get_by_text('1Q', exact=True).click()
    page.locator('#pane-bs').get_by_text('41', exact=True).first.wait_for(timeout=10000)
    kept = page.evaluate(
        '''() => ({
            scoreNode: document.getElementById('bs-score-scroll') === window.__bsScore,
            gridNode: document.getElementById('bs-player-grid-0') === window.__bsGrid,
            teamNode: document.getElementById('bs-team-scroll') === window.__bsTeam,
            score: document.getElementById('bs-score-scroll').scrollLeft,
            grid: document.querySelector('#bs-player-grid-0 .ag-center-cols-viewport')?.scrollLeft,
            sort: document.querySelector('#bs-player-grid-0 .ag-header-cell[col-id="PTS"]')?.getAttribute('aria-sort'),
            skeleton: getComputedStyle(document.getElementById('bs-skeleton')).display,
        })'''
    )
    assert kept['scoreNode'] is True
    assert kept['gridNode'] is True
    assert kept['teamNode'] is True
    if placed['score'] > 0:
        assert kept['score'] == placed['score']
    if placed['grid'] > 0:
        assert kept['grid'] == placed['grid']
    assert kept['sort'] == 'descending'
    assert kept['skeleton'] == 'none'
    assert page.locator('#pane-bs').get_by_text('88', exact=True).count() == 0
    assert page.locator('#bs-score-scroll').get_by_text('22', exact=True).count() >= 1


def test_box_score_paint_and_table_pan(page, e2e_server):
    page.set_viewport_size({'width': 500, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    _select_tab(page, 'Box Score')
    page.locator('#pane-bs table').first.wait_for(state='attached', timeout=20000)
    _reveal_loading(page, 'wrap-bs')
    page.evaluate('window.dispatchEvent(new Event("resize"))')
    page.wait_for_timeout(500)
    paint = page.evaluate(
        '''() => {
            const cells = [...document.querySelectorAll('#pane-bs .ag-cell')];
            const pmPos = cells.find(c =>
                c.getAttribute('col-id') === '+/-' && c.textContent.trim() === '5');
            const pmNeg = cells.find(c =>
                c.getAttribute('col-id') === '+/-' && c.textContent.trim() === '-3');
            const starter = cells.find(c =>
                c.getAttribute('col-id') === 'S' && (c.textContent || '').includes('○'));
            const player = cells.find(c => c.getAttribute('col-id') === 'Player');
            const colorOf = el => {
                if (!el) return null;
                const inner = el.querySelector('span') || el;
                return getComputedStyle(inner).color;
            };
            return {
                cellCount: cells.length,
                pmPos: colorOf(pmPos),
                pmNeg: colorOf(pmNeg),
                starter: starter ? starter.textContent.trim() : '',
                playerAlign: player ? getComputedStyle(player).textAlign : null,
            };
        }'''
    )
    if paint['cellCount'] > 10:
        assert paint['pmPos'] == 'rgb(0, 119, 182)'
        assert paint['pmNeg'] == 'rgb(230, 57, 70)'
        assert '○' in paint['starter']
        assert paint['playerAlign'] == 'center'

    pan_900 = page.evaluate(
        '''() => {
            const hosts = [...document.querySelectorAll('.ag-center-cols-viewport, .braves-table-scroll')];
            const host = hosts.find(el => el.scrollWidth > el.clientWidth + 2) || hosts[0];
            if (!host) return {missing: true};
            const cs = getComputedStyle(host);
            return {
                overflow: host.scrollWidth > host.clientWidth + 2,
                scrollbar: cs.scrollbarWidth,
                clientW: host.clientWidth,
                scrollW: host.scrollWidth,
            };
        }'''
    )
    assert not pan_900.get('missing')
    assert pan_900['scrollbar'] == 'none'
    if pan_900['clientW'] > 50:
        assert pan_900['overflow'] is True

    page.set_viewport_size({'width': 1280, 'height': 900})
    page.wait_for_timeout(400)
    pan_1280 = page.evaluate(
        '''() => {
            const host = document.querySelector('.ag-center-cols-viewport')
                || document.querySelector('.braves-table-scroll');
            if (!host) return {missing: true};
            const cs = getComputedStyle(host);
            return {
                overflow: host.scrollWidth > host.clientWidth + 2,
                scrollbar: cs.scrollbarWidth,
            };
        }'''
    )
    assert not pan_1280.get('missing')
    assert pan_1280['scrollbar'] == 'none'


def _chart_svg(page, court_id):
    src = page.locator(f'#{court_id} img').get_attribute('src')
    return base64.b64decode(src.split(',', 1)[1]).decode('utf-8')


def _court_boxes(page):
    return page.evaluate(
        '''() => {
            const box = (id) => {
                const node = document.getElementById(id);
                const rect = node.getBoundingClientRect();
                return {x: rect.x, y: rect.y, w: rect.width, h: rect.height};
            };
            return {away: box('shot-chart-court-away'), home: box('shot-chart-court-home')};
        }'''
    )


def test_shot_chart_tab(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    _select_tab(page, 'Shot Chart')
    page.locator('#shot-chart-court-home img').wait_for(state='visible', timeout=20000)
    page.locator('#shot-chart-court-away img').wait_for(state='visible', timeout=20000)
    home = _chart_svg(page, 'shot-chart-court-home')
    away = _chart_svg(page, 'shot-chart-court-away')
    assert '66.7' in home and ' %' in home and '2 / 3' in home and '#dc2626' in home
    assert '0.0' in away and ' %' in away and '0 / 1' in away and '#0077b6' in away
    assert 'rotate(90)' in home and 'stroke="#f8fafc"' not in home
    assert 'id="shot-rim-line"' in home and 'stroke="#ffffff"' in home and 'stroke-width="0.5"' in home
    assert 'stroke-width="2"' not in home and 'fill-opacity="0.45"' in home
    assert 'fill-opacity="0.45"' in away
    update = page.locator('#shot-chart-last-update')
    assert update.is_visible()
    assert 'Last Update' in update.inner_text()
    assert page.locator('#shot-chart-card').locator('#shot-chart-last-update').count() == 0
    update_box = update.bounding_box()
    card = page.locator('#shot-chart-card').bounding_box()
    assert update_box['y'] + update_box['height'] <= card['y'] + 2
    assert update_box['x'] < card['x']
    assert card['width'] <= 820
    assert card['x'] > 40
    wrap_text = page.locator('#wrap-shot-chart').inner_text()
    assert HOME in wrap_text and AWAY in wrap_text
    assert '1H' in wrap_text and '1Q' in wrap_text
    assert 'No shots' not in wrap_text
    wide = _court_boxes(page)
    assert wide['away']['x'] < wide['home']['x']
    assert abs(wide['away']['y'] - wide['home']['y']) < 80
    assert 300 < wide['home']['w'] <= 380

    page.locator('#shot-chart-player-home').click()
    page.get_by_text('#7 Lin').wait_for(state='visible', timeout=5000)
    page.wait_for_function(
        '''() => {
            const input = document.querySelector('#shot-chart-player-home');
            const list = document.getElementById(input.getAttribute('aria-controls') || '');
            if (!list) return false;
            const options = [...list.querySelectorAll('[role="option"]')];
            const capped = [...list.querySelectorAll('*')].filter((node) => node.style && node.style.maxHeight);
            if (!options.length || !capped.length) return false;
            const dropdown = list.closest('.mantine-Select-dropdown, .mantine-Popover-dropdown');
            if (!dropdown) return false;
            const style = getComputedStyle(dropdown);
            const padTop = parseFloat(style.paddingTop) || 0;
            const padBottom = parseFloat(style.paddingBottom) || 0;
            const heights = options.map((node) => node.getBoundingClientRect().height);
            const plan = window.splashboardSelectMenuPlan(
                input.getBoundingClientRect(), window.innerHeight, heights, heights.length, padTop, padBottom
            );
            const drop = dropdown.getBoundingClientRect();
            const inputRect = input.getBoundingClientRect();
            const onSide = plan.side === 'top'
                ? drop.bottom <= inputRect.top + 8
                : drop.top >= inputRect.bottom - 8;
            const first = options[0].getBoundingClientRect();
            const last = options[options.length - 1].getBoundingClientRect();
            const inside = first.top >= drop.top + padTop - 1
                && last.bottom <= drop.bottom - padBottom + 1;
            const innerOk = capped.every((node) => node.style.maxHeight === plan.inner + 'px');
            const outerOk = dropdown.style.maxHeight === plan.height + 'px';
            return onSide && inside && innerOk && outerOk;
        }'''
    )
    assert page.evaluate(
        '''() => {
            const fit = window.splashboardSelectMenuPlan({top: 100, bottom: 140}, 800, 32, 10);
            const up = window.splashboardSelectMenuPlan({top: 700, bottom: 740}, 800, 32, 10);
            const tiny = window.splashboardSelectMenuPlan({top: 10, bottom: 40}, 80, 32, 2);
            const padded = window.splashboardSelectMenuPlan({top: 100, bottom: 140}, 800, 32, 10, 4, 4);
            const snapped = window.splashboardSelectMenuPlan({top: 500, bottom: 540}, 700, 32, 20, 4, 4);
            return fit.side === 'bottom' && fit.height === 320 && fit.inner === 320
                && up.side === 'top' && up.height === 320
                && tiny.side === 'bottom' && tiny.height === 128
                && padded.height === 328 && padded.inner === 320
                && snapped.side === 'top' && snapped.height === 488 && snapped.inner === 480;
        }'''
    )
    page.keyboard.press('Escape')

    _select_tab(page, 'Box Score')
    page.locator('#wrap-bs').wait_for(state='visible', timeout=10000)
    assert page.locator('#wrap-shot-chart').is_hidden()

    page.set_viewport_size({'width': 375, 'height': 812})
    _select_tab(page, 'Shot Chart')
    page.locator('#shot-chart-court-home img').wait_for(state='visible', timeout=20000)
    page.wait_for_timeout(400)
    narrow = _court_boxes(page)
    assert narrow['away']['y'] < narrow['home']['y']
    assert narrow['home']['w'] > 200
    assert page.locator('#report-tab').is_hidden()
    assert page.get_by_role('tab', name='Shot Chart').is_visible()


def _lineup_frame(page):
    page.locator('#pane-lineup .ag-header-cell[col-id="Lineup"]').first.wait_for(
        state='attached', timeout=20000,
    )
    page.locator('#pane-lineup .ag-header-cell[col-id="PIP"]').first.wait_for(
        state='attached', timeout=20000,
    )
    _reveal_loading(page, 'wrap-lineup')
    return page.evaluate(
        '''() => {
            const wrap = document.getElementById('wrap-lineup');
            const header = document.querySelector('#pane-lineup .ag-header-cell[col-id="Lineup"]');
            const viewport = document.querySelector('#pane-lineup .ag-center-cols-viewport');
            const cs = getComputedStyle(wrap);
            const pip = document.querySelector('#pane-lineup .ag-header-cell[col-id="PIP"]');
            const minHead = document.querySelector('#pane-lineup .ag-header-cell[col-id="Min"]');
            const group = document.querySelector('#pane-lineup .ag-header-group-cell');
            const pipCs = pip ? getComputedStyle(pip) : null;
            const minCs = minHead ? getComputedStyle(minHead) : null;
            const groupCs = group ? getComputedStyle(group) : null;
            return {
                marginLeft: cs.marginLeft,
                marginRight: cs.marginRight,
                headerW: header ? Math.round(header.getBoundingClientRect().width) : 0,
                overflow: viewport ? viewport.scrollWidth > viewport.clientWidth + 2 : null,
                pipFont: pipCs ? pipCs.fontSize : '',
                pipPad: pipCs ? pipCs.paddingLeft : '',
                minFont: minCs ? minCs.fontSize : '',
                groupFont: groupCs ? groupCs.fontSize : '',
            };
        }'''
    )


def test_lineup_tab_fits_ipad_pro_11(page, e2e_server):
    page.set_viewport_size({'width': 1210, 'height': 834})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    _select_tab(page, 'Lineup Stats')
    landscape = _lineup_frame(page)
    assert landscape['marginLeft'] == '-18px'
    assert landscape['marginRight'] == '-18px'
    assert landscape['headerW'] == 250
    assert landscape['overflow'] is False
    assert landscape['pipFont'] == '10px'
    assert landscape['pipPad'] == '0px'
    assert landscape['minFont'] == '12px'
    assert landscape['groupFont'] == '12px'
    fitted = page.evaluate(
        '''() => new Promise((resolve) => {
            const w = window.splashboardLineupColumnWidth;
            const formula = w(1156, 756, 250, 341) === 341
                && w(1156, 756, 250, 100) === 250
                && w(900, 756, 250, 341) === 250
                && w(1400, 756, 250, 341) === 341
                && w(0, 756, 250, 341) === null;
            const api = window.dash_ag_grid.getApi('lineup-grid-0');
            const host = document.getElementById('lineup-grid-0');
            const header = host.querySelector('.ag-header-cell[col-id="Lineup"]');
            const saved = [];
            api.forEachNode(node => {
                if (node.data && Object.prototype.hasOwnProperty.call(node.data, 'Lineup')) {
                    saved.push([node, node.data.Lineup]);
                    node.data.Lineup = 'Y.W.Chen-J.Pickett-K.Y.Chou-M.Todorovic-C.W.Lee';
                }
            });
            const afterPaint = (fn) => requestAnimationFrame(() => requestAnimationFrame(fn));
            window.splashboardFitLineupWidth({api: api, clientWidth: host.clientWidth});
            afterPaint(() => {
                const grown = Math.round(header.getBoundingClientRect().width);
                const cap = host.clientWidth - 772;
                saved.forEach(pair => { pair[0].data.Lineup = pair[1]; });
                window.splashboardFitLineupWidth({api: api, clientWidth: host.clientWidth});
                afterPaint(() => {
                    api.refreshCells({force: true, columns: ['Lineup']});
                    resolve({
                        formula: formula,
                        grown: grown,
                        cap: cap,
                        restored: Math.round(header.getBoundingClientRect().width),
                    });
                });
            });
        })'''
    )
    assert fitted['formula'] is True
    assert fitted['grown'] > 300
    assert fitted['grown'] < fitted['cap'] - 20
    assert fitted['restored'] == 250
    places = page.evaluate(
        '''() => {
            const size = document.getElementById('lineup_size_dropdown').getBoundingClientRect();
            const sw = document.getElementById('lineup-show-opp').getBoundingClientRect();
            const wrap = document.getElementById('wrap-lineup').getBoundingClientRect();
            return {
                sizeRight: size.right,
                switchLeft: sw.left,
                switchRight: sw.right,
                wrapRight: wrap.right,
                sizeWidth: size.width,
                wrapWidth: wrap.width,
            };
        }'''
    )
    assert places['switchLeft'] > places['sizeRight']
    assert places['wrapRight'] - places['switchRight'] < 24
    assert places['sizeWidth'] < places['wrapWidth'] * 0.7
    assert page.locator('#pane-lineup .ag-cell[col-id="Lineup"]').filter(has_text='Opp').count() == 0
    page.locator('#lineup-show-opp').click()
    opp = page.locator('#pane-lineup .ag-cell[col-id="Lineup"]').filter(has_text='Opp').first
    opp.wait_for(state='visible', timeout=20000)
    assert 'ag-cell-align-right' in (opp.get_attribute('class') or '')
    assert 'lineup-opp-row' in (opp.evaluate("el => el.closest('.ag-row').className") or '')
    paint = opp.evaluate(
        "el => getComputedStyle(el).backgroundColor"
    )
    assert paint == 'rgb(241, 245, 249)'
    page.locator('#pane-lineup .ag-header-cell[col-id="PTS"]').first.click()
    page.wait_for_timeout(300)
    sort = page.evaluate(
        '''() => {
            const header = document.querySelector('#pane-lineup .ag-header-cell[col-id="PTS"]');
            const pane = document.getElementById('pane-lineup');
            const holders = [...pane.querySelectorAll('.ag-pinned-left-cols-container, .ag-center-cols-container')];
            const holder = holders.find((el) => el.querySelector('.ag-cell[col-id="Lineup"]'));
            const rows = holder ? [...holder.querySelectorAll('.ag-row')] : [];
            rows.sort((a, b) => Number(a.getAttribute('row-index')) - Number(b.getAttribute('row-index')));
            const labels = rows.slice(0, 4).map(row => {
                const cell = row.querySelector('.ag-cell[col-id="Lineup"]');
                return cell ? cell.innerText.trim() : '';
            });
            return {dir: header ? header.getAttribute('aria-sort') : '', labels};
        }'''
    )
    if sort['dir'] == 'ascending':
        assert sort['labels'] == ['Chen-7', 'Opp', 'Chen-6', 'Opp']
    else:
        assert sort['dir'] == 'descending'
        assert sort['labels'] == ['Chen-0', 'Opp', 'Chen-1', 'Opp']
    page.locator('#lineup-show-opp').click()
    page.wait_for_function(
        '''() => {
            return [...document.querySelectorAll('#pane-lineup .ag-cell[col-id="Lineup"]')]
                .filter(el => el.innerText.trim() === 'Opp').length === 0;
        }''',
        timeout=20000,
    )
    hidden = page.evaluate(
        '''() => {
            const header = document.querySelector('#pane-lineup .ag-header-cell[col-id="PTS"]');
            const pane = document.getElementById('pane-lineup');
            const holders = [...pane.querySelectorAll('.ag-pinned-left-cols-container, .ag-center-cols-container')];
            const holder = holders.find((el) => el.querySelector('.ag-cell[col-id="Lineup"]'));
            const rows = holder ? [...holder.querySelectorAll('.ag-row')] : [];
            rows.sort((a, b) => Number(a.getAttribute('row-index')) - Number(b.getAttribute('row-index')));
            const cell = rows[0] && rows[0].querySelector('.ag-cell[col-id="Lineup"]');
            const opp = [...pane.querySelectorAll('.ag-cell[col-id="Lineup"]')]
                .filter(el => el.innerText.trim() === 'Opp').length;
            return {dir: header ? header.getAttribute('aria-sort') : '', first: cell ? cell.innerText.trim() : '', opp};
        }'''
    )
    assert hidden['dir'] == sort['dir']
    assert hidden['first'] == sort['labels'][0]
    assert hidden['opp'] == 0
    page.locator('#lineup-show-opp').click()
    page.locator('#pane-lineup .ag-cell[col-id="Lineup"]').filter(has_text='Opp').first.wait_for(
        state='visible', timeout=20000,
    )

    page.set_viewport_size({'width': 1400, 'height': 900})
    page.wait_for_timeout(400)
    desktop = _lineup_frame(page)
    assert desktop['marginLeft'] == '0px'
    assert desktop['marginRight'] == '0px'
    assert desktop['headerW'] == 250
    assert desktop['overflow'] is False

    page.set_viewport_size({'width': 834, 'height': 1210})
    page.wait_for_timeout(400)
    portrait = _lineup_frame(page)
    assert portrait['headerW'] == 160


def test_lineup_show_opp_keeps_the_same_lineup_page(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    _select_tab(page, 'Lineup Stats')
    page.locator('#pane-lineup .ag-header-cell[col-id="Lineup"]').first.wait_for(
        state='attached', timeout=20000,
    )
    page.locator('#lineup_size_dropdown').get_by_text('4 Players').click()
    page.locator('#pane-lineup .ag-paging-panel').nth(1).wait_for(state='visible', timeout=20000)

    def home_summary():
        return page.evaluate(
            '''() => {
                const panel = document.querySelectorAll('#pane-lineup .ag-paging-panel')[1];
                const summary = panel && panel.querySelector('.ag-paging-row-summary-panel');
                return summary ? summary.innerText.replace(/\\s+/g, ' ').trim() : '';
            }'''
        )

    page.wait_for_function(
        '''() => {
            const panel = document.querySelectorAll('#pane-lineup .ag-paging-panel')[1];
            const text = panel ? panel.innerText : '';
            return text.includes('20') && text.includes('40');
        }''',
        timeout=20000,
    )
    assert home_summary() == '1 to 20 of 40'
    page.locator('#pane-lineup .ag-paging-panel').nth(1).locator('[aria-label="Next Page"]').click()
    page.wait_for_function(
        '''() => {
            const panel = document.querySelectorAll('#pane-lineup .ag-paging-panel')[1];
            return panel && panel.innerText.includes('21');
        }''',
        timeout=20000,
    )
    assert home_summary() == '21 to 40 of 40'
    page.locator('#lineup-show-opp').click()
    page.wait_for_function(
        '''() => {
            const panel = document.querySelectorAll('#pane-lineup .ag-paging-panel')[1];
            return panel && panel.innerText.includes('80');
        }''',
        timeout=20000,
    )
    assert home_summary() == '41 to 80 of 80'
    page.locator('#lineup-show-opp').click()
    page.wait_for_function(
        '''() => {
            const panel = document.querySelectorAll('#pane-lineup .ag-paging-panel')[1];
            const text = panel ? panel.innerText : '';
            return text.includes('21') && text.includes('of 40');
        }''',
        timeout=20000,
    )
    assert home_summary() == '21 to 40 of 40'


def _split_lineup(name, pts):
    return json.dumps({
        'columns': ['Lineup', 'PTS', 'Min'],
        'index': [0],
        'data': [[name, pts, '1:00']],
    })


def test_lineup_store_tick_repaints_both_tables(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    _select_tab(page, 'Lineup Stats')
    page.locator('#pane-lineup').get_by_text('Lin-0').first.wait_for(timeout=20000)
    page.locator('#lineup_size_dropdown').get_by_text('5 Players').click()
    page.locator('#lineup-show-opp').click()
    page.locator('#pane-lineup .ag-cell[col-id="Lineup"]').filter(has_text='Opp').first.wait_for(
        timeout=20000,
    )
    payload = json.dumps({
        '5': {
            HOME: _split_lineup('HomeRefresh', 3),
            AWAY: _split_lineup('AwayRefresh', 2),
        },
    })
    page.evaluate(
        '''(payload) => window.dash_clientside.set_props('lineup_store', {data: payload})''',
        payload,
    )
    page.locator('#pane-lineup').get_by_text('HomeRefresh').wait_for(timeout=20000)
    page.locator('#pane-lineup').get_by_text('AwayRefresh').wait_for(timeout=20000)
    assert page.locator('#pane-lineup').get_by_text('Lin-0').count() == 0
    assert page.locator('#lineup_size_dropdown').get_by_text('5 Players').count() == 1
    checked = page.evaluate(
        '''() => {
            const node = document.getElementById('lineup-show-opp');
            const input = node && (node.matches('input') ? node : node.querySelector('input'));
            return !!(input && input.checked);
        }'''
    )
    assert checked is True


def _matchup_lineup(page, index):
    cell = page.locator('#matchup-grid .ag-cell[col-id="Lineup"]').nth(index)
    return ' '.join(cell.inner_text().split())


def test_matchups_tab_keeps_both_fives_and_switches_viewpoint(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    _select_tab(page, 'Matchups')
    page.locator('#matchup-grid .ag-cell[col-id="Lineup"]').first.wait_for(
        state='visible', timeout=20000,
    )
    assert _matchup_lineup(page, 0) == 'Chen-Liu'
    assert _matchup_lineup(page, 1) == 'Lin-Wu'
    chrome = page.evaluate(
        '''() => {
            const cell = document.querySelector('#matchup-grid .ag-cell[col-id="Lineup"]');
            const sorted = document.querySelectorAll('#matchup-grid .ag-header-cell-sorted').length;
            return {
                align: cell ? getComputedStyle(cell).textAlign : '',
                sorted: sorted,
            };
        }'''
    )
    assert chrome['align'] == 'left'
    assert chrome['sorted'] == 0
    page.locator('#matchup-team').get_by_text(HOME).click()
    page.wait_for_function(
        '''() => {
            const cell = document.querySelector('#matchup-grid .ag-cell[col-id="Lineup"]');
            return cell && cell.innerText.replace(/\\s+/g, ' ').trim() === 'Lin-Wu';
        }''',
        timeout=20000,
    )
    assert _matchup_lineup(page, 0) == 'Lin-Wu'
    assert _matchup_lineup(page, 1) == 'Chen-Liu'

    page.set_viewport_size({'width': 375, 'height': 812})
    page.wait_for_timeout(400)
    shown = page.evaluate(
        '''() => {
            const tab = [...document.querySelectorAll('[role="tab"]')].find(
                (node) => (node.textContent || '').includes('Matchups')
            );
            const report = document.getElementById('report-tab');
            return {
                matchups: tab ? getComputedStyle(tab).display : 'missing',
                report: report ? getComputedStyle(report).display : 'missing',
            };
        }'''
    )
    assert shown['matchups'] != 'none'
    assert shown['report'] == 'none'
    assert _matchup_lineup(page, 0) == 'Lin-Wu'


def _marked_box_payload(mode):
    import io

    import pandas as pd

    import app  # noqa: F401
    from pages.game import _box_payload
    from tests.e2e.fixtures import HOME, FakeReport, _player_frame, _split

    class _Marked(FakeReport):
        def __init__(self, minute_mode):
            self.minute_mode = minute_mode

        def get_player_stats_json_dict(self):
            payload = super().get_player_stats_json_dict()
            home = pd.read_json(io.StringIO(payload[HOME]), orient='split')
            extra = _player_frame('DnpLive', False, 1).astype(object)
            extra.loc[0, '#'] = 99
            if self.minute_mode == 'dnp':
                extra.loc[0, 'Min'] = 'DNP'
                extra.loc[0, '2M'] = ''
                extra.loc[0, 'PTS'] = ''
            else:
                extra.loc[0, 'Min'] = '5:00'
                extra.loc[0, '2M'] = 1
                extra.loc[0, 'PTS'] = 2
            payload[HOME] = _split(pd.concat([home, extra], ignore_index=True))
            return payload

    return _box_payload(_Marked(mode), FINISHED_ID)


def _push_box_store(page, payload):
    page.evaluate(
        '''(payload) => window.dash_clientside.set_props('bs_store', {data: payload})''',
        payload,
    )


def test_box_score_dnp_span_clears_when_minutes_arrive(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    _select_tab(page, 'Box Score')
    page.locator('#bs-player-grid-1 .ag-header-cell[col-id="PTS"]').wait_for(timeout=20000)
    page.locator('#bs-player-title-1').filter(has_text=HOME).wait_for(timeout=20000)
    page.locator('#bs-player-grid-1 .ag-header-cell[col-id="PTS"]').click()
    page.wait_for_function(
        '''() => document.querySelector('#bs-player-grid-1 .ag-header-cell[col-id="PTS"]')?.getAttribute('aria-sort') === 'descending' '''
    )
    page.evaluate(
        '''() => window.dash_clientside.set_props('interval-component', {disabled: true})'''
    )
    page.evaluate(
        '''() => {
            window.__bsDnpLiveParts = () => {
                const player = [...document.querySelectorAll('#bs-player-grid-1 .ag-cell[col-id="Player"]')]
                    .find((cell) => (cell.innerText || '').includes('DnpLive'));
                const host = player && player.closest('.ag-row');
                const rowId = host ? host.getAttribute('row-id') : null;
                const rows = rowId
                    ? [...document.querySelectorAll('#bs-player-grid-1 .ag-row')]
                        .filter((node) => node.getAttribute('row-id') === rowId)
                    : [];
                return {
                    min: rows.map((node) => node.querySelector('.ag-cell[col-id="Min"]')).find(Boolean) || null,
                    makes: rows.map((node) => node.querySelector('.ag-cell[col-id="2M"]')).find(Boolean) || null,
                };
            };
        }'''
    )
    held = page.evaluate(
        '''() => {
            const header = document.querySelector('#bs-player-grid-1 .ag-header-cell[col-id="Min"]');
            const host = document.querySelector('#bs-player-grid-1 .ag-center-cols-viewport');
            const max = host.scrollWidth - host.clientWidth;
            host.scrollLeft = Math.min(36, Math.max(0, max));
            window.__bsMinHeader = header;
            return {
                width: header.getBoundingClientRect().width,
                scroll: host.scrollLeft,
            };
        }'''
    )
    _push_box_store(page, _marked_box_payload('dnp'))
    page.locator('#bs-player-grid-1 .ag-cell[col-id="Player"]').filter(has_text='DnpLive').wait_for(
        timeout=20000,
    )
    spanned_row = page.evaluate(
        '''() => {
            const parts = window.__bsDnpLiveParts();
            const header = document.querySelector('#bs-player-grid-1 .ag-header-cell[col-id="Min"]');
            return {
                min: parts.min ? parts.min.innerText.trim() : null,
                width: parts.min ? parts.min.getBoundingClientRect().width : 0,
                header: header ? header.getBoundingClientRect().width : 0,
                makes: !!parts.makes,
            };
        }'''
    )
    assert spanned_row['min'] == 'DNP', spanned_row
    assert spanned_row['width'] > spanned_row['header'] + 24, spanned_row
    assert spanned_row['makes'] is False
    spanned = page.evaluate(
        '''(held) => {
            const header = document.querySelector('#bs-player-grid-1 .ag-header-cell[col-id="Min"]');
            const host = document.querySelector('#bs-player-grid-1 .ag-center-cols-viewport');
            return {
                sameHeader: header === window.__bsMinHeader,
                width: header.getBoundingClientRect().width,
                scroll: host.scrollLeft,
                sort: document.querySelector('#bs-player-grid-1 .ag-header-cell[col-id="PTS"]')?.getAttribute('aria-sort'),
            };
        }''',
        held,
    )
    assert spanned['sameHeader'] is True
    assert abs(spanned['width'] - held['width']) <= 1
    assert spanned['scroll'] == held['scroll']
    assert spanned['sort'] == 'descending'
    _push_box_store(page, _marked_box_payload('time'))
    page.wait_for_function(
        '''() => {
            const parts = window.__bsDnpLiveParts();
            return !!(
                parts.min
                && parts.min.innerText.trim() === '5:00'
                && parts.makes
            );
        }''',
        timeout=20000,
    )
    painted = page.evaluate(
        '''() => {
            const parts = window.__bsDnpLiveParts();
            const style = getComputedStyle(parts.min);
            const header = document.querySelector('#bs-player-grid-1 .ag-header-cell[col-id="Min"]');
            const host = document.querySelector('#bs-player-grid-1 .ag-center-cols-viewport');
            return {
                makes: parts.makes.innerText.trim(),
                color: style.color,
                weight: style.fontWeight,
                spacing: style.letterSpacing,
                sameHeader: header === window.__bsMinHeader,
                width: header.getBoundingClientRect().width,
                scroll: host.scrollLeft,
                sort: document.querySelector('#bs-player-grid-1 .ag-header-cell[col-id="PTS"]')?.getAttribute('aria-sort'),
                wider: parts.min.getBoundingClientRect().width > header.getBoundingClientRect().width + 24,
            };
        }'''
    )
    assert painted['makes'] == '1'
    assert painted['color'] != 'rgb(148, 163, 184)'
    assert painted['weight'] == '400'
    assert painted['spacing'] in ('normal', '0px')
    assert painted['wider'] is False
    assert painted['sameHeader'] is True
    assert abs(painted['width'] - held['width']) <= 1
    assert painted['scroll'] == held['scroll']
    assert painted['sort'] == 'descending'
    _push_box_store(page, _marked_box_payload('dnp'))
    page.wait_for_function(
        '''() => {
            const parts = window.__bsDnpLiveParts();
            const header = document.querySelector('#bs-player-grid-1 .ag-header-cell[col-id="Min"]');
            if (!parts.min || !header) return false;
            return parts.min.innerText.trim() === 'DNP'
                && parts.min.getBoundingClientRect().width > header.getBoundingClientRect().width + 24
                && !parts.makes;
        }''',
        timeout=20000,
    )


def test_team_stats_game_logs_tab(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/team-stats', wait_until='domcontentloaded')
    _wait(page, '#ts-tabs')
    _wait(page, '#ts-body .braves-clean-table')

    tab_labels = page.evaluate(
        '''() => [...document.querySelectorAll('#ts-tabs [role="tab"]')]
            .map((tab) => (tab.innerText || '').replace(/\\s+/g, ' ').trim())'''
    )
    assert tab_labels == ['Box Score', 'Game Logs', 'Rotation', 'Shot Chart', 'Lineup Stats', 'Matchups']

    _select_tab(page, 'Game Logs')
    page.locator('#ts-game-logs').get_by_text('Select a team.').wait_for(state='visible', timeout=15000)
    assert page.locator('#ts-show-opp').is_visible() is True

    page.locator('#ts-team').click()
    page.get_by_role('option', name=HOME, exact=True).click()
    page.locator('#ts-game-logs a.ts-game-log-date-link').first.wait_for(state='visible', timeout=20000)

    state = page.evaluate(
        '''() => {
            const gl = document.getElementById('ts-game-logs');
            const tables = [...gl.querySelectorAll('.braves-clean-table')];
            const last = tables[tables.length - 1];
            const headTexts = [...last.querySelectorAll('thead th')].map((th) => th.innerText.trim());
            const mainRow = last.querySelector('tbody tr.braves-clean-row:not(.braves-opp-row)');
            const oppRow = last.querySelector('tbody tr.braves-opp-row');
            const swInput = document.querySelector('#ts-show-opp input') || document.getElementById('ts-show-opp');
            const link = last.querySelector('a.ts-game-log-date-link');
            return {
                tableCount: tables.length,
                headHasDate: headTexts.includes('DATE'),
                headHasTeam: headTexts.includes('TEAM'),
                headHasOpp: headTexts.includes('OPP'),
                headHasGp: headTexts.includes('GP'),
                dateText: link ? link.innerText.trim() : '',
                dateHref: link ? link.getAttribute('href') : '',
                mainCells: [...mainRow.querySelectorAll('td')].map((td) => td.innerText.trim()),
                oppDisplay: oppRow ? getComputedStyle(oppRow).display : '',
                swDisabled: !!swInput.disabled,
                swChecked: !!swInput.checked,
            };
        }'''
    )
    assert state['tableCount'] == 4
    assert state['headHasDate'] is True
    assert state['headHasTeam'] is True
    assert state['headHasOpp'] is True
    assert state['headHasGp'] is False
    assert state['dateText'] == '2026-01-15'
    assert state['dateHref'] == f'/game/plg/{FINISHED_ID}'
    assert state['mainCells'][:4] == ['2026-01-15', HOME, f'vs {AWAY}', '200:00']
    assert state['mainCells'][-1] == '88'
    assert state['oppDisplay'] == 'none'
    assert state['swDisabled'] is False
    assert state['swChecked'] is False

    # Toggle Show Opp on in Game Logs without reloading
    page.locator('#ts-show-opp').click()
    page.wait_for_function(
        '''() => {
            const opp = document.querySelector('#ts-game-logs tr.braves-opp-row');
            return opp && getComputedStyle(opp).display !== 'none';
        }''',
        timeout=10000,
    )
    opp_info = page.evaluate(
        '''() => {
            const tables = [...document.querySelectorAll('#ts-game-logs .braves-clean-table')];
            const opp = tables[tables.length - 1].querySelector('tr.braves-opp-row');
            const cells = [...opp.querySelectorAll('td')];
            return {
                texts: cells.map((td) => td.innerText.trim()),
                bg: getComputedStyle(cells[1]).backgroundColor,
                align: getComputedStyle(cells[1]).textAlign,
            };
        }'''
    )
    assert opp_info['texts'][:4] == ['', 'Opp', '', '']
    assert opp_info['texts'][-1] == '79'
    assert opp_info['bg'] == 'rgb(241, 245, 249)'
    assert opp_info['align'] == 'right'

    # Toggle Show Opp back off, switch to Box Score (locked on), then return to Game Logs (unlocked off)
    page.locator('#ts-show-opp').click()
    page.wait_for_function(
        '''() => {
            const opp = document.querySelector('#ts-game-logs tr.braves-opp-row');
            return opp && getComputedStyle(opp).display === 'none';
        }''',
        timeout=10000,
    )
    _select_tab(page, 'Box Score')
    page.wait_for_function(
        '''() => {
            const el = document.querySelector('#ts-show-opp input') || document.getElementById('ts-show-opp');
            return !!(el && el.disabled && el.checked);
        }''',
        timeout=10000,
    )
    _select_tab(page, 'Game Logs')
    page.wait_for_function(
        '''() => {
            const el = document.querySelector('#ts-show-opp input') || document.getElementById('ts-show-opp');
            return !!(el && !el.disabled && !el.checked);
        }''',
        timeout=10000,
    )

    # Period chip filters Game Logs
    page.locator('#ts-period').get_by_text('1Q', exact=True).click()
    page.wait_for_function(
        '''() => {
            const tables = [...document.querySelectorAll('#ts-game-logs .braves-clean-table')];
            const row = tables[tables.length - 1]?.querySelector('tbody tr.braves-clean-row:not(.braves-opp-row)');
            const cells = row ? [...row.querySelectorAll('td')] : [];
            return cells.length > 0 && cells[cells.length - 1].innerText.trim() === '24';
        }''',
        timeout=15000,
    )

    # Click DATE header sort
    page.locator('#ts-game-logs th button.ts-sort-hit', has_text='DATE').first.click()
    page.wait_for_function(
        '''() => !!document.querySelector('#ts-game-logs th button.ts-sort-hit.is-desc')''',
        timeout=10000,
    )

    # Mobile 375px split labels & sticky DATE + 2-row 3-column tabs
    page.set_viewport_size({'width': 375, 'height': 812})
    page.wait_for_timeout(300)
    mobile = page.evaluate(
        '''() => {
            const gl = document.getElementById('ts-game-logs');
            const tables = [...gl.querySelectorAll('.braves-clean-table')];
            const last = tables[tables.length - 1];
            const firstRow = last.querySelector('tbody tr.braves-clean-row:not(.braves-opp-row)');
            const splits = firstRow ? [...firstRow.querySelectorAll('.ts-team-label.is-split')] : [];
            return {
                overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 4,
                splitCount: splits.length,
                teamLines: splits[0] ? [
                    splits[0].querySelector('.ts-team-line1')?.innerText.trim(),
                    splits[0].querySelector('.ts-team-line2')?.innerText.trim(),
                ] : [],
                oppLines: splits[1] ? [
                    splits[1].querySelector('.ts-team-line1')?.innerText.trim(),
                    splits[1].querySelector('.ts-team-line2')?.innerText.trim(),
                ] : [],
            };
        }'''
    )
    assert mobile['overflow'] is False
    assert mobile['splitCount'] == 2
    assert mobile['teamLines'] == ['Taipei Fubon', 'Braves']
    assert mobile['oppLines'] == ['vs Formosa', 'Dreamers']

    # Clicking DATE navigates to the game page
    page.locator('#ts-game-logs a.ts-game-log-date-link').first.click()
    page.wait_for_url(f'**/game/plg/{FINISHED_ID}', timeout=15000)


def test_pregame_pending_roster_view_transition_and_confirmed_poll_stop(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})

    # 1. Pre-tipoff PENDING fixture shows Minimal Roster view and hides all 7 game tab wrappers
    page.goto(e2e_server + f'/game/plg/{PENDING_ID}', wait_until='domcontentloaded')
    page.locator('#wrap-pregame .pregame-roster-card').first.wait_for(state='visible', timeout=20000)
    assert page.locator('#wrap-pregame .pregame-roster-card').count() == 2
    assert page.locator('#game-tabs-shell').is_visible() is False
    pregame_text = page.locator('#wrap-pregame').inner_text()
    assert 'Tip-off pending' in pregame_text
    assert 'STARTERS' in pregame_text.upper()
    assert 'BENCH' in pregame_text.upper()
    assert '#None' not in pregame_text
    assert page.evaluate("() => document.body.getAttribute('data-game-poll-active')") == '1'

    # 1b. PENDING fixture whose summary/live reports periodId=1 with unmoved PT12M00S stays pregame
    page.goto(e2e_server + f'/game/plg/{PENDING_UNMOVED_ID}', wait_until='domcontentloaded')
    page.locator('#wrap-pregame .pregame-roster-card').first.wait_for(state='visible', timeout=20000)
    assert page.locator('#wrap-pregame .pregame-roster-card').count() == 2
    assert page.locator('#game-tabs-shell').is_visible() is False
    assert 'Tip-off pending' in page.locator('#wrap-pregame').inner_text()
    assert page.evaluate("() => document.body.getAttribute('data-game-poll-active')") == '1'

    # 2. PENDING fixture whose summary/live reports moved Q1 clock (PT11M50S) transitions to 6-tab live view
    page.goto(e2e_server + f'/game/plg/{PENDING_LIVE_ID}', wait_until='domcontentloaded')
    page.locator('#pane-bs table').first.wait_for(state='visible', timeout=20000)
    assert page.locator('#game-tabs-shell').is_visible() is True
    assert page.locator('#wrap-pregame').is_visible() is False
    assert page.locator('#report-tab').is_visible() is False

    # 3. Settled CONFIRMED game disables polling (data-game-poll-active="0")
    page.goto(e2e_server + f'/game/plg/{FINISHED_2_ID}', wait_until='domcontentloaded')
    page.locator('#pane-bs table').first.wait_for(state='visible', timeout=20000)
    page.wait_for_function(
        "() => document.body.getAttribute('data-game-poll-active') === '0'",
        timeout=10000,
    )


def test_team_stats_warm_tab_revisit_zero_requests_and_admin_refresh(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/team-stats', wait_until='domcontentloaded')
    _wait(page, '#ts-tabs')
    _wait(page, '#ts-body .braves-clean-table')

    # Background polling interval removed; admin Refresh visible on latest season (2026-27)
    assert page.locator('#ts-interval').count() == 0
    assert page.locator('#ts-admin-refresh').is_visible() is True

    # Select a team and warm Game Logs once
    page.locator('#ts-team').click()
    page.get_by_role('option', name=HOME, exact=True).click()
    _select_tab(page, 'Game Logs')
    page.locator('#ts-game-logs a.ts-game-log-date-link').first.wait_for(state='visible', timeout=20000)

    # Warm revisits between Box Score and Game Logs fire zero /_dash-update-component requests
    dash_requests = []

    def _on_request(req):
        if '/_dash-update-component' in req.url:
            dash_requests.append(req.post_data or '')

    page.on('request', _on_request)
    try:
        _select_tab(page, 'Box Score')
        page.wait_for_timeout(400)
        _select_tab(page, 'Game Logs')
        page.wait_for_timeout(400)
        _select_tab(page, 'Box Score')
        page.wait_for_timeout(400)
    finally:
        page.remove_listener('request', _on_request)

    assert dash_requests == []

    # Historical season hides Refresh; returning to latest season shows it again
    page.locator('#ts-season').click()
    page.get_by_role('option', name='2025-26', exact=True).click()
    page.wait_for_function(
        """() => {
            const el = document.getElementById('ts-refresh-wrap');
            return !!el && getComputedStyle(el).display === 'none';
        }""",
        timeout=15000,
    )
    assert page.locator('#ts-admin-refresh').is_visible() is False

    page.locator('#ts-season').click()
    page.get_by_role('option', name='2026-27', exact=True).click()
    page.wait_for_function(
        """() => {
            const el = document.getElementById('ts-refresh-wrap');
            return !!el && getComputedStyle(el).display !== 'none';
        }""",
        timeout=15000,
    )
    assert page.locator('#ts-admin-refresh').is_visible() is True

    # Clicking Refresh re-renders cleanly
    page.locator('#ts-admin-refresh').click()
    _wait(page, '#ts-body .braves-clean-table')


def test_home_utc_idle_polling_gate_plg_vs_easl(page, e2e_server):
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    _wait(page, '#home-game-list a')

    # Default PLG schedule has IN_PROGRESS and PENDING games -> active polling
    page.wait_for_function(
        "() => document.body.getAttribute('data-home-poll-active') === '1'",
        timeout=10000,
    )

    # EASL schedule has only CONFIRMED + far-future DRAFT games -> idle polling disabled
    page.locator('#home-league').get_by_text('EASL', exact=True).click()
    page.wait_for_function(
        "() => document.body.innerText.includes('TBD')",
        timeout=15000,
    )
    page.wait_for_function(
        "() => document.body.getAttribute('data-home-poll-active') === '0'",
        timeout=10000,
    )
