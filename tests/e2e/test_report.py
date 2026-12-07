import time

import pytest

from tests.e2e.fixtures import AWAY, FINISHED_ID, HOME, REPORT_HOME_PLAYERS


def _wait(page, selector, timeout=30000):
    page.wait_for_selector(selector, timeout=timeout)


def _set_game_tab(page, value):
    page.evaluate('window.scrollTo(0, 0)')
    page.evaluate(
        '''(value) => {
            if (window.dash_clientside && typeof window.dash_clientside.set_props === 'function') {
                window.dash_clientside.set_props('tabs', {value: value});
            }
        }''',
        value,
    )


def _select_game_tab(page, name, wrap_id):
    tab_value = {
        'wrap-bs': 'tab-bs',
        'wrap-report': 'tab-report',
        'wrap-pbp': 'tab-pbp',
        'wrap-rotation': 'tab-rotation',
        'wrap-shot-chart': 'tab-shot-chart',
        'wrap-lineup': 'tab-lineup',
        'wrap-matchups': 'tab-matchups',
    }.get(wrap_id, 'tab-bs')
    for _ in range(8):
        _set_game_tab(page, tab_value)
        try:
            page.locator('[role="tab"]').filter(has_text=name).first.click(
                force=True, timeout=1500,
            )
        except Exception:
            page.evaluate(
                '''(label) => {
                    const tab = [...document.querySelectorAll('[role="tab"]')].find(
                        (node) => (node.textContent || '').includes(label)
                    );
                    if (tab) {
                        tab.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true}));
                    }
                }''',
                name,
            )
        time.sleep(0.4)
        if page.locator(f'#{wrap_id}').is_visible():
            return
    page.evaluate(
        '''(wrapId) => {
            const wraps = ['wrap-bs', 'wrap-rotation', 'wrap-shot-chart', 'wrap-lineup', 'wrap-matchups', 'wrap-pbp', 'wrap-report'];
            wraps.forEach((id) => {
                const el = document.getElementById(id);
                if (el) {
                    el.style.display = id === wrapId ? 'block' : 'none';
                }
            });
        }''',
        wrap_id,
    )


def _open_report(page, e2e_server):
    page.set_viewport_size({'width': 1400, 'height': 900})
    page.goto(e2e_server + f'/game/plg/{FINISHED_ID}', wait_until='domcontentloaded')
    _wait(page, '.game-info-banner')
    page.locator('#pane-bs table').first.wait_for(state='attached', timeout=20000)
    page.locator('#report-tab').wait_for(state='visible', timeout=20000)
    for _ in range(8):
        _set_game_tab(page, 'tab-report')
        try:
            page.locator('#report-tab').click(force=True, timeout=2000)
        except Exception:
            pass
        if page.locator('#wrap-report').is_visible() and page.locator('#report-workspace').count():
            break
        time.sleep(0.4)
    page.locator('#report-workspace').wait_for(state='attached', timeout=20000)
    page.locator('#wrap-report').wait_for(state='visible', timeout=20000)
    page.locator('#report-papers .report-js-table').first.wait_for(state='attached', timeout=30000)
    page.evaluate(
        '''() => {
            const cancel = document.getElementById('report-dialog-cancel');
            if (cancel) cancel.click();
        }'''
    )


def _confirm_pdf_crop_if_shown(page):
    try:
        page.wait_for_function(
            '''() => {
                const ok = document.getElementById('report-dialog-ok');
                return !!(ok && ok.offsetParent && (ok.innerText || '').trim() === 'Export');
            }''',
            timeout=8000,
        )
        page.locator('#report-dialog-ok').click()
    except Exception:
        pass


def test_report_note_and_pdf_export(page, e2e_server):
    _open_report(page, e2e_server)
    note = page.locator('#report-papers [data-text-block]').first
    note.wait_for(state='attached', timeout=20000)
    assert note.get_attribute('contenteditable') == 'true'
    note.click()
    width_before = page.evaluate(
        '''() => {
            const item = document.querySelector('#report-papers [data-text-block]')
                .closest('.grid-stack-item');
            return parseInt(item.getAttribute('gs-w') || item.getAttribute('data-w') || '0', 10);
        }'''
    )
    page.keyboard.type('Scout note')
    assert 'Scout note' in (note.inner_text() or '')
    width_after = page.evaluate(
        '''() => {
            const item = document.querySelector('#report-papers [data-text-block]')
                .closest('.grid-stack-item');
            return parseInt(item.getAttribute('gs-w') || item.getAttribute('data-w') || '0', 10);
        }'''
    )
    assert width_after == width_before
    assert width_after == 6

    with page.expect_download(timeout=60000) as download_info:
        page.locator('#btn-export-pdf').click()
        _confirm_pdf_crop_if_shown(page)
    download = download_info.value
    assert download.suggested_filename.endswith('.pdf')


def test_report_pdf_keeps_last_note_line(page, e2e_server):
    from pypdf import PdfReader

    _open_report(page, e2e_server)
    page.evaluate(
        '''() => {
            const note = document.querySelector('#report-papers [data-text-block]');
            note.innerHTML = '<p>Alpha scout line</p><p>Bravo scout line</p><p>ZedLastNoteLine</p>';
            note.dispatchEvent(new Event('input', { bubbles: true }));
            const item = note.closest('.grid-stack-item');
            const grid = item.closest('.report-grid').gridstack;
            const minH = parseInt(item.getAttribute('data-min-h') || '1', 10);
            if (grid) {
                grid.update(item, { h: Math.max(1, minH), minH: Math.max(1, minH) });
            }
        }'''
    )
    note = page.locator('#report-papers [data-text-block]').first
    assert 'ZedLastNoteLine' in (note.inner_text() or '')

    with page.expect_download(timeout=60000) as download_info:
        page.locator('#btn-export-pdf').click()
        _confirm_pdf_crop_if_shown(page)
    reader = PdfReader(str(download_info.value.path()))
    text = '\n'.join((pdf_page.extract_text() or '') for pdf_page in reader.pages)
    assert 'ZedLastNoteLine' in text


def test_report_page_one_half_tables_and_side_note(page, e2e_server):
    _open_report(page, e2e_server)
    geom = page.evaluate(
        '''() => {
            const paper = document.querySelector('#report-papers .report-paper');
            const score = paper.querySelector('[data-table-key="score_group"]')
                && paper.querySelector('[data-table-key="score_group"]').closest('.grid-stack-item');
            const four = paper.querySelector('[data-table-key="t_adv_df"]')
                && paper.querySelector('[data-table-key="t_adv_df"]').closest('.grid-stack-item');
            const note = paper.querySelector('[data-text-block]')
                && paper.querySelector('[data-text-block]').closest('.grid-stack-item');
            const attr = (el, name) => parseInt(el.getAttribute(name) || '0', 10);
            return {
                scoreW: score ? attr(score, 'gs-w') || attr(score, 'data-w') : 0,
                fourW: four ? attr(four, 'gs-w') || attr(four, 'data-w') : 0,
                noteX: note ? attr(note, 'gs-x') || attr(note, 'data-x') : -1,
                noteW: note ? attr(note, 'gs-w') || attr(note, 'data-w') : 0,
            };
        }'''
    )
    assert geom['scoreW'] == 6
    assert geom['fourW'] == 6
    assert geom['noteX'] == 6
    assert geom['noteW'] == 6


def test_report_table_block_hugs_table_not_viewport(page, e2e_server):
    _open_report(page, e2e_server)
    geom = page.evaluate(
        '''() => {
            const item = document.querySelector(
                '#report-papers .grid-stack-item[data-block-type="builtin_table"]'
            );
            if (!item) {
                return { missing: true };
            }
            const table = item.querySelector('.report-js-table');
            const title = item.querySelector('.report-block-title-row');
            const ir = item.getBoundingClientRect();
            const tableH = table ? table.getBoundingClientRect().height : 0;
            const titleH = title ? title.getBoundingClientRect().height : 0;
            const gsH = parseInt(item.getAttribute('gs-h') || item.getAttribute('data-h') || '0', 10);
            return {
                missing: false,
                blockH: ir.height,
                contentH: titleH + tableH,
                viewportH: window.innerHeight,
                gsH: gsH,
            };
        }'''
    )
    assert not geom.get('missing')
    assert geom['contentH'] > 20
    assert geom['blockH'] < geom['viewportH'] * 0.45
    assert geom['gsH'] < 24
    assert geom['blockH'] - geom['contentH'] <= 48


