# -*- coding: utf-8 -*-
from tests.e2e.auth_env import E2E_EMAIL


def test_authenticated_home_and_account_menu(page, e2e_server):
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    assert '/login' not in page.url

    header = page.locator('header.app-navbar')
    header.wait_for(state='visible', timeout=15000)
    box = header.bounding_box()
    assert box is not None and round(box['height']) == 60

    account_btn = page.get_by_role('button', name='Account', exact=True)
    account_btn.wait_for(state='visible', timeout=15000)
    account_btn.locator('svg').wait_for(state='visible', timeout=15000)
    box = account_btn.bounding_box()
    assert box is not None
    assert round(box['width']) == 34
    assert round(box['height']) == 34
    styles = account_btn.evaluate(
        "el => { const cs = getComputedStyle(el); "
        "return { pad: cs.paddingTop, lh: cs.lineHeight, "
        "border: cs.borderTopWidth, radius: cs.borderTopLeftRadius, bg: cs.backgroundColor }; }"
    )
    assert styles['pad'] == '0px'
    assert styles['lh'] == '0px'
    assert styles['border'] == '1px'
    assert styles['radius'] == '999px'
    assert styles['bg'] == 'rgb(248, 250, 252)'
    icon = account_btn.locator('.app-account-icon')
    assert icon.get_attribute('aria-hidden') == 'true'
    assert account_btn.locator('svg').count() == 1
    svg_box = account_btn.locator('svg').bounding_box()
    assert svg_box is not None and round(svg_box['width']) == 20 and round(svg_box['height']) == 20

    account_btn.click()
    dropdown = page.locator('.app-account-dropdown')
    dropdown.wait_for(state='visible', timeout=10000)
    assert E2E_EMAIL in dropdown.inner_text()
    assert dropdown.locator('.app-account-divider').count() == 1
    admin_link = dropdown.locator('.app-account-admin')
    assert admin_link.inner_text().strip() == 'Admin'
    admin_link.locator('svg').wait_for(state='visible', timeout=10000)
    assert admin_link.locator('svg').count() == 1
    logout_btn = dropdown.locator('form[action="/logout"][method="post"] button.app-account-logout')
    assert logout_btn.inner_text().strip() == 'Logout'
    logout_btn.locator('svg').wait_for(state='visible', timeout=10000)
    assert logout_btn.locator('svg').count() == 1


def test_authenticated_admin_page(page, e2e_server):
    page.goto(e2e_server + '/admin', wait_until='domcontentloaded')
    body = page.locator('.app-main-content')
    body.wait_for(state='visible', timeout=15000)
    page.get_by_text('Allowlist', exact=False).wait_for(state='visible', timeout=15000)
    assert "You don't have access to this page." not in body.inner_text()


def test_anonymous_redirects_to_login(context, page, e2e_server):
    context.clear_cookies()
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    assert '/login' in page.url
    btn = page.get_by_role('button', name='Continue with Google')
    btn.wait_for(state='visible', timeout=10000)

    styles = btn.evaluate(
        "el => { const cs = getComputedStyle(el); "
        "return { bg: cs.backgroundColor, borderTop: cs.borderTopColor, "
        "borderRight: cs.borderRightColor, borderBottom: cs.borderBottomColor, "
        "borderLeft: cs.borderLeftColor }; }"
    )
    assert styles['bg'] == 'rgb(255, 255, 255)'
    for side in ('borderTop', 'borderRight', 'borderBottom', 'borderLeft'):
        assert styles[side] == 'rgb(116, 119, 117)'

    btn_box = btn.bounding_box()
    assert btn_box is not None and btn_box['height'] == 40

    svg_box = btn.locator('svg').bounding_box()
    assert svg_box is not None and svg_box['width'] == 20 and svg_box['height'] == 20


def test_logout_posts_and_lands_on_login(page, e2e_server):
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    account_btn = page.get_by_role('button', name='Account', exact=True)
    account_btn.wait_for(state='visible', timeout=15000)
    account_btn.click()

    logout_btn = page.locator('form[action="/logout"][method="post"] button.app-account-logout')
    logout_btn.wait_for(state='visible', timeout=10000)
    logout_btn.click()

    page.wait_for_url('**/login*', timeout=10000)
    page.get_by_role('button', name='Continue with Google').wait_for(state='visible', timeout=10000)


def test_member_hides_report_tab_on_desktop(context, page, e2e_server):
    import time
    from auth.cookie import COOKIE_NAME, sign_session
    from tests.e2e.auth_env import E2E_SESSION_SECRET
    from tests.e2e.fixtures import FINISHED_ID

    member_email = 'member-report@example.com'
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
        {
            'email': member_email,
            'role': 'member',
            'issued_at': int(time.time()),
        },
        E2E_SESSION_SECRET,
    )
    context.add_cookies([{
        'name': COOKIE_NAME,
        'value': token,
        'url': e2e_server,
        'httpOnly': True,
        'sameSite': 'Lax',
    }])

    page.set_viewport_size({'width': 1400, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    page.locator('#pane-bs table').first.wait_for(state='attached', timeout=20000)
    page.wait_for_timeout(600)
    assert page.locator('#report-tab').is_visible() is False
    assert page.locator('.app-page-link.app-section-on-off').count() == 0


def test_offline_routes_stub_iconify_and_block_external(page, e2e_server):
    page.goto(e2e_server + '/', wait_until='domcontentloaded')
    page.locator('header.app-navbar').wait_for(state='visible', timeout=15000)

    with page.expect_response('https://api.iconify.design/**') as iconify_resp:
        res = page.evaluate(
            """async () => {
                const checkIconify = async (url) => {
                    const resp = await fetch(url, { mode: 'cors' });
                    return {
                        status: resp.status,
                        respType: resp.type,
                        body: await resp.json(),
                    };
                };
                const primary = await checkIconify('https://api.iconify.design/tabler.json?icons=user-circle,settings');
                const simplesvg = await checkIconify('https://api.simplesvg.com/mdi.json?icons=home');
                const unisvg = await checkIconify('https://api.unisvg.com/mdi.json?icons=home');
                let blocked = false;
                try {
                    await fetch('https://example.invalid/ping');
                } catch (err) {
                    blocked = true;
                }
                return { primary, simplesvg, unisvg, blocked };
            }"""
        )

    assert iconify_resp.value.all_headers().get('access-control-allow-origin') == '*'
    assert res['primary']['status'] == 200
    assert res['primary']['respType'] == 'cors'
    assert res['primary']['body']['prefix'] == 'tabler'
    assert 'user-circle' in res['primary']['body']['icons']
    assert 'settings' in res['primary']['body']['icons']
    assert res['simplesvg']['status'] == 200
    assert 'home' in res['simplesvg']['body']['icons']
    assert res['unisvg']['status'] == 200
    assert 'home' in res['unisvg']['body']['icons']
    assert res['blocked'] is True