def test_report_pdf_clip_skips_cells_outside_block(page, e2e_server):
    _open_report(page, e2e_server)
    verdict = page.evaluate(
        '''() => {
            const fn = window.splashboardReport && window.splashboardReport.boxOutsideClip;
            if (!fn) return { missing: true };
            const clip = { x: 0, y: 40, w: 210, h: 80 };
            const tiny = { x: 0, y: 0, w: 0.5, h: 80 };
            return {
                missing: false,
                inside: fn({ x: 10, y: 50, w: 20, h: 10 }, clip),
                below: fn({ x: 10, y: 120, w: 20, h: 10 }, clip),
                above: fn({ x: 10, y: 0, w: 20, h: 10 }, clip),
                right: fn({ x: 210, y: 50, w: 20, h: 10 }, clip),
                tiny: fn({ x: 10, y: 50, w: 20, h: 10 }, tiny),
            };
        }'''
    )
    assert not verdict.get('missing')
    assert verdict['inside'] is False
    assert verdict['below'] is True
    assert verdict['above'] is True
    assert verdict['right'] is True
    assert verdict['tiny'] is False


def test_report_page_four_away_lineup_stays_above_home(page, e2e_server):
    _open_report(page, e2e_server)
    _hydrate_report_page(page, 3)
    page.locator('#report-paper-page-4 .report-js-table').first.wait_for(
        state='attached', timeout=20000,
    )
    order = page.evaluate(
        '''() => {
            const paper = document.getElementById('report-paper-page-4');
            const items = [...paper.querySelectorAll('.grid-stack-item[data-block-type="builtin_table"]')];
            if (items.length < 2) return { ok: false };
            const home = items.find((el) => (el.getAttribute('data-table-key') || '') === 'lineup_home');
            const away = items.find((el) => (el.getAttribute('data-table-key') || '') === 'lineup_away');
            if (!home || !away) return { ok: false };
            const hy = (home.gridstackNode && home.gridstackNode.y) || 0;
            const ay = (away.gridstackNode && away.gridstackNode.y) || 0;
            const ah = (away.gridstackNode && away.gridstackNode.h) || 0;
            return {
                ok: true,
                homeY: hy,
                awayY: ay,
                awayH: ah,
                homeH: home.gridstackNode && home.gridstackNode.h,
            };
        }'''
    )
    assert order['ok'] is True
    assert order['homeH'] > 8, order
    assert order['awayY'] < order['homeY'], order
    assert order['homeY'] == order['awayY'] + order['awayH'], order
    fit = page.evaluate(
        '''() => {
            const paper = document.getElementById('report-paper-page-4');
            const home = paper.querySelector('.grid-stack-item[data-table-key="lineup_home"]');
            const last = home && home.querySelector('tbody tr:last-child');
            const box = home && home.querySelector('.grid-stack-item-content');
            if (!last || !box) return { ok: false };
            const lr = last.getBoundingClientRect();
            const br = box.getBoundingClientRect();
            return { ok: true, lastBottom: lr.bottom, boxBottom: br.bottom, delta: lr.bottom - br.bottom };
        }'''
    )
    assert fit['ok'] is True
    assert fit['delta'] <= 1, fit


def test_report_player_zero_made_shows_zero_pct(page, e2e_server):
    _open_report(page, e2e_server)
    _hydrate_report_page(page, 2)
    page.wait_for_timeout(800)
    text = page.locator('#report-paper-page-3').inner_text()
    assert '.600' in text
    assert '1.000' in text
    assert '4\t.000' in text
    assert '0.0%' in text
    assert 'Player Stats' in text
    jersey = page.evaluate(
        '''() => {
            const table = document.querySelector(
                '#report-paper-page-3 .grid-stack-item[data-table-key="p_df_home"] .report-js-table'
            );
            if (!table) return { ok: false };
            const row = [...table.querySelectorAll('tbody tr')].find((tr) =>
                (tr.innerText || '').includes('HuangBo')
            );
            if (!row) return { ok: false };
            const cells = [...row.querySelectorAll('td')].map((td) => (td.textContent || '').trim());
            return { ok: true, jersey: cells[0], bs: cells[20], pts: cells[23] };
        }'''
    )
    assert jersey['ok'] is True, jersey
    assert jersey['jersey'] == '0', jersey
    assert jersey['bs'] == '', jersey
    assert jersey['pts'] == '10', jersey


def test_report_player_stats_includes_summary_rows_and_pdf_text(page, e2e_server):
    from pypdf import PdfReader

    _open_report(page, e2e_server)
    _hydrate_report_page(page, 2)
    page.locator('#report-paper-page-3 .grid-stack-item[data-table-key="p_df_home"] tfoot tr').first.wait_for(
        state='attached', timeout=20000,
    )
    page.wait_for_timeout(400)
    summary = page.evaluate(
        '''() => {
            const inspect = (key) => {
                const table = document.querySelector(
                    '#report-paper-page-3 .grid-stack-item[data-table-key="' + key + '"] .report-js-table'
                );
                if (!table) return { ok: false };
                const bodyTd = table.querySelector('tbody tr td');
                const footRows = [...table.querySelectorAll('tfoot tr')];
                if (footRows.length !== 2) return { ok: false, count: footRows.length };
                const coaches = footRows[0];
                const total = footRows[1];
                const cLabel = coaches.querySelector('td');
                const tLabel = total.querySelector('td');
                const cStyle = getComputedStyle(cLabel);
                const tStyle = getComputedStyle(tLabel);
                const bStyle = bodyTd ? getComputedStyle(bodyTd) : null;
                const val = (tr, col) => {
                    const td = tr.querySelector('td[data-col="' + col + '"]');
                    return td ? (td.textContent || '').trim() : null;
                };
                const pmTd = total.querySelector('td[data-col="+/-"]');
                return {
                    ok: true,
                    bodyBg: bStyle ? bStyle.backgroundColor : '',
                    coachesLabel: (cLabel.textContent || '').trim(),
                    coachesSpan: cLabel.colSpan,
                    coachesBg: cStyle.backgroundColor,
                    coachesWeight: cStyle.fontWeight,
                    coachesTopWidth: cStyle.borderTopWidth,
                    coachesTopColor: cStyle.borderTopColor,
                    coachesClip: cLabel.scrollWidth > cLabel.clientWidth + 1,
                    coachesOr: val(coaches, 'OR'),
                    coachesDr: val(coaches, 'DR'),
                    coachesTo: val(coaches, 'TO'),
                    coachesPf: val(coaches, 'PF'),
                    totalLabel: (tLabel.textContent || '').trim(),
                    totalSpan: tLabel.colSpan,
                    totalBg: tStyle.backgroundColor,
                    totalWeight: tStyle.fontWeight,
                    totalMin: val(total, 'Min'),
                    totalBs: val(total, 'BS'),
                    totalPts: val(total, 'PTS'),
                    totalPmColor: pmTd ? getComputedStyle(pmTd).color : '',
                };
            };
            return { away: inspect('p_df_away'), home: inspect('p_df_home') };
        }'''
    )
    home = summary['home']
    away = summary['away']
    assert home['ok'] is True, home
    assert away['ok'] is True, away
    assert home['coachesLabel'] == 'TEAM / COACHES'
    assert home['coachesSpan'] == 2
    assert home['coachesBg'] == 'rgb(241, 245, 249)'
    assert home['coachesBg'] != home['bodyBg']
    assert home['coachesWeight'] in ('700', 'bold')
    assert home['coachesTopWidth'] == '2px'
    assert home['coachesTopColor'] == 'rgb(203, 213, 225)'
    assert home['coachesClip'] is False
    assert home['coachesOr'] == '1'
    assert home['coachesDr'] == ''
    assert home['coachesTo'] == ''
    assert home['coachesPf'] == ''
    assert home['totalLabel'] == 'TOTAL'
    assert home['totalSpan'] == 2
    assert home['totalBg'] == 'rgb(241, 245, 249)'
    assert home['totalWeight'] in ('700', 'bold')
    assert home['totalMin'] == '200:00'
    assert home['totalBs'] == '0'
    assert home['totalPts'] == '88'
    assert home['totalPmColor'] == 'rgb(0, 119, 182)'
    assert away['coachesLabel'] == 'TEAM / COACHES'
    assert away['coachesDr'] == '2'
    assert away['coachesTo'] == '1'
    assert away['totalBs'] == '0'
    assert away['totalPts'] == '79'
    assert away['totalPmColor'] == 'rgb(230, 57, 70)'

    with page.expect_download(timeout=60000) as download_info:
        page.locator('#btn-export-pdf').click()
        _confirm_pdf_crop_if_shown(page)
    reader = PdfReader(str(download_info.value.path()))
    pdf_text = '\n'.join((pdf_page.extract_text() or '') for pdf_page in reader.pages)
    assert 'TEAM / COACHES' in pdf_text
    assert 'TOTAL' in pdf_text
    assert '200:00' in pdf_text


def test_report_page_one_has_static_rotation(page, e2e_server):
    _open_report(page, e2e_server)
    first = page.locator('#report-papers .report-paper').first
    first.locator('.grid-stack-item[data-block-type="rotation"]').wait_for(
        state='attached', timeout=20000,
    )
    rot = first.locator('.grid-stack-item[data-block-type="rotation"]')
    assert rot.locator('.report-block-title').count() == 0
    assert rot.locator('.grid-stack-item-handle').count() >= 1
    page.locator('#report-add-rotation').wait_for(state='attached')
    page.wait_for_function(
        '''() => {
            const host = document.querySelector(
                '#report-papers .grid-stack-item[data-block-type="rotation"] .report-rotation-host'
            );
            return !!(host && host.querySelector('.js-plotly-plot, .report-rotation-plot'));
        }''',
        timeout=20000,
    )
    host_text = page.locator(
        '#report-papers .grid-stack-item[data-block-type="rotation"] .report-rotation-host'
    ).inner_text()
    assert 'No rotation chart' not in host_text
    assert 'Could not load rotation' not in host_text


def test_report_survives_leaving_and_returning_to_tab(page, e2e_server):
    _open_report(page, e2e_server)
    first = page.locator('#report-papers .report-paper').first
    assert first.locator('.report-js-table').count() >= 1
    assert 'Score' in (first.inner_text() or '')
    assert first.locator('.grid-stack-item[data-block-type="rotation"]').count() >= 1
    _select_game_tab(page, 'Box Score', 'wrap-bs')
    page.locator('#wrap-bs').wait_for(state='visible', timeout=15000)
    page.locator('#wrap-report').wait_for(state='hidden', timeout=15000)

    _select_game_tab(page, 'Report', 'wrap-report')
    page.locator('#wrap-report').wait_for(state='visible', timeout=15000)
    page.locator('#report-papers .report-js-table').first.wait_for(
        state='attached', timeout=20000,
    )
    first = page.locator('#report-papers .report-paper').first
    assert first.locator('.report-js-table').count() >= 1
    assert 'Score' in (first.inner_text() or '')
    assert first.locator('.grid-stack-item[data-block-type="rotation"]').count() >= 1


def test_report_toolbar_sticks_and_pm_is_plain(page, e2e_server):
    _open_report(page, e2e_server)
    page.locator('.report-page-btn[data-page-index="2"]').click()
    page.wait_for_timeout(800)
    page.locator('#report-papers .report-js-table').first.wait_for(state='attached', timeout=20000)

    pm = page.evaluate(
        '''() => {
            const headers = [...document.querySelectorAll('#report-papers th')]
                .filter((th) => (th.textContent || '').trim() === 'PM');
            const colors = [];
            headers.forEach((th) => {
                let index = 0;
                for (const cell of th.parentElement.children) {
                    if (cell === th) break;
                    index += cell.colSpan || 1;
                }
                const table = th.closest('table');
                if (!table) return;
                [...table.querySelectorAll('tbody tr')].forEach((tr) => {
                    const td = tr.children[index];
                    if (!td || !(td.textContent || '').trim()) return;
                    colors.push(getComputedStyle(td).color);
                });
            });
            return { found: colors.length > 0, colors: colors };
        }'''
    )
    if pm.get('found'):
        assert 'rgb(0, 119, 182)' not in pm['colors']
        assert 'rgb(230, 57, 70)' not in pm['colors']

    page.evaluate('document.querySelector("#report-papers .report-paper:last-child").scrollIntoView()')
    page.wait_for_timeout(400)
    box = page.locator('#report-toolbar').bounding_box()
    assert box is not None
    assert box['y'] < 40


def _hydrate_report_page(page, index):
    page.locator(f'#report-page-list [data-page-index="{index}"]').click()
    page.wait_for_timeout(1000)


def test_report_delete_x_removes_that_a4_sheet(page, e2e_server):
    """The × on a paper deletes that sheet's content, not a neighbor."""
    _open_report(page, e2e_server)
    _hydrate_report_page(page, 0)
    _hydrate_report_page(page, 1)
    _hydrate_report_page(page, 2)
    page.wait_for_timeout(400)

    team_paper = page.locator('#report-paper-page-2')
    player_paper = page.locator('#report-paper-page-3')
    team_paper.wait_for(state='attached')
    player_paper.wait_for(state='attached')
    assert 'Team Stats' in (team_paper.inner_text() or '')
    assert 'Player Stats' in (player_paper.inner_text() or '')

    native = []
    page.on('dialog', lambda dialog: native.append(dialog.message) or dialog.dismiss())
    team_paper.locator('.report-page-delete').click()
    page.locator('#report-dialog-ok').wait_for(state='visible', timeout=10000)
    page.locator('#report-dialog-ok').click()
    page.wait_for_function(
        'document.getElementById("report-paper-page-2") === null',
        timeout=15000,
    )
    assert native == []
    assert page.locator('#report-paper-page-1').count() == 1
    assert page.locator('#report-paper-page-3').count() == 1

    _hydrate_report_page(page, 1)
    moved = page.locator('#report-paper-page-3')
    text = moved.inner_text() or ''
    assert 'Player Stats' in text
    assert 'Team Stats' not in text


def test_report_delete_page_keeps_other_papers(page, e2e_server):
    _open_report(page, e2e_server)
    assert page.locator('#report-page-list [data-page-index]').count() == 4
    native = []
    page.on('dialog', lambda dialog: native.append(dialog.message) or dialog.dismiss())
    target = page.locator('#report-papers .report-paper').nth(2)
    target_id = target.get_attribute('id')
    first_id = page.locator('#report-papers .report-paper').first.get_attribute('id')
    target.locator('.report-page-delete').click()
    page.locator('#report-dialog-ok').wait_for(state='visible', timeout=10000)
    page.locator('#report-dialog-ok').click()
    page.wait_for_function(
        'document.querySelectorAll("#report-papers .report-paper").length === 3',
        timeout=15000,
    )
    assert native == []
    assert page.locator(f'#{target_id}').count() == 0
    assert page.locator(f'#{first_id}').count() == 1
    assert page.locator('#report-page-list [data-page-index]').count() == 3
    nested = page.evaluate(
        'document.querySelectorAll("#report-page-list .report-page-list").length'
    )
    assert nested == 0
    remaining = page.locator('#report-papers .report-js-table').first.inner_text()
    assert remaining.strip()


def test_report_reset_uses_modal_not_native_confirm(page, e2e_server):
    _open_report(page, e2e_server)
    native = []
    page.on('dialog', lambda dialog: native.append(dialog.message) or dialog.dismiss())
    page.locator('#report-reset-layout').click()
    page.locator('#report-dialog-ok').wait_for(state='visible', timeout=10000)
    page.locator('#report-dialog-cancel').click()
    assert native == []


def test_report_toolbar_matches_paper_and_icon_size(page, e2e_server):
    _open_report(page, e2e_server)
    geom = page.evaluate(
        '''() => {
            const toolbar = document.getElementById('report-toolbar');
            const paper = document.querySelector('.report-paper');
            const icon = document.getElementById('report-add-text');
            const tb = toolbar.getBoundingClientRect();
            const pb = paper.getBoundingClientRect();
            const ib = icon.getBoundingClientRect();
            return { tw: tb.width, pw: pb.width, iw: ib.width, ih: ib.height };
        }'''
    )
    assert geom['tw'] <= geom['pw'] + 1
    assert 34 <= geom['iw'] <= 40
    assert 34 <= geom['ih'] <= 40


def test_report_table_header_scrolls_with_the_paper(page, e2e_server):
    _open_report(page, e2e_server)
    page.set_viewport_size({'width': 1280, 'height': 640})
    _hydrate_report_page(page, 3)
    page.locator('#report-paper-page-4 .report-js-table thead th').first.wait_for(
        state='attached', timeout=20000,
    )
    stuck = page.evaluate(
        '''async () => {
            const stick = window.splashboardTableStick;
            const table = document.querySelector('#report-paper-page-4 .report-js-table');
            const th = table && table.querySelector('thead th');
            const toolbar = document.getElementById('report-toolbar');
            if (!stick || !th || !toolbar) return { missing: true };
            const barBottom = toolbar.getBoundingClientRect().bottom;
            const thDoc = th.getBoundingClientRect().top + window.scrollY;
            window.scrollTo(0, Math.max(0, thDoc - barBottom + 80));
            await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            stick.refresh();
            return {
                missing: false,
                top: th.getBoundingClientRect().top,
                bar: toolbar.getBoundingClientRect().bottom,
                shift: th.getAttribute('data-stick-shift'),
                any: document.querySelectorAll('.report-js-table [data-stick-shift]').length,
            };
        }'''
    )
    assert not stuck.get('missing')
    assert stuck['any'] == 0
    assert not stuck['shift']
    assert stuck['top'] < stuck['bar'] - 8


def test_report_thead_has_no_brand_rule(page, e2e_server):
    _open_report(page, e2e_server)
    border = page.evaluate(
        '''() => {
            const th = document.querySelector('.report-js-table thead th');
            if (!th) return null;
            return getComputedStyle(th).borderBottomColor;
        }'''
    )
    assert border is not None
    assert border != 'rgb(0, 180, 216)'


def test_report_page_list_aligns_with_paper_top(page, e2e_server):
    _open_report(page, e2e_server)
    page.wait_for_function(
        '''() => {
            const list = document.getElementById('report-page-list');
            return !!(list && parseFloat(list.style.marginTop) > 40);
        }''',
        timeout=8000,
    )
    geom = page.evaluate(
        '''() => {
            const toolbar = document.getElementById('report-toolbar');
            const list = document.getElementById('report-page-list');
            const paper = document.querySelector('.report-paper');
            const tb = toolbar.getBoundingClientRect();
            const lb = list.getBoundingClientRect();
            const pb = paper.getBoundingClientRect();
            return {
                listTop: lb.top,
                paperTop: pb.top,
                toolbarH: tb.height,
                stickyTop: parseFloat(list.style.top) || 0,
                marginTop: parseFloat(list.style.marginTop) || 0,
            };
        }'''
    )
    assert abs(geom['listTop'] - geom['paperTop']) <= 3
    assert geom['marginTop'] >= geom['toolbarH'] - 1
    assert abs(geom['stickyTop'] - (8 + geom['marginTop'])) <= 1


def test_report_add_table_lineup_paints_all_rows(page, e2e_server):
    _open_report(page, e2e_server)
    before = page.evaluate(
        'document.querySelectorAll("#report-papers .report-js-table").length'
    )
    page.evaluate("window.splashboardReport.addTable('lineup_home')")
    page.wait_for_function(
        f'document.querySelectorAll("#report-papers .report-js-table").length > {before}',
        timeout=15000,
    )
    rows = page.evaluate(
        '''() => Math.max(0, ...[...document.querySelectorAll("#report-papers .report-js-table")]
            .map((table) => table.querySelectorAll("tbody tr").length))'''
    )
    assert rows >= 8


def test_report_table_cannot_resize_below_content(page, e2e_server):
    _open_report(page, e2e_server)
    before = page.evaluate(
        'document.querySelectorAll(".grid-stack-item[data-block-type=\\"builtin_table\\"]").length'
    )
    page.evaluate("window.splashboardReport.addTable('score_group')")
    page.wait_for_function(
        f'''() => {{
            const items = document.querySelectorAll('.grid-stack-item[data-block-type="builtin_table"]');
            if (items.length <= {before}) return false;
            const item = items[items.length - 1];
            return !!(item.gridstackNode && item.gridstackNode.minH);
        }}''',
        timeout=15000,
    )
    result = page.evaluate(
        '''() => {
            const items = document.querySelectorAll('.grid-stack-item[data-block-type="builtin_table"]');
            const item = items[items.length - 1];
            const grid = item.closest('.report-grid').gridstack;
            const minH = item.gridstackNode.minH;
            const w = parseInt(item.getAttribute('gs-w') || item.getAttribute('data-w') || '0', 10);
            grid.update(item, { h: 1 });
            return {
                minH: minH,
                h: item.gridstackNode.h,
                w: w,
                minW: item.getAttribute('data-min-w'),
                noResize: item.getAttribute('gs-no-resize'),
                resizeOff: item.classList.contains('ui-resizable-disabled'),
                dragOn: !item.classList.contains('ui-draggable-disabled'),
                noteNoResize: (() => {
                    const note = document.querySelector('.grid-stack-item[data-block-type="text"]');
                    return note ? note.getAttribute('gs-no-resize') : 'missing';
                })(),
                tablesLocked: [...document.querySelectorAll('.grid-stack-item[data-block-type="builtin_table"]')]
                    .every((el) => el.getAttribute('gs-no-resize') === 'true'),
            };
        }'''
    )
    assert result['minH'] >= 1
    assert result['h'] >= result['minH']
    assert result['w'] == 12
    assert result['minW'] == '1'
    assert result['noResize'] == 'true'
    assert result['resizeOff'] is True
    assert result['dragOn'] is True
    assert result['noteNoResize'] in (None, 'false')
    assert result['tablesLocked'] is True


def test_report_pdf_warns_when_paper_overflows(page, e2e_server):
    _open_report(page, e2e_server)
    overflowed = page.evaluate(
        '''() => {
            const paper = document.querySelector('#report-papers .report-paper');
            const item = paper && paper.querySelector('.grid-stack-item');
            const grid = paper && paper.querySelector('.report-grid') && paper.querySelector('.report-grid').gridstack;
            if (!item || !grid) return false;
            const note = paper.querySelector('.grid-stack-item[data-block-type="text"]') || item;
            grid.update(note, { minH: 2, h: 80 });
            if (window.splashboardReport && window.splashboardReport.markOverflow) {
                window.splashboardReport.markOverflow();
            }
            return paper.classList.contains('is-overflowing');
        }'''
    )
    assert overflowed is True
    native = []
    page.on('dialog', lambda dialog: native.append(dialog.message) or dialog.dismiss())
    page.locator('#btn-export-pdf').click()
    page.locator('#report-dialog-ok').wait_for(state='visible', timeout=10000)
    message = page.locator('#report-dialog-message').inner_text()
    assert 'crop' in (message or '').lower()
    assert page.locator('#report-dialog-ok').inner_text().strip() == 'Export'
    page.locator('#report-dialog-cancel').click()
    assert native == []


def test_report_pdf_after_reset_keeps_player_rows_without_scroll(page, e2e_server):
    from pypdf import PdfReader

    _open_report(page, e2e_server)
    page.evaluate('window.scrollTo(0, 0)')
    page.locator('#report-reset-layout').click()
    page.locator('#report-dialog-ok').wait_for(state='visible', timeout=10000)
    page.locator('#report-dialog-ok').click()
    page.locator('#report-papers .report-js-table').first.wait_for(state='attached', timeout=20000)
    page.wait_for_timeout(400)
    page.evaluate('window.scrollTo(0, 0)')
    item_counts = page.evaluate(
        '''() => [...document.querySelectorAll('#report-papers .report-paper')].map(
            (p) => p.querySelectorAll('.grid-stack-item').length
        )'''
    )
    assert item_counts and item_counts[0] >= 1, item_counts

    with page.expect_download(timeout=60000) as download_info:
        page.locator('#btn-export-pdf').click()
        _confirm_pdf_crop_if_shown(page)
    reader = PdfReader(str(download_info.value.path()))
    pages = [(pdf_page.extract_text() or '') for pdf_page in reader.pages]
    joined = '\n'.join(pages)
    assert len(pages) >= 4, pages
    assert 'Team Stats' in joined, pages
    assert '40:00' in joined, pages
    assert 'PIP' in joined, pages
    missing = [name for name in REPORT_HOME_PLAYERS if name not in joined]
    assert missing == [], joined
    missing_lineup = [f'Lin-{i}' for i in range(8) if f'Lin-{i}' not in joined]
    assert missing_lineup == [], joined
    assert 'Designed by Wei-Hao Lin' in pages[0]


def test_report_page_two_shot_chart_and_pdf_image(page, e2e_server):
    from pypdf import PdfReader

    _open_report(page, e2e_server)
    _hydrate_report_page(page, 1)
    page.locator('#report-paper-page-2 .report-shot-chart-court').first.wait_for(
        state='visible', timeout=15000,
    )
    geom = page.evaluate(
        '''() => {
            const paper = document.getElementById('report-paper-page-2');
            const names = [...paper.querySelectorAll('.report-shot-chart-name')];
            const imgs = [...paper.querySelectorAll('.report-shot-chart-court')];
            const chart = paper.querySelector('[data-block-type="shot_chart"]');
            const notes = [...paper.querySelectorAll('[data-text-block]')]
                .map((el) => el.closest('.grid-stack-item'))
                .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
            const key = [...paper.querySelectorAll('.report-block-title')].find(
                (el) => (el.textContent || '').includes('Key Stats')
            ).closest('.grid-stack-item');
            const chartBox = chart.getBoundingClientRect();
            const noteBox = notes[0].getBoundingClientRect();
            const noteAttr = (el, name) => parseInt(el.getAttribute(name) || el.getAttribute('data-' + name.slice(3)) || '0', 10);
            const keyBox = key.getBoundingClientRect();
            const row = imgs[0].closest('.report-shot-chart-row').getBoundingClientRect();
            const away = imgs[0].getBoundingClientRect();
            const home = imgs[1].getBoundingClientRect();
            const name = names[0].getBoundingClientRect();
            const nameStyle = getComputedStyle(names[0]);
            return {
                awayName: (names[0].textContent || '').trim(),
                homeName: (names[1].textContent || '').trim(),
                awayX: away.left,
                homeX: home.left,
                courtW: away.width,
                homeW: home.width,
                nameW: name.width,
                nameSize: nameStyle.fontSize,
                nameWeight: nameStyle.fontWeight,
                nameGap: away.top - name.bottom,
                outerLeft: away.left - row.left,
                outerRight: row.right - home.right,
                gap: home.left - away.right,
                keyBottom: keyBox.bottom,
                chartTop: chartBox.top,
                chartBottom: chartBox.bottom,
                noteTop: noteBox.top,
                noteCount: notes.length,
                leftX: noteAttr(notes[0], 'gs-x'),
                rightX: noteAttr(notes[1], 'gs-x'),
                leftW: noteAttr(notes[0], 'gs-w'),
                rightW: noteAttr(notes[1], 'gs-w'),
                leftY: noteAttr(notes[0], 'gs-y'),
                rightY: noteAttr(notes[1], 'gs-y'),
                imgs: imgs.length,
            };
        }'''
    )
    assert geom['imgs'] == 2
    assert geom['awayName'] == AWAY
    assert geom['homeName'] == HOME
    assert geom['homeX'] > geom['awayX']
    assert abs(geom['courtW'] - 285.0375) < 2
    assert abs(geom['homeW'] - geom['courtW']) < 2
    assert abs(geom['nameW'] - geom['courtW']) < 2
    assert geom['nameSize'] == '12px'
    assert geom['nameWeight'] in ('700', 'bold')
    assert 2 <= geom['nameGap'] <= 8
    assert abs(geom['outerLeft'] - geom['outerRight']) < 3
    assert abs(geom['gap'] - (geom['outerLeft'] + geom['outerRight'])) < 4
    assert geom['chartTop'] >= geom['keyBottom'] - 2
    assert geom['noteTop'] >= geom['chartBottom'] - 2
    assert geom['noteCount'] == 2
    assert geom['leftX'] == 0
    assert geom['rightX'] == 6
    assert geom['leftW'] == 6
    assert geom['rightW'] == 6
    assert geom['leftY'] == geom['rightY']

    page.locator('#report-add-shot-chart').click()
    page.wait_for_function(
        'document.querySelectorAll(".report-shot-chart-host").length >= 2',
        timeout=15000,
    )

    with page.expect_download(timeout=90000) as download_info:
        page.locator('#btn-export-pdf').click()
        _confirm_pdf_crop_if_shown(page)
    reader = PdfReader(str(download_info.value.path()))
    assert len(reader.pages) >= 2
    images = list(reader.pages[1].images)
    assert images
    assert len(images[0].data) > 1000


@pytest.mark.pdf_text
def test_report_pdf_contains_on_screen_text(page, e2e_server):
    from pypdf import PdfReader

    _open_report(page, e2e_server)
    with page.expect_download(timeout=60000) as download_info:
        page.locator('#btn-export-pdf').click()
        dialog_ok = page.locator('#report-dialog-ok')
        try:
            dialog_ok.wait_for(state='visible', timeout=1500)
            if (dialog_ok.inner_text() or '').strip() == 'Export':
                dialog_ok.click()
        except Exception:
            pass
    path = download_info.value.path()
    reader = PdfReader(str(path))
    text = '\n'.join((pdf_page.extract_text() or '') for pdf_page in reader.pages)
    assert 'PT' in text or 'Min' in text
    assert '20:00' in text or 'Lin' in text


def _import_csv(page, kind, path):
    page.locator('#report-add-table').click()
    page.locator(f'[data-csv-import="{kind}"]').wait_for(state='visible', timeout=8000)
    with page.expect_file_chooser() as chooser:
        page.locator(f'[data-csv-import="{kind}"]').click()
    chooser.value.set_files(str(path))


def test_report_imports_csv_and_play_type_tables(page, e2e_server, tmp_path):
    _open_report(page, e2e_server)
    contract = page.evaluate(
        '''() => {
            const api = window.splashboardReport;
            let bad = '';
            try {
                api.parseCsvTable('"open');
            } catch (err) {
                bad = err.message;
            }
            return {
                rows: api.parseCsvTable('A,B,C\\n1\\n9,8,7,6\\n').rows,
                title: api.csvBlockTitle('My.Table.CSV'),
                offense: api.csvBlockTitle('team_OFF.CSV', 'ppp'),
                defense: api.csvBlockTitle('dir/a_def.csv', 'ppp'),
                other: api.csvBlockTitle('offense.csv', 'ppp'),
                plainOff: api.csvBlockTitle('x_off.csv', 'plain'),
                blue: api.pppCellStyle('1.00'),
                mid: api.pppCellStyle('0.80'),
                red: api.pppCellStyle('.50'),
                skip: api.pppCellStyle('100%'),
                bad: bad,
                playW: api.csvDefaultW('ppp'),
                plainW: api.csvDefaultW('plain'),
                label: api.isCsvLabelHeader(' Play-Type '),
                playType: api.isCsvLabelHeader('Play type'),
                plainLabel: api.isCsvLabelHeader('Name'),
            };
        }'''
    )
    assert contract['rows'] == [['1', '', ''], ['9', '8', '7']]
    assert contract['title'] == 'My.Table'
    assert contract['offense'] == 'Offense | Play-type Stats'
    assert contract['defense'] == 'Defense | Play-type Stats'
    assert contract['other'] == 'offense'
    assert contract['plainOff'] == 'x_off'
    assert contract['playW'] == 6
    assert contract['plainW'] == 12
    assert contract['label'] is True
    assert contract['playType'] is True
    assert contract['plainLabel'] is False
    assert contract['blue']['color'] == '#0077b6'
    assert contract['blue']['fontWeight'] == '700'
    assert contract['mid'] is None
    assert contract['red']['color'] == '#e63946'
    assert contract['skip'] is None
    assert contract['bad'] == 'This CSV could not be read.'

    page.locator('#report-add-table').click()
    page.locator('#report-table-menu').wait_for(state='visible', timeout=8000)
    menu_box = page.evaluate(
        '''() => {
            const menu = document.querySelector('#report-table-menu');
            const items = [...menu.querySelectorAll('.report-table-menu-item')];
            const canvas = document.createElement('canvas');
            const ctx = canvas.getContext('2d');
            let longestGlyphs = 0;
            let longestText = '';
            for (const el of items) {
                const label = el.querySelector('.mantine-Menu-itemLabel') || el;
                const style = getComputedStyle(label);
                ctx.font = style.font;
                const text = (label.innerText || '').replace(/\s+/g, ' ').trim();
                const glyphs = ctx.measureText(text).width;
                if (glyphs >= longestGlyphs) {
                    longestGlyphs = glyphs;
                    longestText = text;
                }
            }
            const menuStyle = getComputedStyle(menu);
            const itemStyle = getComputedStyle(items[0]);
            const menuRect = menu.getBoundingClientRect();
            return {
                minWidth: menuStyle.minWidth,
                wrap: itemStyle.whiteSpace,
                menuWidth: menuRect.width,
                longestGlyphs,
                longestText,
                itemWidths: items.map((el) => el.getBoundingClientRect().width),
                padX: parseFloat(menuStyle.paddingLeft) + parseFloat(menuStyle.paddingRight),
                borderX: parseFloat(menuStyle.borderLeftWidth) + parseFloat(menuStyle.borderRightWidth),
                viewport: window.innerWidth,
            };
        }'''
    )
    assert menu_box['minWidth'] in ('0px', 'auto')
    assert menu_box['wrap'] == 'nowrap'
    assert menu_box['longestText'] == 'Import from Play-type CSV File'
    assert menu_box['menuWidth'] > menu_box['longestGlyphs'], menu_box
    assert menu_box['menuWidth'] < menu_box['longestGlyphs'] + 80, menu_box
    assert menu_box['menuWidth'] < 320, menu_box
    item_widths = menu_box['itemWidths']
    assert max(item_widths) - min(item_widths) <= 2, menu_box
    assert abs(
        max(item_widths) + menu_box['padX'] + menu_box['borderX'] - menu_box['menuWidth']
    ) <= 2, menu_box
    page.locator('[data-csv-import="plain"]').wait_for(state='visible', timeout=8000)
    labels = [
        text.strip()
        for text in page.locator('#report-table-menu .report-table-menu-item').all_inner_texts()
    ]
    assert labels[-2:] == ['Import from Play-type CSV File', 'Import from CSV File']
    page.locator('#report-add-table').click()

    plain = tmp_path / 'bench.csv'
    plain.write_text('Name,PPP\nLin,1.10\n', encoding='utf-8')
    plain_off = tmp_path / 'x_off.csv'
    plain_off.write_text('Name,PPP\nLin,0.50\n', encoding='utf-8')
    offense = tmp_path / 'team_off.csv'
    offense.write_text('Play Type,PPP\nIso,1.20\n', encoding='utf-8')
    play = tmp_path / 'playtype.csv'
    play.write_text(
        'Play Type,PPP,Opp PPP\nIso,1.00,0.79\nSpot,0.80,1\nPost,.50,100%\n',
        encoding='utf-8',
    )
    bad = tmp_path / 'bad.csv'
    bad.write_bytes(b'\xff\xfeH\n')

    _import_csv(page, 'plain', plain)
    page.locator('.report-block-title', has_text='bench').wait_for(state='attached', timeout=20000)
    plain_paint = page.evaluate(
        '''() => {
            const title = [...document.querySelectorAll('.report-block-title')]
                .find((el) => (el.textContent || '').trim() === 'bench');
            const item = title.closest('.grid-stack-item');
            const table = item.querySelector('.report-js-table');
            const ppp = table.querySelector('tbody tr td:nth-child(2)');
            const name = table.querySelector('tbody tr td:nth-child(1)');
            return {
                type: item.getAttribute('data-block-type'),
                editable: title.getAttribute('contenteditable'),
                spellcheck: title.getAttribute('spellcheck'),
                aria: title.getAttribute('aria-label'),
                rows: table.querySelectorAll('thead tr').length,
                text: ppp.textContent,
                color: ppp.style.color,
                weight: ppp.style.fontWeight,
                w: parseInt(item.getAttribute('gs-w') || item.getAttribute('data-w') || '0', 10),
                minW: item.getAttribute('data-min-w'),
                layout: getComputedStyle(table).tableLayout,
                nameWeight: name.style.fontWeight,
                nameClass: name.className,
                cols: [...table.querySelectorAll('col')].map((col) => parseFloat(col.style.width) || 0),
                host: item.querySelector('.report-table-host').clientWidth,
            };
        }'''
    )
    assert plain_paint['type'] == 'csv_table'
    assert plain_paint['editable'] == 'true'
    assert plain_paint['spellcheck'] == 'false'
    assert plain_paint['aria'] == 'Table title'
    assert plain_paint['rows'] == 1
    assert plain_paint['text'] == '1.10'
    assert plain_paint['color'] == ''
    assert plain_paint['weight'] == ''
    assert plain_paint['w'] == 12
    assert plain_paint['minW'] == '1'
    assert plain_paint['layout'] == 'fixed'
    assert plain_paint['nameWeight'] == ''
    assert 'report-lineup-name' not in plain_paint['nameClass']
    plain_cols = plain_paint['cols']
    assert len(plain_cols) == 2
    assert abs(plain_cols[0] - plain_cols[1]) <= 1
    assert abs(sum(plain_cols) - plain_paint['host']) <= 1

    _import_csv(page, 'ppp', play)
    page.locator('.report-block-title', has_text='playtype').wait_for(state='attached', timeout=20000)
    tones = page.evaluate(
        '''() => {
            const title = [...document.querySelectorAll('.report-block-title')]
                .find((el) => (el.textContent || '').trim() === 'playtype');
            const item = title.closest('.grid-stack-item');
            const table = item.querySelector('.report-js-table');
            const body = [...table.querySelectorAll('tbody tr')].map((tr) => {
                return [...tr.children].map((td) => ({
                    text: td.textContent,
                    color: td.style.color,
                    weight: td.style.fontWeight,
                }));
            });
            const labelCell = table.querySelector('tbody tr td');
            const labelHead = table.querySelector('thead th');
            return {
                headers: [...table.querySelectorAll('thead th')].map((th) => th.textContent),
                body: body,
                klass: table.className,
                w: parseInt(item.getAttribute('gs-w') || item.getAttribute('data-w') || '0', 10),
                minW: item.getAttribute('data-min-w'),
                layout: getComputedStyle(table).tableLayout,
                labelClass: labelCell.className,
                labelWeight: labelCell.style.fontWeight,
                headClass: labelHead.className,
                headWrap: getComputedStyle(labelHead).whiteSpace,
                cols: [...table.querySelectorAll('col')].map((col) => parseFloat(col.style.width) || 0),
                host: item.querySelector('.report-table-host').clientWidth,
            };
        }'''
    )
    assert 'report-js-table' in tones['klass']
    assert tones['headers'] == ['Play Type', 'PPP', 'Opp PPP']
    assert tones['w'] == 6
    assert tones['minW'] == '1'
    assert tones['layout'] == 'fixed'
    assert 'report-lineup-name' in tones['labelClass']
    assert tones['labelWeight'] == '700'
    assert 'report-lineup-name' not in tones['headClass']
    assert tones['headWrap'] == 'nowrap'
    assert tones['body'][0][1] == {'text': '1.00', 'color': 'rgb(0, 119, 182)', 'weight': '700'}
    assert tones['body'][0][2]['color'] == ''
    assert tones['body'][1][1] == {'text': '0.80', 'color': '', 'weight': ''}
    assert tones['body'][1][2]['color'] == ''
    assert tones['body'][2][1] == {'text': '.50', 'color': 'rgb(230, 57, 70)', 'weight': '700'}
    assert tones['body'][2][2] == {'text': '100%', 'color': '', 'weight': ''}
    play_cols = tones['cols']
    play_host = tones['host']
    assert len(play_cols) == 3
    assert play_host > 200
    assert abs(sum(play_cols) - play_host) <= 1
    assert min(play_cols) > play_host * 0.15
    assert max(play_cols) - min(play_cols) < play_host * 0.35
    assert play_cols[0] < play_host * 0.55

    _import_csv(page, 'ppp', offense)
    page.locator('.report-block-title', has_text='Offense | Play-type Stats').wait_for(
        state='attached', timeout=20000,
    )
    offense_paint = page.evaluate(
        '''() => {
            const title = [...document.querySelectorAll('.report-csv-title')]
                .find((el) => (el.textContent || '').trim() === 'Offense | Play-type Stats');
            const item = title.closest('.grid-stack-item');
            return {
                editable: title.getAttribute('contenteditable'),
                noResize: item.getAttribute('gs-no-resize'),
                w: parseInt(item.getAttribute('gs-w') || item.getAttribute('data-w') || '0', 10),
            };
        }'''
    )
    assert offense_paint['editable'] == 'true'
    assert offense_paint['noResize'] == 'true'
    assert offense_paint['w'] == 6

    _import_csv(page, 'plain', plain_off)
    page.locator('.report-block-title', has_text='x_off').wait_for(state='attached', timeout=20000)

    edited = page.evaluate(
        '''() => {
            const title = [...document.querySelectorAll('.report-csv-title')]
                .find((el) => (el.textContent || '').trim() === 'bench');
            const toolbar = document.getElementById('report-note-toolbar');
            title.focus();
            const toolbarDisplay = toolbar ? toolbar.style.display : '';
            title.textContent = '   ';
            title.dispatchEvent(new FocusEvent('blur'));
            const blank = title.textContent;
            title.focus();
            title.textContent = 'Nope';
            title.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
            const escaped = title.textContent;
            title.focus();
            title.textContent = 'Bench renamed';
            title.dispatchEvent(new FocusEvent('blur'));
            const id = (document.getElementById('report-game-id').textContent || '').trim();
            const raw = localStorage.getItem('splashboard.report.layout.' + id) || '';
            const builtin = document.querySelector('.report-block-title:not(.report-csv-title)');
            return {
                blank: blank,
                escaped: escaped,
                shown: title.textContent,
                stored: raw.indexOf('Bench renamed') !== -1,
                toolbar: toolbarDisplay,
                builtinEditable: builtin ? builtin.getAttribute('contenteditable') : 'missing',
            };
        }'''
    )
    assert edited['blank'] == 'bench'
    assert edited['escaped'] == 'bench'
    assert edited['shown'] == 'Bench renamed'
    assert edited['stored'] is True
    assert edited['toolbar'] == 'none'
    assert edited['builtinEditable'] is None

    before = page.locator('.grid-stack-item[data-block-type="csv_table"]').count()
    _import_csv(page, 'plain', bad)
    page.wait_for_function(
        '''() => {
            const msg = document.getElementById('report-dialog-message');
            return !!(msg && msg.textContent === 'This CSV is not UTF-8.');
        }''',
        timeout=8000,
    )
    cancel = page.locator('#report-dialog-cancel')
    assert cancel.evaluate('el => getComputedStyle(el).display') == 'none'
    page.locator('#report-dialog-ok').click()
    assert page.locator('.grid-stack-item[data-block-type="csv_table"]').count() == before
    stored = page.evaluate(
        '''() => {
            const id = (document.getElementById('report-game-id').textContent || '').trim();
            const raw = localStorage.getItem('splashboard.report.layout.' + id);
            return raw || '';
        }'''
    )
    assert '"type": "csv_table"' in stored or '"type":"csv_table"' in stored
    assert 'playtype' in stored
    assert '1.00' in stored


def test_report_note_half_width_and_base_height_auto_resize(page, e2e_server):
    _open_report(page, e2e_server)
    initial = page.evaluate(
        '''() => {
            const paper = document.getElementById('report-paper-page-1');
            const noteEl = paper.querySelector('[data-text-block]');
            const noteItem = noteEl.closest('.grid-stack-item');
            const rotItem = paper.querySelector('.grid-stack-item[data-block-type="rotation"]');
            const attr = (el, k) => parseInt(el.getAttribute(k) || '0', 10);
            return {
                w: attr(noteItem, 'gs-w') || attr(noteItem, 'data-w'),
                h: attr(noteItem, 'gs-h') || attr(noteItem, 'data-h'),
                baseH: attr(noteItem, 'data-base-h'),
                rotY: attr(rotItem, 'gs-y') || attr(rotItem, 'data-y'),
            };
        }'''
    )
    assert initial == {'w': 6, 'h': 18, 'baseH': 18, 'rotY': 18}

    note = page.locator('#report-paper-page-1 [data-text-block]').first
    note.click()
    page.keyboard.type('Single line keeps baseH')
    after_one = page.evaluate(
        '''() => {
            const noteItem = document.querySelector('#report-paper-page-1 [data-text-block]')
                .closest('.grid-stack-item');
            return parseInt(noteItem.getAttribute('gs-h') || '0', 10);
        }'''
    )
    assert after_one == 18

    grown = page.evaluate(
        '''() => {
            const paper = document.getElementById('report-paper-page-1');
            const noteEl = paper.querySelector('[data-text-block]');
            const noteItem = noteEl.closest('.grid-stack-item');
            const rotItem = paper.querySelector('.grid-stack-item[data-block-type="rotation"]');
            noteEl.innerHTML = Array.from({ length: 22 }, (_, i) => '<p>Line ' + (i + 1) + '</p>').join('');
            noteEl.dispatchEvent(new Event('input', { bubbles: true }));
            return {
                h: parseInt(noteItem.getAttribute('gs-h') || '0', 10),
                baseH: parseInt(noteItem.getAttribute('data-base-h') || '0', 10),
                rotY: parseInt(rotItem.getAttribute('gs-y') || '0', 10),
            };
        }'''
    )
    assert grown['baseH'] == 18
    assert grown['h'] > 18
    assert grown['rotY'] >= grown['h']

    shrunk = page.evaluate(
        '''() => {
            const paper = document.getElementById('report-paper-page-1');
            const noteEl = paper.querySelector('[data-text-block]');
            const noteItem = noteEl.closest('.grid-stack-item');
            const rotItem = paper.querySelector('.grid-stack-item[data-block-type="rotation"]');
            noteEl.innerHTML = '<p>Back to one line</p>';
            noteEl.dispatchEvent(new Event('input', { bubbles: true }));
            return {
                h: parseInt(noteItem.getAttribute('gs-h') || '0', 10),
                baseH: parseInt(noteItem.getAttribute('data-base-h') || '0', 10),
                rotY: parseInt(rotItem.getAttribute('gs-y') || '0', 10),
            };
        }'''
    )
    assert shrunk == {'h': 18, 'baseH': 18, 'rotY': 18}

    page.locator('#report-add-page').click()
    page.wait_for_function(
        'document.querySelectorAll("#report-papers .report-paper").length === 5',
        timeout=15000,
    )
    page.locator('#report-page-list .report-page-btn[data-page-index="4"]').click()
    page.wait_for_function(
        '''() => {
            const btn = document.querySelector('#report-page-list .report-page-btn[data-page-index="4"]');
            const paper = document.querySelector('#report-papers .report-paper:last-child');
            return !!(btn && btn.classList.contains('is-active') && paper && paper.getAttribute('data-hydrated') === '1');
        }''',
        timeout=15000,
    )
    page.locator('#report-add-text').click()
    page.wait_for_function(
        'document.querySelectorAll("#report-papers .report-paper:last-child [data-text-block]").length === 1',
        timeout=15000,
    )
    added = page.evaluate(
        '''() => {
            const paper = document.querySelector('#report-papers .report-paper:last-child');
            const noteItem = paper.querySelector('[data-text-block]').closest('.grid-stack-item');
            return {
                w: parseInt(noteItem.getAttribute('gs-w') || noteItem.getAttribute('data-w') || '0', 10),
                h: parseInt(noteItem.getAttribute('gs-h') || noteItem.getAttribute('data-h') || '0', 10),
                baseH: parseInt(noteItem.getAttribute('data-base-h') || '0', 10),
            };
        }'''
    )
    assert added == {'w': 6, 'h': 4, 'baseH': 4}


def test_report_unified_hover_handles_and_title_alignment(page, e2e_server):
    _open_report(page, e2e_server)
    table_item = page.locator('#report-paper-page-1 .grid-stack-item[data-block-type="builtin_table"]').first
    note_item = page.locator('#report-paper-page-1 .grid-stack-item[data-block-type="text"]').first

    idle = page.evaluate(
        '''() => {
            const tbl = document.querySelector('#report-paper-page-1 .grid-stack-item[data-block-type="builtin_table"]');
            const note = document.querySelector('#report-paper-page-1 .grid-stack-item[data-block-type="text"]');
            const card = tbl.querySelector('.report-block-card');
            const handle = tbl.querySelector('.grid-stack-item-handle');
            const remove = tbl.querySelector('.report-block-remove');
            const row = tbl.querySelector('.report-block-title-row');
            const title = tbl.querySelector('.report-block-title');
            const cr = card.getBoundingClientRect();
            const hr = handle.getBoundingClientRect();
            const rr = remove.getBoundingClientRect();
            return {
                tblHandleOp: getComputedStyle(handle).opacity,
                tblRemoveOp: getComputedStyle(remove).opacity,
                noteHandleOp: getComputedStyle(note.querySelector('.grid-stack-item-handle')).opacity,
                noteRemoveOp: getComputedStyle(note.querySelector('.report-block-remove')).opacity,
                titleOffset: title.getBoundingClientRect().left - row.getBoundingClientRect().left,
                handleDx: (hr.left + hr.width / 2) - cr.left,
                handleDy: (hr.top + hr.height / 2) - cr.top,
                removeDx: (rr.left + rr.width / 2) - cr.right,
                removeDy: (rr.top + rr.height / 2) - cr.top,
            };
        }'''
    )
    assert idle['tblHandleOp'] == '0'
    assert idle['tblRemoveOp'] == '0'
    assert idle['noteHandleOp'] == '0'
    assert idle['noteRemoveOp'] == '0'
    assert idle['titleOffset'] <= 5
    assert abs(idle['handleDx']) <= 2
    assert abs(idle['handleDy']) <= 2
    assert abs(idle['removeDx']) <= 2
    assert abs(idle['removeDy']) <= 2

    table_item.hover()
    page.wait_for_function(
        '''() => getComputedStyle(
            document.querySelector('#report-paper-page-1 .grid-stack-item[data-block-type="builtin_table"] .grid-stack-item-handle')
        ).opacity === '1' ''',
        timeout=5000,
    )
    assert table_item.locator('.report-block-remove').evaluate('el => getComputedStyle(el).opacity') == '1'

    note_item.hover()
    page.wait_for_function(
        '''() => getComputedStyle(
            document.querySelector('#report-paper-page-1 .grid-stack-item[data-block-type="text"] .grid-stack-item-handle')
        ).opacity === '1' ''',
        timeout=5000,
    )
    assert note_item.locator('.report-block-remove').evaluate('el => getComputedStyle(el).opacity') == '1'


def test_report_page_list_drag_reorders_pages_and_papers(page, e2e_server):
    _open_report(page, e2e_server)
    _hydrate_report_page(page, 1)
    _hydrate_report_page(page, 2)
    _hydrate_report_page(page, 3)
    before_ids = page.evaluate(
        '() => [...document.querySelectorAll("#report-papers .report-paper")].map(el => el.id)'
    )
    assert before_ids == [
        'report-paper-page-1',
        'report-paper-page-2',
        'report-paper-page-3',
        'report-paper-page-4',
    ]

    btn_four = page.locator('#report-page-list .report-page-btn[data-page-index="3"]')
    btn_three = page.locator('#report-page-list .report-page-btn[data-page-index="2"]')
    btn_four.drag_to(btn_three)

    page.wait_for_function(
        '''() => {
            const papers = [...document.querySelectorAll('#report-papers .report-paper')];
            return papers[2] && papers[2].id === 'report-paper-page-4';
        }''',
        timeout=10000,
    )
    step1 = page.evaluate(
        '''() => {
            const papers = [...document.querySelectorAll('#report-papers .report-paper')];
            return {
                ids: papers.map(el => el.id),
                minHeights: papers.map(p => Math.min(
                    ...[...p.querySelectorAll('.grid-stack-item')].map(it => it.getBoundingClientRect().height)
                )),
            };
        }'''
    )
    assert step1['ids'] == [
        'report-paper-page-1',
        'report-paper-page-2',
        'report-paper-page-4',
        'report-paper-page-3',
    ]
    assert all(h > 40 for h in step1['minHeights']), step1

    btn_last = page.locator('#report-page-list .report-page-btn[data-page-index="3"]')
    btn_one = page.locator('#report-page-list .report-page-btn[data-page-index="0"]')
    btn_last.drag_to(btn_one)

    page.wait_for_function(
        '''() => {
            const first = document.querySelector('#report-papers .report-paper');
            return first && first.id === 'report-paper-page-3';
        }''',
        timeout=10000,
    )
    after = page.evaluate(
        '''() => {
            const papers = [...document.querySelectorAll('#report-papers .report-paper')];
            const btns = [...document.querySelectorAll('#report-page-list .report-page-btn[data-page-index]')];
            const labels = btns.map(b => (b.textContent || '').trim());
            const active = btns.findIndex(b => b.classList.contains('is-active'));
            const gameId = (document.getElementById('report-game-id').textContent || '').trim();
            const stored = JSON.parse(localStorage.getItem('splashboard.report.layout.' + gameId) || '{}');
            return {
                papers: papers.map(el => el.id),
                labels: labels,
                active: active,
                storedPages: (stored.pages || []).map(p => p.id),
                firstText: papers[0].innerText || '',
                minHeights: papers.map(p => Math.min(
                    ...[...p.querySelectorAll('.grid-stack-item')].map(it => it.getBoundingClientRect().height)
                )),
            };
        }'''
    )
    assert after['papers'] == [
        'report-paper-page-3',
        'report-paper-page-1',
        'report-paper-page-2',
        'report-paper-page-4',
    ]
    assert after['labels'] == ['1', '2', '3', '4']
    assert after['active'] == 0
    assert after['storedPages'] == ['page-3', 'page-1', 'page-2', 'page-4']
    assert 'Player Stats' in after['firstText']
    assert all(h > 40 for h in after['minHeights']), after

    # Deleting a drag-reordered page (page-3 now at visual index 0) removes page-3, not React's old index 0 (page-1)
    page.locator('#report-paper-page-3 .report-page-delete').click()
    page.locator('#report-dialog-ok').wait_for(state='visible', timeout=5000)
    page.locator('#report-dialog-ok').click()
    page.wait_for_function(
        '() => document.querySelectorAll("#report-papers .report-paper").length === 3',
        timeout=10000,
    )
    remaining_ids = page.evaluate(
        '() => [...document.querySelectorAll("#report-papers .report-paper")].map(el => el.id)'
    )
    assert remaining_ids == [
        'report-paper-page-1',
        'report-paper-page-2',
        'report-paper-page-4',
    ]


def test_report_sanitizes_note_html_and_image_src(page, e2e_server):
    _open_report(page, e2e_server)
    res = page.evaluate(
        '''() => {
            const R = window.splashboardReport;
            const dirty = '<p><b>OK</b><script>window.__xss=1</script><img src=x onerror="window.__xss=2"><span style="color:#e74c3c;background-image:url(javascript:alert(1))" onclick="window.__xss=3">Red</span><iframe src="https://evil.test"></iframe></p>';
            const cleaned = R.sanitizeNoteHtml(dirty);
            return {
                cleaned: cleaned,
                xss: window.__xss || null,
                safePng: R.isSafeImageDataUrl('data:image/png;base64,iVBORw0KGgo='),
                badSvg: R.isSafeImageDataUrl('data:image/svg+xml;base64,PHN2Zz4='),
                badJs: R.isSafeImageDataUrl('javascript:alert(1)'),
            };
        }'''
    )
    assert res['xss'] is None
    assert '<script' not in res['cleaned'].lower()
    assert '<iframe' not in res['cleaned'].lower()
    assert 'onerror' not in res['cleaned'].lower()
    assert 'onclick' not in res['cleaned'].lower()
    assert 'javascript:' not in res['cleaned'].lower()
    assert '<b>OK</b>' in res['cleaned']
    assert 'color: #e74c3c' in res['cleaned']
    assert res['safePng'] is True
    assert res['badSvg'] is False
    assert res['badJs'] is False

    # Verify live paste into a note block sanitizes BEFORE DOM insertion (no onerror execution)
    note = page.locator('#report-papers [data-text-block]').first
    note.wait_for(state='attached', timeout=20000)
    note.click()
    paste_res = page.evaluate(
        '''() => {
            window.__pasteXss = null;
            const el = document.querySelector('#report-papers [data-text-block]');
            el.focus();
            const dt = new DataTransfer();
            dt.setData('text/html', '<b>Safe</b><img src=x onerror="window.__pasteXss=1"><script>window.__pasteXss=2</script>');
            const ev = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true });
            el.dispatchEvent(ev);
            return {
                prevented: ev.defaultPrevented,
                html: el.innerHTML,
                xss: window.__pasteXss,
            };
        }'''
    )
    assert paste_res['prevented'] is True
    assert paste_res['xss'] is None
    assert 'onerror' not in paste_res['html'].lower()
    assert '<script' not in paste_res['html'].lower()
    assert 'Safe' in paste_res['html']

    # Verify overflowing paste is rejected and restores pre-paste HTML
    overflow_res = page.evaluate(
        '''() => {
            const el = document.querySelector('#report-papers [data-text-block]');
            el.focus();
            const before = el.innerHTML;
            const huge = '<p>' + 'Overflow line '.repeat(80) + '</p>';
            const dt = new DataTransfer();
            dt.setData('text/html', huge.repeat(12));
            const ev = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true });
            el.dispatchEvent(ev);
            return { before: before, after: el.innerHTML };
        }'''
    )
    assert overflow_res['after'] == overflow_res['before']
