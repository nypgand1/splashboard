import unittest

try:
    from synergy_reporter import report_layout
except ImportError:
    report_layout = None

ALLOWED_TABLE_KEYS = (
    'score_group',
    't_adv_df',
    'adv_df',
    't_df',
    'k_df',
    'p_df_away',
    'p_df_home',
    'lineup_away',
    'lineup_home',
)
ALLOWED_BLOCK_TYPES = ('builtin_table', 'text', 'image', 'rotation', 'shot_chart', 'csv_table')


def _layout():
    if report_layout is None:
        raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
    return report_layout.default_layout()


def _blocks(layout, page_index):
    return layout['pages'][page_index]['blocks']


def _table_keys(blocks):
    return [b.get('table_key') for b in blocks if b.get('type') == 'builtin_table']


def _occupied_rows(blocks):
    return max(b['y'] + b['h'] for b in blocks)


def _leaf_widths(column_defs):
    widths = {}
    for col in column_defs:
        if 'children' in col:
            for child in col['children']:
                widths[child['field']] = (child['minWidth'], child['width'])
        elif 'field' in col and 'width' in col:
            widths[col['field']] = (col['minWidth'], col['width'])
    return widths


class DefaultLayoutTests(unittest.TestCase):
    def test_version_and_four_pages(self):
        layout = _layout()
        self.assertEqual(layout['version'], 5)
        self.assertEqual(len(layout['pages']), 4)

    def test_header_is_not_a_block(self):
        layout = _layout()
        for page in layout['pages']:
            types = [b.get('type') for b in page['blocks']]
            self.assertNotIn('header', types)
            for block in page['blocks']:
                self.assertNotEqual(block.get('role'), 'header')

    def test_notes_only_on_pages_one_and_two(self):
        layout = _layout()
        p1_notes = [b for b in _blocks(layout, 0) if b.get('type') == 'text']
        p2_notes = [b for b in _blocks(layout, 1) if b.get('type') == 'text']
        self.assertEqual(len(p1_notes), 1)
        self.assertEqual(p1_notes[0].get('content'), '')
        self.assertEqual(p1_notes[0].get('x'), 6)
        self.assertEqual(p1_notes[0].get('w'), 6)
        self.assertEqual(p1_notes[0].get('y'), 0)
        self.assertEqual(p1_notes[0].get('h'), 18)
        self.assertEqual(len(p2_notes), 2)
        left, right = sorted(p2_notes, key=lambda block: block.get('x'))
        self.assertEqual(left.get('content'), '')
        self.assertEqual(right.get('content'), '')
        self.assertEqual(left.get('x'), 0)
        self.assertEqual(right.get('x'), 6)
        self.assertEqual(left.get('w'), 6)
        self.assertEqual(right.get('w'), 6)
        self.assertEqual(left.get('y'), right.get('y'))
        self.assertEqual(left.get('h'), 4)
        self.assertEqual(right.get('h'), 4)
        for index in (2, 3):
            texts = [b for b in _blocks(layout, index) if b.get('type') == 'text']
            self.assertEqual(texts, [])

    def test_default_has_no_spacer(self):
        layout = _layout()
        for page in layout['pages']:
            types = [b.get('type') for b in page['blocks']]
            self.assertNotIn('spacer', types)

    def test_shot_chart_is_page_two_only_and_play_type_stays_out(self):
        layout = _layout()
        self.assertEqual(len(layout['pages']), 4)
        for index, page in enumerate(layout['pages']):
            charts = [b for b in page['blocks'] if b.get('type') == 'shot_chart']
            if index == 1:
                self.assertEqual(len(charts), 1)
            else:
                self.assertEqual(charts, [])
            for block in page['blocks']:
                self.assertNotEqual(block.get('table_key'), 'play_type')

    def test_builtin_keys_are_allowlisted(self):
        layout = _layout()
        if report_layout is not None:
            self.assertNotIn('lineup_dict', report_layout.ALLOWED_TABLE_KEYS)
            self.assertEqual(
                report_layout.ALLOWED_TABLE_KEYS,
                ALLOWED_TABLE_KEYS,
            )
        for page in layout['pages']:
            for block in page['blocks']:
                self.assertIn(block['type'], ALLOWED_BLOCK_TYPES)
                if block['type'] == 'builtin_table':
                    self.assertIn(block['table_key'], ALLOWED_TABLE_KEYS)
                    self.assertNotEqual(block['table_key'], 'lineup_dict')

    def test_page_one_score_and_four_factors(self):
        page1 = _blocks(_layout(), 0)
        self.assertEqual(
            set(_table_keys(page1)),
            {'score_group', 't_adv_df', 'adv_df'},
        )
        texts = [b for b in page1 if b.get('type') == 'text']
        self.assertEqual(len(texts), 1)
        self.assertEqual(texts[0].get('x'), 6)
        self.assertEqual(texts[0].get('w'), 6)
        self.assertEqual(texts[0].get('y'), 0)
        score = [b for b in page1 if b.get('table_key') == 'score_group'][0]
        four = [b for b in page1 if b.get('table_key') == 't_adv_df'][0]
        advanced = [b for b in page1 if b.get('table_key') == 'adv_df'][0]
        self.assertEqual(score.get('x'), 0)
        self.assertEqual(score.get('w'), 6)
        self.assertEqual(four.get('x'), 0)
        self.assertEqual(four.get('w'), 6)
        self.assertEqual(four.get('y'), score.get('y') + score.get('h'))
        self.assertEqual(advanced.get('x'), 0)
        self.assertEqual(advanced.get('w'), 6)
        self.assertEqual(advanced.get('h'), 6)
        self.assertEqual(advanced.get('y'), four.get('y') + four.get('h'))
        stack_h = score.get('h') + four.get('h') + advanced.get('h')
        self.assertEqual(texts[0].get('h'), stack_h)
        rotations = [b for b in page1 if b.get('type') == 'rotation']
        self.assertEqual(len(rotations), 1)
        rotation = rotations[0]
        self.assertEqual(rotation.get('x'), 0)
        self.assertEqual(rotation.get('w'), 12)
        self.assertEqual(rotation.get('y'), stack_h)
        self.assertGreaterEqual(rotation.get('h'), 1)
        self.assertNotIn('src', rotation)
        self.assertNotIn('figure', rotation)

    def test_page_two_team_and_key_only(self):
        self.assertEqual(
            set(_table_keys(_blocks(_layout(), 1))),
            {'t_df', 'k_df'},
        )

    def test_page_three_both_player_tables(self):
        blocks = _blocks(_layout(), 2)
        self.assertEqual(
            set(_table_keys(blocks)),
            {'p_df_home', 'p_df_away'},
        )
        home = [b for b in blocks if b.get('table_key') == 'p_df_home'][0]
        away = [b for b in blocks if b.get('table_key') == 'p_df_away'][0]
        self.assertEqual(home.get('w'), 12)
        self.assertEqual(away.get('w'), 12)
        self.assertLess(away.get('y'), home.get('y'))

    def test_page_four_both_lineup_tables(self):
        blocks = _blocks(_layout(), 3)
        self.assertEqual(
            set(_table_keys(blocks)),
            {'lineup_home', 'lineup_away'},
        )
        home = [b for b in blocks if b.get('table_key') == 'lineup_home'][0]
        away = [b for b in blocks if b.get('table_key') == 'lineup_away'][0]
        self.assertEqual(home.get('w'), 12)
        self.assertEqual(away.get('w'), 12)
        self.assertLess(away.get('y'), home.get('y'))

    def test_page_two_chart_sits_under_key_stats_and_note_stays_short(self):
        page2 = _blocks(_layout(), 1)
        team = [b for b in page2 if b.get('table_key') == 't_df'][0]
        key = [b for b in page2 if b.get('table_key') == 'k_df'][0]
        chart = [b for b in page2 if b.get('type') == 'shot_chart'][0]
        notes = sorted(
            [b for b in page2 if b.get('type') == 'text'],
            key=lambda block: block.get('x'),
        )
        self.assertEqual(team['y'], 0)
        self.assertEqual(key['y'], team['y'] + team['h'])
        self.assertEqual(chart['x'], 0)
        self.assertEqual(chart['w'], 12)
        self.assertEqual(chart['y'], key['y'] + key['h'])
        self.assertEqual(chart['h'], 20)
        self.assertNotIn('src', chart)
        self.assertEqual(len(notes), 2)
        self.assertEqual(notes[0]['x'], 0)
        self.assertEqual(notes[1]['x'], 6)
        self.assertEqual(notes[0]['w'], 6)
        self.assertEqual(notes[1]['w'], 6)
        self.assertEqual(notes[0]['y'], chart['y'] + chart['h'])
        self.assertEqual(notes[1]['y'], notes[0]['y'])
        self.assertEqual(notes[0]['h'], 4)
        self.assertEqual(notes[1]['h'], 4)
        self.assertEqual(notes[0].get('content'), '')
        self.assertEqual(notes[1].get('content'), '')
        self.assertNotIn('spacer', [b.get('type') for b in page2])
        self.assertLess(_occupied_rows(page2), 58)


class PaperAndStorageTests(unittest.TestCase):
    def test_a4_portrait_not_landscape(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        self.assertEqual(report_layout.A4_WIDTH_MM, 210)
        self.assertEqual(report_layout.A4_HEIGHT_MM, 297)
        self.assertGreater(report_layout.A4_HEIGHT_MM, report_layout.A4_WIDTH_MM)
        self.assertEqual(report_layout.GRID_COLUMNS, 12)
        import os
        css_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            'assets',
            'report.css',
        )
        with open(css_path, 'r', encoding='utf-8') as handle:
            css = handle.read()
        self.assertIn('max-width: 210mm', css)
        self.assertIn('height: 297mm', css)
        self.assertIn('padding: 4mm 6mm calc(6mm - 2px);', css)
        self.assertIn('padding: 4mm 6mm calc(6mm - 2px) !important;', css)
        self.assertNotIn('padding: 4mm 6mm 6mm', css)
        self.assertIn('size: A4 portrait', css)
        self.assertNotIn('size: A4 landscape', css)

    def test_storage_key_includes_game_id(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        self.assertEqual(
            report_layout.layout_storage_key('abc'),
            'splashboard.report.layout.abc',
        )
        self.assertNotEqual(
            report_layout.layout_storage_key('abc'),
            report_layout.layout_storage_key('def'),
        )

    def test_missing_game_id_has_no_storage_key(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        with self.assertRaises(ValueError):
            report_layout.layout_storage_key('')
        with self.assertRaises(ValueError):
            report_layout.layout_storage_key(None)


class ImageUploadTests(unittest.TestCase):
    def test_accepts_raster_at_limit(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        for mime in ('image/jpeg', 'image/png', 'image/webp'):
            report_layout.validate_image_upload(mime=mime, size_bytes=1_000_000)

    def test_rejects_oversize(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        with self.assertRaises(ValueError):
            report_layout.validate_image_upload(mime='image/png', size_bytes=1_000_001)

    def test_rejects_svg_gif_and_empty(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        with self.assertRaises(ValueError):
            report_layout.validate_image_upload(mime='image/svg+xml', size_bytes=100)
        with self.assertRaises(ValueError):
            report_layout.validate_image_upload(mime='image/gif', size_bytes=100)
        with self.assertRaises(ValueError):
            report_layout.validate_image_upload(mime='image/png', size_bytes=0)


class ReadOnlyAndPdfContractTests(unittest.TestCase):
    def test_builtin_blocks_do_not_store_cell_values(self):
        layout = _layout()
        for page in layout['pages']:
            for block in page['blocks']:
                if block.get('type') == 'builtin_table':
                    self.assertNotIn('cells', block)
                    self.assertNotIn('cell_styles', block)

    def test_no_cell_style_api(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        self.assertFalse(hasattr(report_layout, 'set_cell_bold'))
        self.assertFalse(hasattr(report_layout, 'set_cell_background'))

    def test_pdf_export_is_portrait_a4_in_page_order(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        spec = report_layout.pdf_export_spec()
        self.assertEqual(spec['orientation'], 'portrait')
        self.assertEqual(spec['page_format'], 'a4')
        self.assertEqual(spec['page_order'], 'layout_pages')
        self.assertEqual(spec['title_dot'], 'filled_circle')
        self.assertEqual(spec['starter_s'], 'stroked_circle')
        self.assertIn('report-toolbar', spec['no_print_selectors'])
        self.assertIn('report-page-list', spec['no_print_selectors'])
        self.assertIn('grid-stack-item-handle', spec['no_print_selectors'])
        self.assertIn('report-page-delete', spec['no_print_selectors'])
        self.assertIn('report-dialog', spec['no_print_selectors'])
        self.assertEqual(spec['filename'], 'match_date_yyyymmdd')
        self.assertEqual(spec['filename_fallback'], 'splashboard-report.pdf')
        self.assertEqual(spec['engine'], 'jspdf_dom')
        self.assertTrue(spec['compress'])
        self.assertEqual(spec['text'], 'selectable')
        self.assertEqual(spec['visual'], 'approximate')
        self.assertEqual(spec['font'], 'Noto Sans TC')
        self.assertEqual(spec['shot_chart_image'], 'png')
        self.assertEqual(spec['shot_chart_timeout_ms'], 8000)
        self.assertEqual(spec['font_url'], '/assets/NotoSansTC-Regular.ttf')
        self.assertTrue(spec['font_url'].startswith('/assets/'))
        self.assertTrue(spec['font_url'].endswith('.ttf'))
        self.assertNotIn('jsdelivr', spec['font_url'])
        self.assertEqual(spec['font_styles'], ('normal',))
        self.assertEqual(spec['scale'], 'axis_separate')
        self.assertEqual(spec['cell_text_baseline'], 'middle')
        self.assertEqual(spec['cell_clip'], 'item_box')
        self.assertTrue(spec['pdf_reveal_paper'])
        self.assertTrue(spec['pdf_refit_after_reveal'])
        self.assertEqual(spec['bold'], 'offset_duplicate')
        self.assertEqual(spec['bold_offset_mm'], 0.15)
        self.assertEqual(spec['bold_min_weight'], 600)
        self.assertEqual(spec['table_style'], 'as_on_screen')
        self.assertTrue(spec['rich_text_notes'])
        self.assertTrue(spec['nested_lists_support'])
        self.assertEqual(spec['image_format'], 'png')
        self.assertEqual(spec['fallback'], 'print')
        self.assertEqual(spec['export_busy'], 'disable_button')
        self.assertNotEqual(spec['engine'], 'html2canvas')

    def test_report_keeps_jersey_zero_and_flate_compresses_pdf(self):
        import os
        assets_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'assets')
        with open(os.path.join(assets_dir, 'report_blocks.js'), encoding='utf-8') as handle:
            blocks_js = handle.read()
        with open(os.path.join(assets_dir, 'report_pdf.js'), encoding='utf-8') as handle:
            pdf_js = handle.read()
        blank = blocks_js.split('function isBlankZero', 1)[1].split('function formatCell', 1)[0]
        self.assertIn("col === '+/-' || col === '#'", blank)
        self.assertIn("val === 0 || val === '0' || val === '0.0'", blank)
        export_fn = pdf_js.split('function exportPapersToPdf', 1)[1].split('Object.assign(R, {', 1)[0]
        self.assertIn('compress: true', export_fn)
        self.assertNotIn("'FAST'", export_fn)
        self.assertNotIn('"FAST"', export_fn)
        measurer = blocks_js.split('function pdfMeasurerDoc', 1)[1].split('function armPdfHeaderMeasure', 1)[0]
        self.assertNotIn('compress: true', measurer)

    def test_pdf_filename_uses_match_date(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        self.assertEqual(
            report_layout.pdf_filename({'date': '2026年04月11日'}),
            '20260411.pdf',
        )
        self.assertEqual(
            report_layout.pdf_filename({'date': '2026-04-11'}),
            '20260411.pdf',
        )
        self.assertEqual(report_layout.pdf_filename({}), 'splashboard-report.pdf')
        self.assertEqual(report_layout.pdf_filename(None), 'splashboard-report.pdf')

    def test_player_and_lineup_skip_four_factors_header_group(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        spec = report_layout.report_header_groups_spec()
        self.assertEqual(spec['four_factors_label'], 'FOUR FACTORS')
        self.assertEqual(spec['four_factors_tables'], ('t_adv_df',))
        self.assertEqual(
            spec['no_four_factors_tables'],
            ('p_df_home', 'p_df_away', 'lineup_home', 'lineup_away'),
        )
        import os
        js_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            'assets',
            'report_blocks.js',
        )
        with open(js_path, 'r') as f:
            js = f.read()
        self.assertIn('function skipFourFactorsGroup', js)
        self.assertIn("tableKey === 'p_df_home'", js)
        self.assertIn("tableKey === 'lineup_away'", js)
        self.assertIn("groupedHeader(columns, tableKey)", js)
        self.assertIn("text: 'FOUR FACTORS'", js)
        self.assertIn("name: 'Points in the Paint'", js)
        self.assertIn("name: 'Second Chance Points'", js)
        self.assertIn("name: 'Fast Break Points'", js)
        self.assertIn("name: 'Points off Turnovers'", js)
        self.assertIn("var KEY_STATS = ['PIP', 'SCP', 'FBP', 'POT']", js)
        skip_fn = js.split('function skipFourFactorsGroup')[1].split('function groupedHeader')[0]
        self.assertNotIn('t_adv_df', skip_fn)

    def test_report_pair_tables_share_stat_widths(self):
        import os
        root = os.path.dirname(os.path.dirname(__file__))
        with open(os.path.join(root, 'assets', 'report_blocks.js'), encoding='utf-8') as handle:
            js = handle.read()
        with open(os.path.join(root, 'assets', 'report_pdf.js'), encoding='utf-8') as handle:
            pdf_js = handle.read()
        self.assertIn('function syncPairColumnWidths', js)
        self.assertIn("['p_df_home', 'p_df_away']", js)
        self.assertIn("['lineup_home', 'lineup_away']", js)
        self.assertIn("col === 'Player'", js)
        self.assertIn("col === 'Lineup'", js)
        pair = js.split('function syncPairColumnWidths', 1)[1].split('function schedulePairWidths', 1)[0]
        self.assertIn('floors._nameNeed', pair)
        self.assertIn('sharedSpare', pair)
        self.assertIn('Math.floor(sharedSpare / statCols.length)', pair)
        self.assertIn('index < leftoverPx', pair)
        self.assertIn('entry.hostW - statSum - nameNeed', pair)
        self.assertNotIn('nameW = Math.max(nameFloor, hostW - statSum)', pair)
        self.assertIn('function pdfHeaderFloorPx', js)
        header_floor = js.split('function pdfHeaderFloorPx', 1)[1].split('function measureLeafFloors', 1)[0]
        self.assertIn('PDF_FAKE_BOLD_MM', header_floor)
        self.assertIn('+ 0.8', header_floor)
        self.assertIn('pdf.getTextWidth(text)', header_floor)
        self.assertIn('function armPdfHeaderMeasure', js)
        export_fn = pdf_js.split('function exportPapersToPdf', 1)[1].split('Object.assign(R, {', 1)[0]
        self.assertIn('state.pdfMeasurer = pdf', export_fn)
        self.assertIn('R.PAIR_WIDTHS.forEach(R.syncPairColumnWidths)', export_fn)
        measure = js.split('function measureTableMaxContentWidth', 1)[1].split('function csvBlockTitle', 1)[0]
        self.assertIn("querySelector('colgroup')", measure)
        self.assertIn('cg.remove()', measure)
        with open(os.path.join(root, 'assets', 'ag_grid_cells.js'), encoding='utf-8') as handle:
            cells = handle.read()
        pad = cells.split('function readLineupCellPadding', 1)[1].split('function readLineupRowLabel', 1)[0]
        self.assertIn('borderLeftWidth', pad)
        self.assertIn('borderRightWidth', pad)

    def test_pdf_draw_uses_separate_scale_middle_baseline_and_fake_bold(self):
        import os
        assets_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'assets')
        js = '\n'.join(
            open(os.path.join(assets_dir, name), encoding='utf-8').read()
            for name in ('report_blocks.js', 'report_canvas.js', 'report_pdf.js')
        )
        self.assertIn('function paperScale', js)
        self.assertIn('A4_WIDTH_MM = 210', js)
        self.assertIn('A4_HEIGHT_MM = 297', js)
        self.assertIn('A4_WIDTH_MM / paperRect.width', js)
        self.assertIn('A4_HEIGHT_MM / paperRect.height', js)
        self.assertIn("orientation: 'portrait'", js)
        self.assertIn("baseline: 'middle'", js)
        self.assertIn('PDF_FAKE_BOLD_MM = 0.15', js)
        self.assertIn('fontWeightNum', js)
        self.assertIn('bold: fontWeightNum(style) >= 600', js)
        self.assertIn('function drawTitleDot', js)
        self.assertIn('function drawStarterCircle', js)
        self.assertIn("pdf.circle(box.x + box.w / 2, box.y + box.h / 2, radius, 'F')", js)
        self.assertIn("pdf.circle(box.x + box.w / 2, box.y + box.h / 2, radius, 'S')", js)
        self.assertNotIn("pdf.addFont('NotoSansTC-Regular.ttf', REPORT_FONT_NAME, 'bold')", js)
        self.assertIn("pdf.addFileToVFS('NotoSansTC-Regular.ttf', reportFontBinary)", js)
        self.assertIn("document.getElementById('report-font-url')", js)
        self.assertIn('fetch(reportFontUrl())', js)
        self.assertNotIn('fetch(REPORT_FONT_URL)', js)
        self.assertIn('function boxOutsideClip', js)
        self.assertIn('function clipBoxIsUsable', js)
        self.assertIn('drawTableCell(pdf, cell, paperRect, scale, clip)', js)
        self.assertIn("cell.classList.contains('braves-group-end')", js)
        self.assertIn('pdf.setDrawColor(203, 213, 225)', js)
        self.assertIn('revealPaperForPdf', js)
        self.assertIn('report-header-credit', js)
        self.assertIn('refitPaperForPdf', js)
        self.assertIn('function resolveOverlaps', js)
        self.assertIn('function snapshotNodeYs', js)
        self.assertIn('return b.y - a.y', js)
        self.assertIn('report-block-title-row', js)
        self.assertIn('fitTableBlocksOnGrid', js)
        self.assertIn('function measureTableBlockPx', js)
        self.assertIn('return titleH + Math.max(cloneH, liveH);', js)
        self.assertNotIn('bodyH * nBody', js)
        self.assertNotIn('fromRows', js)
        self.assertIn('function tableHugH', js)
        self.assertIn('function gridContentInsetY', js)
        self.assertNotIn('bodyRows >= 6', js)
        self.assertIn('clone.scrollHeight', js)
        self.assertIn("paper.scrollIntoView({ block: 'start'", js)
        self.assertNotIn(
            "item.querySelector('.grid-stack-item-content') || item",
            js,
        )


class ReportTableComponentTests(unittest.TestCase):
    def test_report_helper_is_not_ag_grid(self):
        from synergy_reporter import report_components
        self.assertFalse(hasattr(report_components, 'create_ag_grid'))
        self.assertFalse(hasattr(report_components, 'create_report_table'))
        host = report_components.render_builtin_table('k_df', {}, {}, {}, 't1')
        self.assertEqual(host.className, 'report-table-host')

    def test_workspace_is_shell_without_hidden_table_templates(self):
        from dash import html as dash_html
        from synergy_reporter.report_components import render_report_workspace
        ws = render_report_workspace(None, {}, {}, {}, 'gid', rotation_json='{"data":[1]}')
        markup = str(ws)
        self.assertIn('report-table-data', markup)
        self.assertIn('report-rotation-figure', markup)
        self.assertIn('report-shot-chart', markup)
        self.assertIn('report-font-url', markup)
        from asset_url import font_fetch_url
        self.assertIn(font_fetch_url(), markup)
        self.assertIn('report-workspace', markup)
        self.assertNotIn('report-tpl-item-table', markup)
        self.assertNotIn('report-templates', markup)

        def _walk(node, acc=None):
            acc = acc or []
            acc.append(node)
            children = getattr(node, 'children', None)
            if isinstance(children, (list, tuple)):
                for child in children:
                    _walk(child, acc)
            elif children is not None and not isinstance(children, str):
                _walk(children, acc)
            return acc

        fig_el = next(n for n in _walk(ws) if getattr(n, 'id', None) == 'report-rotation-figure')
        self.assertEqual(type(fig_el).__name__, type(dash_html.Div()).__name__)
        self.assertEqual(fig_el.children, '{"data":[1]}')

    def test_header_renders_two_lines_with_venue_after_time(self):
        from synergy_reporter.report_components import render_header
        header = render_header({
            'home_team': 'Braves',
            'away_team': 'Lions',
            'home_score': '88',
            'away_score': '79',
            'date': '2026年04月11日',
            'time': '17:00',
            'venue': 'Arena',
        })
        self.assertEqual(len(header.children), 2)
        title = header.children[0].children
        meta_row = header.children[1].children
        meta = meta_row[1].children
        credit = meta_row[2].children
        self.assertEqual(credit, 'Designed by Wei-Hao Lin')
        self.assertIn('Braves', title)
        self.assertIn('Lions', title)
        self.assertIn('88', title)
        self.assertIn('@', title)
        self.assertTrue(title.index('Lions') < title.index('@') < title.index('Braves'))
        self.assertIn('Arena', meta)
        self.assertIn('17:00', meta)
        self.assertIn('2026年04月11日', meta)
        self.assertNotIn('Arena', title)

    def test_captioned_title_uses_team_pipe_and_kind(self):
        from synergy_reporter.report_components import _table_heading
        heading = _table_heading('p_df_home', {'home_team': 'Braves'})
        self.assertEqual(heading, 'Braves | Player Stats')
        heading = _table_heading('lineup_away', {'away_team': 'Lions'})
        self.assertEqual(heading, 'Lions | Lineup Stats')

    def test_report_canvas_drops_lineup_slice_and_keeps_se_handle(self):
        import os
        assets_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'assets')
        js = '\n'.join(
            open(os.path.join(assets_dir, name), encoding='utf-8').read()
            for name in ('report_blocks.js', 'report_canvas.js', 'report_pdf.js')
        )
        self.assertNotIn('function maxLineupRows', js)
        self.assertNotIn('rows.slice(0, maxLineupRows', js)
        self.assertIn('snapImageAspect', js)
        self.assertIn('syncPageListSticky', js)
        self.assertIn('markPaperOverflow', js)
        self.assertIn('function clampItemToPaper', js)
        self.assertIn("type === 'rotation'", js)
        self.assertIn('staticPlot: true', js)
        self.assertIn('Plotly.toImage', js)
        self.assertIn('Plotly.react', js)
        self.assertIn('noResize: true', js)
        self.assertIn('var LAYOUT_VERSION = 5', js)
        self.assertIn('var CELL_HEIGHT = 18', js)
        self.assertIn('function closeShrinkGaps', js)
        self.assertIn('function migrateV4Layout', js)
        self.assertIn('function migrateV3Layout', js)
        self.assertIn('function teamStripeColor', js)
        self.assertIn('match.away_team', js)
        boot = js.split('function bootReport', 1)[1].split('function widgetFromBlock', 1)[0]
        self.assertIn('stored.version === 3', boot)
        self.assertIn('stored.version === 4', boot)
        self.assertIn('migrateV3Layout(stored)', boot)
        self.assertIn('migrateV4Layout(stored)', boot)
        self.assertLess(boot.find('migrateV3Layout(stored)'), boot.find('applyStoredLayout(stored)'))
        hydrate = js.split('function hydratePage', 1)[1].split('function restoreVisiblePage', 1)[0]
        self.assertLess(
            hydrate.find('resolveOverlaps(grid, originY)'),
            hydrate.find('closeShrinkGaps(grid, originY, originH)'),
        )
        self.assertIn('snapshotNodeHs(grid)', hydrate)
        pdf_refit = js.split('function refitPaperForPdf', 1)[1].split('function exportPapersToPdf', 1)[0]
        self.assertLess(
            pdf_refit.find('resolveOverlaps(grid, originY)'),
            pdf_refit.find('closeShrinkGaps(grid, originY, originH)'),
        )
        self.assertIn('No shot chart for this game.', js)
        self.assertIn('Could not load shot chart.', js)
        self.assertIn('function drawShotChartImage', js)
        self.assertIn('report-shot-chart-host', js)
        shot_draw = js.split('function drawShotChartImage', 1)[1].split('function setPdfBusy', 1)[0]
        self.assertIn('8000', shot_draw)
        self.assertIn('addImage', shot_draw)
        raster = js.split('function rasterShotChart', 1)[1].split('function drawShotChartImage', 1)[0]
        self.assertIn("toDataURL('image/png')", raster)
        self.assertIn('var SHOT_COURT_SCALE = 0.75', js)
        self.assertIn('var SHOT_NAME_BLOCK_PX = 20', js)
        estimate = js.split('function shotChartEstimatePx', 1)[1].split('function whenImageReady', 1)[0]
        self.assertIn('SHOT_COURT_SCALE', estimate)
        self.assertNotIn('(width - 24) / 2', estimate)
        css = '\n'.join(
            open(os.path.join(assets_dir, name), encoding='utf-8').read()
            for name in ('report.css', 'tables.css')
        )
        court_css = css.split('.report-shot-chart-host', 1)[1].split('.report-shot-chart-empty', 1)[0]
        self.assertIn('--shot-court-w: 285.0375px', court_css)
        self.assertIn('font-size: 12px', court_css)
        self.assertIn('font-weight: 700', court_css)
        self.assertIn('align-items: center', court_css)
        self.assertNotIn('gap: 8px', court_css)
        self.assertIn('var ROTATION_FONT_SCALE = 0.75', js)
        self.assertNotIn("title.textContent = ROTATION_TITLE", js)
        self.assertIn('No rotation chart for this game.', js)
        self.assertIn('Could not load rotation.', js)
        self.assertIn("stored.version !== LAYOUT_VERSION", js)
        self.assertIn("event.key === 'Enter'", js)
        self.assertIn('naturalWidth', js)
        self.assertIn('This export will crop content that sits outside A4.', js)
        self.assertIn('data-aspect', js)
        self.assertNotIn('src: src,\n                w: 6,\n                h: 5', js)
        self.assertIn('data-base-h', js)
        self.assertIn('function reorderPages', js)
        self.assertIn('Math.max(NOTE_MIN_H, Math.ceil((contentHeight + chromeY) / cell))', js)
        self.assertIn('w: currentW', js)
        self.assertIn("val.indexOf('%') !== -1", js)
        self.assertNotIn("val === '0.0%'", js)
        self.assertIn("val.charAt(0) === '.'", js)
        self.assertIn('function headerLabel', js)
        self.assertIn("return 'AS'", js)
        self.assertIn("return 'PT'", js)
        self.assertIn("text: 'Key Stats'", js)
        self.assertIn('report-lineup-name', js)
        self.assertIn('function lineupNameLines', js)
        self.assertIn('function isCsvLabelHeader', js)
        self.assertIn('function csvDefaultW', js)
        self.assertIn('function locksResize', js)
        self.assertIn('blockLocksSize(type) || isReportTable(type)', js)
        self.assertIn("return CSV_OFFENSE_TITLE", js)
        self.assertIn("return CSV_DEFENSE_TITLE", js)
        self.assertIn("lower.slice(-8) === '_off.csv'", js)
        self.assertIn("lower.slice(-8) === '_def.csv'", js)
        self.assertIn('csvBlockTitle(file.name, coloring)', js)
        self.assertIn('function commitTableResize', js)
        self.assertIn('function applyCsvColumns', js)
        csv_cols = js.split('function applyCsvColumns', 1)[1].split('function paintCsvTable', 1)[0]
        self.assertIn('var share = Math.floor(leftover / count);', csv_cols)
        self.assertNotIn('leftover / labels.length', csv_cols)
        self.assertIn('widths.push(floors[b] + share + (b < rem ? 1 : 0));', csv_cols)
        floors_fn = js.split('function measureCsvFloors', 1)[1].split('function applyCsvColGroup', 1)[0]
        self.assertNotIn('if (!label)', floors_fn)
        self.assertIn('pairTextWidth(cell)', floors_fn)
        self.assertIn('data-resize-start-h', js)
        self.assertIn("coloring === 'ppp' ? 6 : 12", js)
        self.assertIn("title.setAttribute('contenteditable', 'true')", js)
        self.assertIn("text.replace(/[\\r\\n]+/g, ' ')", js)
        self.assertIn('insertParagraph', js)
        self.assertIn('blockLocksSize(block.type) ? w : 1', js)
        csv_bind = js.split('function bindCsvTitles', 1)[1].split('function initScrollSpy', 1)[0]
        self.assertNotIn('showNoteToolbar', csv_bind)
        menu_css = css.split('.report-table-menu {', 1)[1].split('}', 1)[0]
        self.assertNotIn('min-width: 280px', menu_css)
        menu_hug = css.split('#report-table-menu {', 1)[1].split('}', 1)[0]
        self.assertIn('display: flex', menu_hug)
        self.assertIn('flex-direction: column', menu_hug)
        self.assertIn('align-items: stretch', menu_hug)
        self.assertIn('width: max-content', menu_hug)
        item_hug = css.split('#report-table-menu .report-table-menu-item {', 1)[1].split('}', 1)[0]
        self.assertIn('width: auto', item_hug)
        self.assertNotIn('width: 100%', item_hug)
        label_hug = css.split('#report-table-menu .mantine-Menu-itemLabel {', 1)[1].split('}', 1)[0]
        self.assertIn('flex: none', label_hug)
        self.assertIn('width: auto', label_hug)
        self.assertIn('white-space: nowrap', css.split('.report-table-menu-item {', 1)[1].split('}', 1)[0])
        self.assertIn('.report-block-title-row .report-csv-title', css)
        csv_title_css = css.split('.report-block-title-row .report-csv-title', 1)[1].split('}', 1)[0]
        self.assertIn('text-overflow: ellipsis', csv_title_css)
        self.assertIn('white-space: nowrap', csv_title_css)
        self.assertIn('td.report-lineup-name', css)
        self.assertIn('white-space: normal', css)
        second_head = css.split('.report-js-table thead tr:nth-child(2) th', 1)[1].split('}', 1)[0]
        self.assertIn('padding-left: 0', second_head)
        self.assertIn('padding-right: 0', second_head)
        self.assertIn('font-size: 7.5px', second_head)
        lineup_head = css.split('.braves-lineup-grid .ag-header-cell:is(', 1)[1].split('}', 1)[0]
        self.assertIn('[col-id="PIP"]', lineup_head)
        self.assertIn('padding-left: 0 !important', lineup_head)
        self.assertIn('font-size: 10px !important', lineup_head)
        self.assertNotIn('[col-id="Min"]', lineup_head)
        self.assertNotIn('measureContentPx(item) + 3', js)
        self.assertIn('function syncPageOneSideNote', js)
        self.assertNotIn('clone.className = card.className', js)
        self.assertIn("clone.className = measureClass", js)
        self.assertIn("clone.style.inset = 'auto'", js)
        measure_fn = js.split('function measureContentPx', 1)[1].split('function measureBlockH', 1)[0]
        self.assertNotIn('grid-stack-item-content', measure_fn)
        self.assertIn('report-block-card-table', measure_fn)
        draw_note = js.split('function drawNote', 1)[1].split('function drawImageBlock', 1)[0]
        self.assertNotIn('lineH * 0.4 > maxY', draw_note)
        self.assertIn('if (cursorY >= maxY)', draw_note)

    def test_note_pdf_and_paste_drop_invisible_chars(self):
        import os
        import re
        assets_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'assets')
        js = '\n'.join(
            open(os.path.join(assets_dir, name), encoding='utf-8').read()
            for name in ('report_blocks.js', 'report_canvas.js', 'report_pdf.js')
        )
        found = re.search(r'var REPORT_INVISIBLE_CHARS = (/.*?/g);', js)
        self.assertIsNotNone(found)
        body = found.group(1)[1:-2]
        pattern = bytes(body, 'utf-8').decode('unicode_escape')
        rx = re.compile(pattern)
        self.assertEqual(rx.sub('', '是\u200b 5 STOPS'), '是 5 STOPS')
        self.assertEqual(rx.sub('', '開\u2009\u2009 2'), '開 2')
        self.assertEqual(rx.sub('', '是\ufeff5'), '是5')
        self.assertEqual(rx.sub('', '全\u3000形'), '全\u3000形')
        self.assertEqual(rx.sub('', 'a\u00a0b'), 'a\u00a0b')
        self.assertEqual(rx.sub('', 'en\u2002sp'), 'en\u2002sp')
        self.assertEqual(rx.sub('', 'em\u2003sp'), 'em\u2003sp')
        self.assertEqual(rx.sub('', '普通 空格'), '普通 空格')
        line = js.split('var REPORT_INVISIBLE_CHARS = ', 1)[1].split('\n', 1)[0]
        for kept in ('\\u3000', '\\u00A0', '\\u2002', '\\u2003', '\\u0020'):
            self.assertNotIn(kept, line)
        draw_note = js.split('function drawNote', 1)[1].split('function drawImageBlock', 1)[0]
        self.assertIn('stripReportInvisibleChars(node.textContent || \'\')', draw_note)
        self.assertLess(
            draw_note.find('stripReportInvisibleChars(node.textContent'),
            draw_note.find('pdf.getTextWidth(w)'),
        )
        bind = js.split('function bindTextBlocks', 1)[1].split('function bindCsvTitles', 1)[0]
        self.assertIn("addEventListener('paste'", bind)
        self.assertIn('stripReportInvisibleIn(note)', bind)

    def test_toolbar_add_table_is_icon_menu(self):
        from synergy_reporter.report_components import render_toolbar
        import dash_mantine_components as dmc
        toolbar = render_toolbar()
        self.assertEqual(type(toolbar).__name__, type(dmc.Group()).__name__)
        markup = str(toolbar)
        self.assertIn('tabler:table', markup)
        self.assertIn('Add table', markup)
        self.assertIn('tabler:chart-bar', markup)
        self.assertNotIn('tabler:timeline', markup)
        self.assertIn('Add rotation', markup)
        self.assertIn('report-add-rotation', markup)
        self.assertIn('tabler:ball-basketball', markup)
        self.assertIn('Add shot chart', markup)
        self.assertIn('report-add-shot-chart', markup)
        self.assertLess(markup.find('report-add-rotation'), markup.find('report-add-shot-chart'))
        self.assertIn('report-table-menu', markup)
        self.assertIn('Reset layout', markup)
        self.assertIn('tabler:restore', markup)
        self.assertNotIn('report-add-table-key', markup)
        self.assertNotIn('html.Select', markup)
        self.assertNotIn('Player Box', markup)
        player_pos = markup.find('Home Player Stats')
        lineup_pos = markup.find('Home Lineup Stats')
        self.assertGreater(player_pos, 0)
        self.assertGreater(lineup_pos, player_pos)
        self.assertLess(markup.find('Away Player Stats'), markup.find('Home Player Stats'))
        self.assertLess(markup.find('Away Lineup Stats'), markup.find('Home Lineup Stats'))
        self.assertLess(markup.find('Pace & Four Factors'), markup.find('Advanced Stats'))
        self.assertLess(markup.find('Advanced Stats'), markup.find('Team Stats'))
        self.assertLess(markup.find('Team Stats'), markup.find('Key Stats'))
        self.assertLess(markup.find('Key Stats'), markup.find('Away Player Stats'))
        self.assertLess(markup.find('Home Lineup Stats'), markup.find('Import from Play-type CSV File'))
        self.assertLess(
            markup.find('Import from Play-type CSV File'),
            markup.find('Import from CSV File'),
        )
        self.assertIn('data-csv-import', markup)
        self.assertIn('report-table-menu-divider', markup)
        import os
        root = os.path.dirname(os.path.dirname(__file__))
        with open(os.path.join(root, 'assets', 'report_canvas.js'), encoding='utf-8') as handle:
            canvas = handle.read()
        self.assertIn("input.id = 'report-csv-upload'", canvas)
        self.assertIn("input.type = 'file'", canvas)

    def test_page_list_has_add_but_no_minus(self):
        from synergy_reporter.report_components import render_page_list
        page_list = render_page_list(4)
        markup = str(page_list)
        self.assertIn('report-add-page', markup)
        self.assertNotIn('report-remove-page', markup)
        self.assertNotIn('report-page-remove', markup)

    def test_page_list_callback_children_are_buttons_not_a_stack(self):
        from synergy_reporter.report_components import page_list_buttons, render_page_list
        buttons = page_list_buttons(3)
        self.assertEqual(len(buttons), 4)
        self.assertNotEqual(type(buttons).__name__, 'Stack')
        stack = render_page_list(3)
        self.assertEqual(stack.id, 'report-page-list')
        self.assertEqual(len(stack.children), 4)

    def test_apply_page_cmd_add_and_delete_use_patch(self):
        from dash import Patch
        from synergy_reporter.report_components import apply_page_cmd
        added, add_btns = apply_page_cmd(
            {'op': 'add', 'id': 'page-x', 'ids': ['page-1', 'page-x']},
            {},
        )
        self.assertIsInstance(added, Patch)
        self.assertEqual(len(add_btns), 3)
        deleted, del_btns = apply_page_cmd(
            {'op': 'delete', 'index': 0, 'ids': ['page-2']},
            {},
        )
        self.assertIsInstance(deleted, Patch)
        self.assertEqual(len(del_btns), 2)
        from dash import no_update
        empty, empty_btns = apply_page_cmd(None, {})
        self.assertIs(empty, no_update)
        self.assertIs(empty_btns, no_update)

    def test_stale_layout_version_returns_default(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        stale = {
            'version': 1,
            'pages': [{'id': 'old', 'blocks': [_blocks(_layout(), 0)[0]]}],
        }
        fresh = report_layout.normalize_layout(stale)
        self.assertEqual(fresh['version'], 5)
        types = [b.get('type') for b in fresh['pages'][0]['blocks']]
        self.assertIn('rotation', types)
        replaced = report_layout.normalize_layout({
            'version': 2,
            'pages': [{
                'id': 'custom',
                'blocks': [{
                    'id': 'n', 'type': 'text', 'x': 0, 'y': 0, 'w': 6, 'h': 2, 'content': 'keep me',
                }],
            }],
        })
        self.assertEqual(replaced['version'], 5)
        self.assertNotIn('keep me', str(replaced))
        page_two = [b.get('type') for b in replaced['pages'][1]['blocks']]
        self.assertIn('shot_chart', page_two)

    def test_v3_layout_swaps_only_a_home_block_still_above_its_away_block(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        stored = {
            'version': 3,
            'pages': [
                {
                    'id': 'page-3',
                    'blocks': [
                        {
                            'id': 'note', 'type': 'text', 'content': 'keep',
                            'x': 0, 'y': 0, 'w': 6, 'h': 2,
                        },
                        {
                            'id': 'img', 'type': 'image', 'src': 'data:image/png,x',
                            'x': 6, 'y': 0, 'w': 6, 'h': 2,
                        },
                        {
                            'id': 'home', 'type': 'builtin_table', 'table_key': 'p_df_home',
                            'x': 0, 'y': 2, 'w': 12, 'h': 8,
                        },
                        {
                            'id': 'away', 'type': 'builtin_table', 'table_key': 'p_df_away',
                            'x': 0, 'y': 10, 'w': 12, 'h': 6,
                        },
                    ],
                },
                {
                    'id': 'page-4',
                    'blocks': [
                        {
                            'id': 'near-home', 'type': 'builtin_table', 'table_key': 'lineup_home',
                            'x': 0, 'y': 0, 'w': 12, 'h': 9,
                        },
                        {
                            'id': 'far-home', 'type': 'builtin_table', 'table_key': 'lineup_home',
                            'x': 0, 'y': 12, 'w': 12, 'h': 4,
                        },
                        {
                            'id': 'near-away', 'type': 'builtin_table', 'table_key': 'lineup_away',
                            'x': 0, 'y': 5, 'w': 12, 'h': 7,
                        },
                        {
                            'id': 'far-away', 'type': 'builtin_table', 'table_key': 'lineup_away',
                            'x': 0, 'y': 20, 'w': 12, 'h': 3,
                        },
                    ],
                },
                {
                    'id': 'already',
                    'blocks': [
                        {
                            'id': 'a', 'type': 'builtin_table', 'table_key': 'p_df_away',
                            'x': 0, 'y': 0, 'w': 12, 'h': 8,
                        },
                        {
                            'id': 'h', 'type': 'builtin_table', 'table_key': 'p_df_home',
                            'x': 0, 'y': 8, 'w': 12, 'h': 8,
                        },
                    ],
                },
            ],
        }
        fresh = report_layout.normalize_layout(stored)
        self.assertEqual(fresh['version'], 5)
        page3 = {block['id']: block for block in fresh['pages'][0]['blocks']}
        self.assertEqual(page3['note']['content'], 'keep')
        self.assertEqual(page3['note']['y'], 0)
        self.assertEqual(page3['note']['h'], 4)
        self.assertEqual(page3['img']['y'], 0)
        self.assertEqual(page3['img']['h'], 4)
        self.assertEqual(page3['img']['src'], 'data:image/png,x')
        self.assertEqual(page3['away']['y'], 4)
        self.assertEqual(page3['away']['h'], 12)
        self.assertEqual(page3['home']['y'], 20)
        self.assertEqual(page3['home']['h'], 16)
        page4 = {block['id']: block for block in fresh['pages'][1]['blocks']}
        self.assertEqual(page4['near-away']['y'], 0)
        self.assertEqual(page4['near-away']['h'], 14)
        self.assertEqual(page4['near-home']['y'], 10)
        self.assertEqual(page4['near-home']['h'], 18)
        self.assertEqual(page4['far-away']['y'], 24)
        self.assertEqual(page4['far-away']['h'], 6)
        self.assertEqual(page4['far-home']['y'], 40)
        self.assertEqual(page4['far-home']['h'], 8)
        already = {block['id']: block for block in fresh['pages'][2]['blocks']}
        self.assertEqual(already['a']['y'], 0)
        self.assertEqual(already['a']['h'], 16)
        self.assertEqual(already['h']['y'], 16)
        self.assertEqual(already['h']['h'], 16)
        self.assertEqual(report_layout.normalize_layout(fresh), fresh)

    def test_v4_layout_doubles_y_and_h_without_swapping(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        stored = {
            'version': 4,
            'pages': [{
                'id': 'page-4',
                'blocks': [
                    {
                        'id': 'away', 'type': 'builtin_table', 'table_key': 'lineup_away',
                        'x': 0, 'y': 0, 'w': 12, 'h': 8,
                    },
                    {
                        'id': 'home', 'type': 'builtin_table', 'table_key': 'lineup_home',
                        'x': 0, 'y': 8, 'w': 12, 'h': 8,
                    },
                    {
                        'id': 'note', 'type': 'text', 'content': 'keep',
                        'x': 0, 'y': 16, 'w': 6, 'h': 2,
                    },
                ],
            }],
        }
        fresh = report_layout.normalize_layout(stored)
        self.assertEqual(fresh['version'], 5)
        blocks = {block['id']: block for block in fresh['pages'][0]['blocks']}
        self.assertEqual(blocks['away']['y'], 0)
        self.assertEqual(blocks['away']['h'], 16)
        self.assertEqual(blocks['home']['y'], 16)
        self.assertEqual(blocks['home']['h'], 16)
        self.assertEqual(blocks['note']['y'], 32)
        self.assertEqual(blocks['note']['h'], 4)
        self.assertEqual(blocks['note']['content'], 'keep')
        self.assertEqual(report_layout.normalize_layout(fresh), fresh)

    def test_empty_page_has_no_blocks(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        page = report_layout.empty_page('page-x')
        self.assertEqual(page['blocks'], [])

    def test_paper_has_no_page_number(self):
        from synergy_reporter.report_components import render_paper
        paper = render_paper(
            {'id': 'page-1', 'blocks': []},
            0, {}, {}, {}, 4,
        )
        markup = str(paper)
        self.assertNotIn('report-page-number', markup)

    def test_report_modal_stays_mounted(self):
        from synergy_reporter.report_components import render_dialog
        dialog = render_dialog()
        self.assertTrue(getattr(dialog, 'keepMounted', False))

    def test_report_workspace_mounted_helper(self):
        from dash import html
        from synergy_reporter.report_components import report_workspace_mounted
        self.assertFalse(report_workspace_mounted(None))
        self.assertFalse(report_workspace_mounted([]))
        self.assertFalse(report_workspace_mounted([html.Div(id='other')]))
        self.assertTrue(report_workspace_mounted([html.Span(), html.Div(id='report-workspace')]))
        self.assertTrue(report_workspace_mounted([{'props': {'id': 'report-workspace'}}]))
        self.assertTrue(report_workspace_mounted({
            'props': {'children': [{'props': {'id': 'report-workspace'}}]},
        }))

    def test_paper_has_corner_delete(self):
        from synergy_reporter.report_components import render_paper
        paper = render_paper(
            {'id': 'page-1', 'blocks': []},
            0, {}, {}, {}, 4,
        )
        markup = str(paper)
        self.assertIn('report-page-delete', markup)
        self.assertIn('data-delete-page', markup)
        self.assertIn('tabler:x', markup)

    def test_table_handle_is_in_title_row(self):
        from synergy_reporter.report_components import render_grid_item
        item = render_grid_item(
            {'id': 't1', 'type': 'builtin_table', 'table_key': 'k_df', 'x': 0, 'y': 0, 'w': 12, 'h': 3},
            {}, {}, {},
        )
        card = item.children
        row = next(
            child for child in card.children
            if getattr(child, 'className', '') == 'report-block-title-row'
        )
        self.assertEqual(row.children[0].className, 'grid-stack-item-handle no-print')
        self.assertEqual(row.children[1].className, 'report-block-title')

    def test_note_block_uses_execcommand_with_placeholder(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        chrome = report_layout.chrome_spec()
        self.assertEqual(chrome['notes_editor'], 'execCommand')
        self.assertEqual(chrome['notes_placeholder'], 'Notes')


class TableEngineAndChromeContractTests(unittest.TestCase):
    def test_report_uses_js_html_table_pbp_keeps_ag_grid(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        engine = report_layout.report_table_engine()
        self.assertEqual(engine['report'], 'html_table_js')
        self.assertEqual(engine['play_by_play'], 'ag_grid')
        self.assertEqual(engine['box_score_summary'], 'dmc.Table')
        self.assertEqual(engine['player_stats'], 'ag_grid')
        self.assertEqual(engine['lineup'], 'ag_grid')
        self.assertEqual(engine['home'], 'ag_grid')

    def test_block_overflow_is_hidden(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        self.assertEqual(report_layout.block_overflow_spec(), 'hidden')
        self.assertNotEqual(report_layout.block_overflow_spec(), 'auto')
        self.assertNotEqual(report_layout.block_overflow_spec(), 'scroll')

    def test_toolbar_has_no_title_and_dash_iconify_icons(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        chrome = report_layout.chrome_spec()
        self.assertIsNone(chrome['toolbar_title'])
        self.assertEqual(chrome['icon_set'], 'dash-iconify')
        self.assertEqual(chrome['icon_scope'], 'app')
        self.assertEqual(chrome['add_note_icon'], 'tabler:notebook')
        self.assertEqual(chrome['add_image_icon'], 'tabler:photo')
        self.assertEqual(chrome['add_table_icon'], 'tabler:table')
        self.assertEqual(chrome['add_rotation_icon'], 'tabler:chart-bar')
        self.assertEqual(chrome['add_note_label'], 'Add note')
        self.assertEqual(chrome['add_image_label'], 'Add image')
        self.assertEqual(chrome['add_table_label'], 'Add table')
        self.assertEqual(chrome['add_rotation_label'], 'Add rotation')
        self.assertFalse(chrome['rotation_resize'])
        self.assertIsNone(chrome['rotation_title'])
        self.assertEqual(chrome['rotation_scale'], 0.75)
        self.assertEqual(chrome['rotation_drag_handle'], 'overlay')
        self.assertEqual(chrome['rotation_camera'], 'all_no_dnp_no_playhead')
        self.assertEqual(chrome['rotation_place'], 'native_or_new_page')
        self.assertEqual(chrome['rotation_empty'], 'No rotation chart for this game.')
        self.assertEqual(chrome['rotation_error'], 'Could not load rotation.')
        self.assertEqual(chrome['add_shot_chart_icon'], 'tabler:ball-basketball')
        self.assertEqual(chrome['add_shot_chart_label'], 'Add shot chart')
        self.assertFalse(chrome['shot_chart_resize'])
        self.assertIsNone(chrome['shot_chart_title'])
        self.assertEqual(chrome['shot_chart_drag_handle'], 'overlay')
        self.assertEqual(chrome['shot_chart_place'], 'native_or_new_page')
        self.assertEqual(chrome['shot_chart_filter'], 'full_game_teams_all')
        self.assertEqual(chrome['shot_chart_scale'], 0.75)
        self.assertEqual(chrome['shot_chart_name_px'], 12)
        self.assertEqual(chrome['shot_chart_name_weight'], 700)
        self.assertEqual(chrome['shot_chart_align'], 'half_centered')
        self.assertEqual(chrome['shot_chart_empty'], 'No shot chart for this game.')
        self.assertEqual(chrome['shot_chart_error'], 'Could not load shot chart.')
        self.assertEqual(chrome['add_table_control'], 'icon_menu')
        self.assertEqual(chrome['reset_icon'], 'tabler:restore')
        self.assertEqual(chrome['reset_label'], 'Reset layout')
        self.assertEqual(
            chrome['reset_confirm'],
            'Reset to the default layout? This cannot be undone.',
        )
        self.assertEqual(chrome['delete_confirm'], 'Delete this page?')
        self.assertEqual(chrome['dialog_cancel'], 'Cancel')
        self.assertEqual(chrome['dialog_reset'], 'Reset')
        self.assertEqual(chrome['dialog_delete'], 'Delete')
        self.assertEqual(chrome['page_delete'], 'paper_corner')
        self.assertEqual(chrome['page_delete_icon'], 'tabler:x')
        self.assertFalse(chrome['page_list_has_delete'])
        self.assertEqual(chrome['page_list_reorder'], 'drag')
        self.assertEqual(chrome['min_pages'], 1)
        self.assertEqual(chrome['default_pages'], 4)
        self.assertEqual(chrome['toolbar_align'], 'paper')
        self.assertEqual(chrome['drag_handle'], 'overlay')
        self.assertEqual(chrome['note_drag_handle'], 'overlay')
        self.assertEqual(chrome['handle_visibility'], 'hover')
        self.assertFalse(chrome['page_number'])
        self.assertEqual(chrome['notes_default_w'], 6)
        self.assertEqual(chrome['notes_default_h'], 4)
        self.assertEqual(chrome['notes_min_h'], 2)
        self.assertEqual(chrome['notes_base_h'], 'preserve_initial_or_manual')
        self.assertEqual(chrome['page_list_align'], 'paper_top')
        self.assertEqual(chrome['page_list_sticky'], 'toolbar_plus_gap')
        self.assertEqual(chrome['overflow_chrome'], 'paper_ring')
        self.assertEqual(chrome['overflow_color'], '#e63946')
        self.assertEqual(chrome['overflow_ring_px'], 2)
        self.assertEqual(chrome['overflow_detect'], 'table_bottom_else_item_box')
        self.assertEqual(chrome['pdf_overflow'], 'confirm_modal')
        self.assertEqual(
            chrome['pdf_overflow_confirm'],
            'This export will crop content that sits outside A4.',
        )
        self.assertEqual(chrome['pdf_overflow_ok'], 'Export')
        self.assertEqual(chrome['resize_handles'], 'se')
        self.assertEqual(chrome['image_place'], 'natural_or_max_remaining')
        self.assertEqual(chrome['image_aspect'], 'lock')
        self.assertEqual(chrome['table_min_size'], 'min_w_1_h_hug')
        self.assertFalse(chrome['table_resize'])
        self.assertEqual(chrome['table_menu_width'], 'hug_label')
        self.assertEqual(chrome['block_place'], 'clamp_to_paper')
        self.assertEqual(chrome['oversized_drag'], 'x_only_y0')
        self.assertEqual(chrome['notes_enter_overflow'], 'reject')
        self.assertEqual(chrome['notes_edit_overflow'], 'reject')
        self.assertEqual(chrome['pdf_text_test'], 'marker_pdf_text')
        self.assertEqual(chrome['resize_max'], 'remaining_paper')
        self.assertEqual(chrome['notes_resize'], 'content')
        self.assertTrue(chrome['notes_preserve_w'])
        self.assertEqual(chrome['notes_editor'], 'execCommand')
        self.assertEqual(chrome['notes_placeholder'], 'Notes')
        self.assertEqual(chrome['notes_content_format'], 'html')
        self.assertEqual(chrome['notes_toolbar_location'], 'report_toolbar')
        self.assertEqual(chrome['notes_toolbar_visibility'], 'on_focus')
        self.assertIn('Bold', chrome['notes_toolbar_controls'])
        self.assertIn('Italic', chrome['notes_toolbar_controls'])
        self.assertIn('Underline', chrome['notes_toolbar_controls'])
        self.assertIn('Strikethrough', chrome['notes_toolbar_controls'])
        self.assertIn('BulletList', chrome['notes_toolbar_controls'])
        self.assertIn('OrderedList', chrome['notes_toolbar_controls'])
        self.assertIn('ColorPicker', chrome['notes_toolbar_controls'])
        self.assertIn('Highlight', chrome['notes_toolbar_controls'])
        self.assertEqual(len(chrome['notes_toolbar_controls']), 8)
        self.assertEqual(
            chrome['notes_color_palette'],
            (
                '#e74c3c', '#e67e22', '#f1c40f', '#2ecc71',
                '#3498db', '#9b59b6', '#ffffff', '#000000',
            )
        )
        self.assertEqual(len(chrome['notes_color_palette']), 8)
        self.assertEqual(chrome['notes_palette_rows'], 1)
        self.assertTrue(chrome['notes_custom_color_picker'])
        self.assertTrue(chrome['notes_nested_lists'])
        self.assertEqual(chrome['notes_old_plain_text'], 'forward_compatible')
        self.assertEqual(chrome['notes_dynamic_mount'], 'execCommand')
        self.assertNotIn('mantine_provider_scope', chrome)
        self.assertEqual(chrome['header_size'], 'compact')
        self.assertEqual(chrome['header_line_gap'], 'loose')
        self.assertEqual(chrome['header_credit'], 'Designed by Wei-Hao Lin')
        self.assertEqual(chrome['paper_padding_top'], '4mm')
        self.assertEqual(chrome['paper_padding_x'], '6mm')
        self.assertEqual(chrome['paper_padding_bottom'], 'calc(6mm - 2px)')
        self.assertEqual(chrome['paper_rows_oneline_header'], 58)
        self.assertEqual(chrome['header_padding_bottom'], '2mm')
        self.assertEqual(chrome['header_credit_size'], '9px')
        self.assertEqual(chrome['header_credit_align'], 'table_content_right')
        self.assertEqual(chrome['table_menu_order'], ALLOWED_TABLE_KEYS)
        self.assertEqual(
            chrome['csv_import_labels'],
            ('Import from Play-type CSV File', 'Import from CSV File'),
        )
        self.assertEqual(chrome['csv_block_type'], 'csv_table')
        self.assertEqual(chrome['csv_max_bytes'], 65536)
        self.assertEqual(chrome['csv_max_columns'], 24)
        self.assertEqual(chrome['csv_max_rows'], 40)
        self.assertEqual(chrome['csv_title_fallback'], 'Imported table')
        self.assertEqual(chrome['csv_offense_title'], 'Offense | Play-type Stats')
        self.assertEqual(chrome['csv_defense_title'], 'Defense | Play-type Stats')
        self.assertEqual(chrome['csv_ppp_header'], 'PPP')
        self.assertEqual(chrome['csv_ppp_blue'], '#0077b6')
        self.assertEqual(chrome['csv_ppp_red'], '#e63946')
        self.assertEqual(chrome['csv_ppp_blue_min'], 1)
        self.assertEqual(chrome['csv_ppp_red_below'], 0.8)
        self.assertEqual(chrome['csv_plain_w'], 12)
        self.assertEqual(chrome['csv_play_type_w'], 6)
        self.assertEqual(
            chrome['csv_label_headers'],
            ('Play Type', 'Play-type', 'Play type'),
        )
        self.assertEqual(chrome['csv_title_edit'], 'single_line')
        self.assertEqual(len(chrome['csv_errors']), 7)
        self.assertIn('report-toolbar', chrome['sticky_selectors'])
        self.assertIn('report-page-list', chrome['sticky_selectors'])
        self.assertEqual(chrome['rail_bg'], '#f1f5f9')
        self.assertEqual(chrome['rail_button_bg'], '#ffffff')
        self.assertFalse(chrome['rail_blur'])
        self.assertEqual(chrome['rail_accent'], '#00b4d8')
        self.assertEqual(chrome['rail_shadow'], '0 8px 24px rgba(15, 23, 42, 0.12)')
        self.assertEqual(chrome['editor_chrome'], 'dmc')
        self.assertEqual(chrome['dialog'], 'dmc.Modal')
        self.assertEqual(chrome['sticky_top_px'], 8)
        titles = list(report_layout.TABLE_TITLES.values())
        self.assertEqual(report_layout.TABLE_TITLES['p_df_home'], 'Home Player Stats')
        self.assertEqual(report_layout.TABLE_TITLES['p_df_away'], 'Away Player Stats')
        self.assertLess(titles.index('Home Player Stats'), titles.index('Home Lineup Stats'))
        self.assertLess(titles.index('Away Player Stats'), titles.index('Home Player Stats'))
        self.assertLess(titles.index('Away Lineup Stats'), titles.index('Home Lineup Stats'))
        self.assertLess(titles.index('Pace & Four Factors'), titles.index('Advanced Stats'))
        self.assertLess(titles.index('Advanced Stats'), titles.index('Team Stats'))
        self.assertLess(titles.index('Team Stats'), titles.index('Key Stats'))
        self.assertLess(titles.index('Key Stats'), titles.index('Away Player Stats'))

    def test_python_does_not_rebuild_on_layout_store(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        paint = report_layout.paint_spec()
        self.assertEqual(paint['python_inputs'], ('tabs', 'report-pane-ready'))
        self.assertEqual(
            paint['python_states'],
            ('bs_store', 'lineup_store', 'match_info_store', 'game_id'),
        )
        self.assertEqual(paint['pane_rebuild'], 'first_open_or_empty')
        self.assertEqual(paint['lineup_precompute'], 'game_id_trigger_size5')
        self.assertFalse(paint['layout_store_rebuilds_pane'])
        self.assertEqual(paint['layout_mutations'], 'split')
        self.assertEqual(paint['page_shells'], 'python_cmd_patch')
        self.assertEqual(paint['page_list_output'], 'buttons_only')
        self.assertEqual(paint['add_table'], 'js_from_store')
        self.assertEqual(paint['add_target'], 'current_page')
        self.assertEqual(paint['current_page'], 'scroll_spy')
        self.assertEqual(paint['place'], 'auto')
        self.assertEqual(paint['page_full'], 'no_fit')
        self.assertEqual(paint['overflow_page'], 'add_page')
        self.assertTrue(paint['grid_fills_paper'])
        self.assertEqual(paint['new_page_blocks'], ())
        self.assertEqual(paint['table_block_height'], 'fit_content_with_handle')
        self.assertEqual(paint['fit_batch'], 'read_then_write')
        self.assertEqual(paint['compact'], 'first_paint_and_reset')
        self.assertEqual(paint['hydrate'], 'active_page')
        self.assertEqual(paint['python_paint'], 'shell')
        self.assertFalse(paint['hidden_table_templates'])
        self.assertEqual(paint['lineup_rows'], 'paint_all')
        self.assertEqual(paint['report_tab'], 'finished_and_desktop')
        self.assertEqual(paint['report_tab_roles'], ('admin',))
        self.assertEqual(paint['desktop_min_px'], 1280)
        self.assertEqual(paint['player_stats_sort'], '+/-_desc')
        self.assertEqual(paint['image_validate'], 'clientside')
        self.assertEqual(paint['rotation_figure'], 'workspace_json')
        self.assertTrue(paint['rotation_store_on_load'])
        self.assertNotIn('rotation_store', paint['python_inputs'])
        self.assertNotIn('report_layout_store', paint['python_inputs'])
        self.assertNotIn('lineup_store', paint['python_inputs'])

    def test_header_is_two_lines_with_venue_after_time(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        header = report_layout.header_spec()
        self.assertEqual(header['lines'], 2)
        self.assertEqual(
            header['line_1_fields'],
            ('away', 'away_score', '@', 'home_score', 'home'),
        )
        self.assertEqual(header['score_separator'], '@')
        self.assertEqual(header['line_2_fields'], ('date', 'time', 'venue'))
        self.assertEqual(header['venue_placement'], 'after_time')
        self.assertEqual(header['height'], 'taller')
        self.assertEqual(header['type_size'], 'smaller')
        self.assertFalse(header['draggable'])


def _ttf_tables(data):
    import struct
    count = struct.unpack_from('>H', data, 4)[0]
    tables = {}
    cursor = 12
    for _ in range(count):
        tag, _checksum, offset, length = struct.unpack_from('>4sIII', data, cursor)
        tables[tag] = (offset, length)
        cursor += 16
    return tables


def _ttf_name(data, name_id):
    import struct
    offset, length = _ttf_tables(data)[b'name']
    table = data[offset:offset + length]
    _fmt, count, string_offset = struct.unpack_from('>HHH', table, 0)
    fallback = None
    for index in range(count):
        platform, encoding, _lang, nid, size, name_offset = struct.unpack_from(
            '>HHHHHH', table, 6 + index * 12,
        )
        if nid != name_id:
            continue
        raw = table[string_offset + name_offset:string_offset + name_offset + size]
        if platform == 3 and encoding == 1:
            return raw.decode('utf-16-be')
        if platform == 1 and encoding == 0 and fallback is None:
            fallback = raw.decode('latin-1')
    return fallback


def _ttf_os2_weight(data):
    import struct
    offset, _length = _ttf_tables(data)[b'OS/2']
    return struct.unpack_from('>H', data, offset + 4)[0]


def _ttf_format4_glyphs(data, codepoints):
    import struct
    tables = _ttf_tables(data)
    cmap_offset = tables[b'cmap'][0]
    _version, subtables = struct.unpack_from('>HH', data, cmap_offset)
    format4 = None
    for index in range(subtables):
        platform, encoding, sub_offset = struct.unpack_from('>HHI', data, cmap_offset + 4 + index * 8)
        fmt = struct.unpack_from('>H', data, cmap_offset + sub_offset)[0]
        if fmt == 4 and platform == 3 and encoding == 1:
            format4 = cmap_offset + sub_offset
            break
    if format4 is None:
        raise AssertionError('cmap format 4 platform 3 encoding 1 missing')
    seg_count = struct.unpack_from('>H', data, format4 + 6)[0] // 2
    end_offset = format4 + 14
    ends = struct.unpack_from('>' + 'H' * seg_count, data, end_offset)
    start_offset = end_offset + seg_count * 2 + 2
    starts = struct.unpack_from('>' + 'H' * seg_count, data, start_offset)
    delta_offset = start_offset + seg_count * 2
    deltas = struct.unpack_from('>' + 'h' * seg_count, data, delta_offset)
    range_offset = delta_offset + seg_count * 2
    range_offsets = struct.unpack_from('>' + 'H' * seg_count, data, range_offset)

    def glyph_id(codepoint):
        for index in range(seg_count):
            if starts[index] <= codepoint <= ends[index]:
                if range_offsets[index] == 0:
                    return (codepoint + deltas[index]) & 0xFFFF
                position = (
                    range_offset + index * 2 + range_offsets[index]
                    + (codepoint - starts[index]) * 2
                )
                glyph = struct.unpack_from('>H', data, position)[0]
                if glyph == 0:
                    return 0
                return (glyph + deltas[index]) & 0xFFFF
        return 0

    return {codepoint: glyph_id(codepoint) for codepoint in codepoints}


class ReportTabAndPlayerSortTests(unittest.TestCase):
    def test_report_tab_only_for_finished_games(self):
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        self.assertTrue(report_layout.report_tab_is_visible('FINISHED'))
        self.assertTrue(report_layout.report_tab_is_visible('FINISHED', 'admin'))
        self.assertTrue(report_layout.report_tab_is_visible(' CONFIRMED '))
        self.assertFalse(report_layout.report_tab_is_visible('FINISHED', 'member'))
        self.assertFalse(report_layout.report_tab_is_visible('FINISHED', None))
        self.assertFalse(report_layout.report_tab_is_visible('IN_PROGRESS'))
        self.assertFalse(report_layout.report_tab_is_visible('PENDING'))
        self.assertFalse(report_layout.report_tab_is_visible(''))
        self.assertFalse(report_layout.report_tab_is_visible(None))
        self.assertEqual(report_layout.REPORT_DESKTOP_MIN_PX, 1280)

    def test_report_player_stats_sort_by_plus_minus_desc(self):
        import pandas as pd
        from synergy_reporter.report_components import sort_player_stats_for_report
        df = pd.DataFrame({
            'Player': ['A', 'B', 'C', 'D', 'E'],
            '#': ['12', '5', '7', '3', '1'],
            'S': ['○', '', '○', '', ''],
            'Min': ['20:00', '18:00', 'DNP', '12:00', '8:00'],
            'PTS': [20, 8, 0, 8, 8],
            '+/-': [1, 9, 4, 9, 9],
        })
        sorted_df = sort_player_stats_for_report(df)
        self.assertEqual(list(sorted_df['Player']), ['E', 'D', 'B', 'A', 'C'])
        self.assertEqual(list(sorted_df['+/-']), [9, 9, 9, 1, 4])

    def test_bundled_pdf_font_exists(self):
        import os
        if report_layout is None:
            raise unittest.SkipTest('synergy_reporter.report_layout is not implemented')
        root = os.path.dirname(os.path.dirname(__file__))
        font_path = os.path.join(root, 'assets', 'NotoSansTC-Regular.ttf')
        license_path = os.path.join(root, 'assets', 'NotoSansTC-OFL.txt')
        self.assertTrue(os.path.isfile(font_path))
        self.assertGreater(os.path.getsize(font_path), 6000000)
        with open(license_path, 'r', encoding='utf-8') as handle:
            license_text = handle.read()
        self.assertIn('SIL Open Font License, Version 1.1', license_text)
        self.assertIn("Reserved Font Name 'Source'", license_text)
        with open(font_path, 'rb') as handle:
            data = handle.read()
        self.assertEqual(_ttf_name(data, 1), 'Noto Sans TC')
        self.assertEqual(_ttf_name(data, 2), 'Regular')
        self.assertEqual(_ttf_os2_weight(data), 400)
        glyphs = _ttf_format4_glyphs(data, (
            0xFF01, 0xFF08, 0xFF09, 0xFF0C, 0xFF1A, 0xFF1B, 0xFF1F,
            0x3001, 0x3002, 0x200B, 0xFEFF,
        ))
        for codepoint in (0xFF01, 0xFF08, 0xFF09, 0xFF0C, 0xFF1A, 0xFF1B, 0xFF1F, 0x3001, 0x3002):
            self.assertGreater(glyphs[codepoint], 0, hex(codepoint))
        self.assertEqual(glyphs[0x200B], 0)
        self.assertEqual(glyphs[0xFEFF], 0)


class DmcInfrastructureContractTests(unittest.TestCase):
    def test_requirements_declares_dmc(self):
        import os
        req_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'requirements.txt')
        with open(req_path, 'r') as f:
            content = f.read()
        self.assertIn('dash-mantine-components==2.8.0', content)
        self.assertIn('dash-iconify', content)

    def test_app_uses_react_18_and_mantine_provider_without_dbc_theme(self):
        import os
        app_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app.py')
        with open(app_path, 'r') as f:
            code = f.read()
        self.assertIn("_set_react_version('18.2.0')", code)
        self.assertIn('MantineProvider', code)
        self.assertIn('forceColorScheme="light"', code)
        self.assertNotIn('dbc.themes.LITERA', code)
        self.assertNotIn('dbc.themes.FLATLY', code)
        self.assertNotIn('bootstrap-icons', code)
        self.assertIn('AppShell', code)
        self.assertIn('AppShellHeader', code)
        self.assertIn('AppShellMain', code)
        self.assertIn('"primaryColor": "bravesBlue"', code)
        self.assertNotIn('"cyan"', code)
        self.assertIn('header={"height": 60}', code)
        self.assertNotIn('header={"height": 72}', code)


class NavbarDmcContractTests(unittest.TestCase):
    def test_navbar_does_not_import_dbc(self):
        import os
        nav_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'navbar.py')
        with open(nav_path, 'r') as f:
            code = f.read()
        self.assertNotIn('import dash_bootstrap_components', code)
        self.assertNotIn('import dbc', code)
        self.assertNotIn('dbc.Navbar', code)

    def test_create_navbar_renders_dmc_with_brand_and_menu(self):
        from navbar import PAGE_LINKS, create_navbar
        nav = create_navbar()
        markup = str(nav)
        self.assertIn('Splashboard', markup)
        self.assertIn('TFB', markup)
        self.assertIn('Schedule', markup)
        self.assertIn('Team Stats', markup)
        self.assertNotIn('Home', markup)
        self.assertNotIn('tabler:home', markup)
        self.assertNotIn('tabler:chart-histogram', markup)
        self.assertNotIn('#f1f5f9', markup)
        self.assertIn('app-navbar-brand', markup)
        self.assertIn('app-page-nav', markup)
        self.assertIn('Pages', markup)
        self.assertIn('app-section-schedule', markup)
        self.assertIn('app-section-team-stats', markup)
        self.assertNotIn('app-navbar-menu-button', markup)
        self.assertNotIn('app-page-menu-item', markup)
        self.assertIn('Designed by Wei-Hao Lin', markup)
        self.assertIn('app-navbar-credit', markup)
        self.assertIn('Log in', markup)
        self.assertNotIn('tabler:user-circle', markup)
        self.assertFalse(_credit_is_inside_anchor(nav))
        self.assertEqual([page['label'] for page in PAGE_LINKS], ['Schedule', 'Team Stats', 'On/Off'])

    def test_signed_in_account_trigger_is_user_circle(self):
        from types import SimpleNamespace
        from navbar import create_navbar
        from ui.components import to_jsonable
        spec = to_jsonable(create_navbar(SimpleNamespace(email='member@example.com', role='member')))
        buttons = [node for node in _walk_layout(spec) if node.get('props', {}).get('className') == 'app-account-button']
        self.assertEqual(len(buttons), 1)
        props = buttons[0]['props']
        self.assertEqual(props.get('aria-label'), 'Account')
        self.assertNotIsInstance(props.get('children'), str)
        icons = [
            node for node in _walk_layout(buttons[0])
            if node.get('props', {}).get('icon') == 'tabler:user-circle'
        ]
        self.assertEqual(len(icons), 1)
        self.assertEqual(icons[0]['props'].get('width'), 20)
        self.assertEqual(icons[0]['props'].get('height'), 20)
        hidden = [
            node for node in _walk_layout(buttons[0])
            if node.get('props', {}).get('className') == 'app-account-icon'
        ]
        self.assertEqual(len(hidden), 1)
        self.assertEqual(hidden[0]['props'].get('aria-hidden'), 'true')
        dividers = [
            node for node in _walk_layout(spec)
            if node.get('props', {}).get('className') == 'app-account-divider'
        ]
        self.assertEqual(len(dividers), 1)
        logout_icons = [
            node for node in _walk_layout(spec)
            if node.get('props', {}).get('icon') == 'tabler:logout'
        ]
        self.assertEqual(len(logout_icons), 1)
        self.assertEqual(logout_icons[0]['props'].get('width'), 16)
        self.assertEqual(logout_icons[0]['props'].get('height'), 16)
        self.assertNotIn('Admin', str(spec))
        self.assertNotIn('On/Off', str(spec))
        self.assertNotIn('app-section-on-off', str(spec))

        admin_spec = to_jsonable(create_navbar(SimpleNamespace(email='admin@example.com', role='admin')))
        self.assertIn('On/Off', str(admin_spec))
        self.assertIn('app-section-on-off', str(admin_spec))
        admin_icons = [
            node for node in _walk_layout(admin_spec)
            if node.get('props', {}).get('icon') == 'tabler:settings'
        ]
        self.assertEqual(len(admin_icons), 1)
        self.assertEqual(admin_icons[0]['props'].get('width'), 16)
        self.assertEqual(admin_icons[0]['props'].get('height'), 16)


def _walk_layout(node):
    if isinstance(node, dict):
        yield node
        children = node.get('props', {}).get('children')
        if isinstance(children, dict):
            yield from _walk_layout(children)
        elif isinstance(children, list):
            for child in children:
                yield from _walk_layout(child)
    elif isinstance(node, list):
        for child in node:
            yield from _walk_layout(child)


def _credit_is_inside_anchor(node, inside_anchor=False):
    is_anchor = node.__class__.__name__ == 'Anchor'
    here = inside_anchor or is_anchor
    children = getattr(node, 'children', None)
    nodes = children if isinstance(children, (list, tuple)) else [children]
    for child in nodes:
        if child == 'Designed by Wei-Hao Lin' and here:
            return True
        if hasattr(child, 'children') and _credit_is_inside_anchor(child, here):
            return True
    return False


class TableDmcAndAgGridContractTests(unittest.TestCase):
    def test_no_dbc_table_across_pages_and_components(self):
        import os
        base_dir = os.path.dirname(os.path.dirname(__file__))
        targets = [
            os.path.join(base_dir, 'pages', 'home.py'),
            os.path.join(base_dir, 'pages', 'game.py'),
            os.path.join(base_dir, 'synergy_reporter', 'report_components.py'),
        ]
        for path in targets:
            with open(path, 'r') as f:
                code = f.read()
            self.assertNotIn('dbc.Table', code, f"{path} should not contain dbc.Table")

    def test_game_page_uses_ag_grid_for_player_and_lineup(self):
        import os
        root = os.path.dirname(os.path.dirname(__file__))
        code = '\n'.join(
            open(os.path.join(root, *parts), 'r').read()
            for parts in (('pages', 'game.py'), ('ui', 'game_tabs', 'box_score.py'))
        )
        self.assertIn('dag.AgGrid', code)
        self.assertIn('domLayout', code)

    def test_home_page_does_not_use_ag_grid(self):
        import os
        home_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'pages', 'home.py')
        with open(home_path, 'r') as f:
            code = f.read()
        self.assertNotIn('dag.AgGrid', code)
        self.assertNotIn('dash_ag_grid', code)


class DbcEliminationContractTests(unittest.TestCase):
    def test_requirements_does_not_declare_dbc(self):
        import os
        req_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'requirements.txt')
        with open(req_path, 'r') as f:
            content = f.read()
        self.assertNotIn('dash-bootstrap-components', content)

    def test_no_python_file_imports_dbc(self):
        import os
        base_dir = os.path.dirname(os.path.dirname(__file__))
        py_files = []
        for root, _, files in os.walk(base_dir):
            if any(part.startswith('.') or part in ('venv', '__pycache__', 'scratch') for part in root.split(os.sep)):
                continue
            for file in files:
                if file.endswith('.py') and not file.startswith('test_'):
                    py_files.append(os.path.join(root, file))
        for path in py_files:
            with open(path, 'r') as f:
                code = f.read()
            self.assertNotIn('import dash_bootstrap_components', code, f"{path} should not import dash_bootstrap_components")
            self.assertNotIn('import dbc', code, f"{path} should not import dbc")


class AlignmentAndRwdContractTests(unittest.TestCase):
    def test_css_defines_rwd_media_queries_and_alignment_rules(self):
        import os
        assets_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'assets')
        css = '\n'.join(
            open(os.path.join(assets_dir, name), encoding='utf-8').read()
            for name in ('app.css', 'tables.css', 'report.css')
        )
        self.assertIn('@media (max-width: 768px)', css)
        self.assertIn('@media (max-width: 1024px) and (min-width: 769px)', css)
        self.assertIn('overflow-x: auto', css)
        self.assertIn('scrollbar-width: none', css)
        self.assertIn('ag-header-align-center', css)
        self.assertIn('ag-cell-align-center', css)
        self.assertIn('justify-content: center', css)
        self.assertIn('.app-shell', css)
        self.assertIn('--app-shell-header-offset: 0px', css)
        self.assertIn('position: relative !important', css)
        self.assertIn('.braves-table-scroll', css)
        self.assertIn('position: sticky', css)
        self.assertIn('top: 8px', css)
        self.assertIn('.report-paper.is-overflowing', css)
        self.assertIn('.report-page-btn.is-overflowing', css)
        self.assertIn('#e63946', css)
        self.assertNotIn('top: 118px', css)
        self.assertIn('.report-js-table thead th', css)
        thead_block = css.split('.report-js-table thead th')[1].split('}')[0]
        self.assertIn('1px solid', thead_block)
        self.assertNotIn('2px solid var(--navbar-border)', thead_block)
        self.assertIn('.braves-clean-table td.braves-group-end', css)
        self.assertIn('.report-js-table td.braves-group-end', css)
        self.assertIn('.ag-cell.braves-group-end', css)
        self.assertNotIn('.ag-header-cell.braves-group-end', css)
        self.assertIn('.is-header-stuck', css)
        self.assertNotIn('.report-js-table thead th.is-header-stuck', css)
        self.assertIn('border-right: 1px solid #cbd5e1', css)
        self.assertIn('#ts-body:not(.ts-show-opp) tr.braves-opp-row', css)
        self.assertIn('tr.braves-opp-row td', css)
        self.assertIn('.braves-opp-label', css)
        workspace = css.split('.report-workspace {')[1].split('}', 1)[0]
        self.assertNotIn('overflow-x: auto', workspace)
        self.assertIn('cursor: grab', css)
        self.assertIn('cursor: grabbing', css)
        self.assertIn('.is-scrollable', css)
        self.assertIn('.braves-lineup-grid', css)
        self.assertIn('160px', css)
        pin_at = css.find('.braves-lineup-grid .ag-pinned-left-header')
        pin_media = css.rfind('@media', 0, pin_at)
        self.assertIn('max-width: 1024px', css[pin_media:pin_at])
        self.assertNotIn('768px', css[pin_media:pin_at])
        bleed_at = css.find('#wrap-lineup')
        bleed_media = css.rfind('@media', 0, bleed_at)
        self.assertIn('max-width: 1280px', css[bleed_media:bleed_at])
        self.assertIn('min-width: 1025px', css[bleed_media:bleed_at])
        bleed_block = css[bleed_at:css.find('}', bleed_at)]
        self.assertIn('margin-left: -18px', bleed_block)
        self.assertIn('margin-right: -18px', bleed_block)
        stick_path = os.path.join(assets_dir, 'table_header_stick.js')
        with open(stick_path, 'r') as handle:
            stick = handle.read()
        refresh = stick.split('function refreshStickyHeaders()', 1)[1].split('function scheduleStickyHeaderRefresh()', 1)[0]
        self.assertIn("querySelectorAll('.braves-clean-table')", refresh)
        self.assertNotIn('report-js-table', refresh)
        self.assertIn("querySelectorAll('.braves-clean-ag-grid')", refresh)

    def test_home_page_column_alignments(self):
        import os
        home_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'pages', 'home.py')
        with open(home_path, 'r') as f:
            code = f.read()
        self.assertNotIn('rightAligned', code)
        self.assertNotIn('dag.AgGrid', code)


class StatsMultiLevelHeaderAndTeamSummaryContractTests(unittest.TestCase):
    def test_box_score_column_defs_structure_and_order(self):
        from pages.game import _build_stats_column_defs
        cols = [
            '#', 'Player', 'S', 'Min', '+/-', '2M', '2A', '2FG%', '3M', '3A', '3FG%',
            'FTM', 'FTA', 'FT%', 'OR', 'DR', 'REB', 'AST', 'TO', 'ST', 'BS',
            'PF', 'FD', 'PTS', 'eFG%', 'USG%', 'PM'
        ]
        cdefs = _build_stats_column_defs(cols)
        
        # Pinned left: # and Player. S scrolls with the stats.
        self.assertEqual(cdefs[0]['field'], '#')
        self.assertEqual(cdefs[0]['pinned'], 'left')
        self.assertIn('? 2 : 1', cdefs[0]['colSpan']['function'])
        self.assertTrue(cdefs[0]['suppressMovable'])
        self.assertEqual(cdefs[0]['headerClass'], 'ag-header-align-center')
        self.assertEqual(cdefs[0]['cellClass'], 'ag-cell-align-center')

        self.assertEqual(cdefs[1]['field'], 'Player')
        self.assertEqual(cdefs[1]['pinned'], 'left')
        self.assertEqual(cdefs[1]['headerClass'], 'ag-header-align-center')
        self.assertEqual(cdefs[1]['cellClass'], 'ag-cell-align-center')
        self.assertEqual(cdefs[1]['width'], 95)
        self.assertEqual(cdefs[1]['tooltipField'], '_playerFull')
        self.assertNotIn('tooltipValueGetter', cdefs[1])
        self.assertIn('match[2].toLowerCase()', cdefs[1]['comparator']['function'])
        self.assertIn('!ka || !kb', cdefs[1]['comparator']['function'])

        self.assertEqual(cdefs[2]['field'], 'S')
        self.assertNotIn('pinned', cdefs[2])
        self.assertEqual(cdefs[2]['headerClass'], 'ag-header-align-center')
        self.assertEqual(cdefs[2]['cellClass'], 'ag-cell-align-center')
        self.assertTrue(cdefs[2]['suppressMovable'])
        
        # Check Min & +/- are center-aligned
        self.assertEqual(cdefs[3]['field'], 'Min')
        self.assertEqual(cdefs[3]['headerClass'], 'ag-header-align-center')
        self.assertEqual(cdefs[3]['cellClass'], 'ag-cell-align-center')
        self.assertEqual(cdefs[4]['field'], '+/-')
        self.assertEqual(cdefs[4]['headerClass'], 'ag-header-align-center')
        self.assertEqual(cdefs[4]['cellClass'], 'ag-cell-align-center braves-group-end')

        # Check groups: 2PT, 3PT, FT, REB
        group_headers = [c.get('headerName') for c in cdefs if 'children' in c]
        self.assertEqual(group_headers, ['2PT', '3PT', 'FT', 'REB'])

        # Check 2PT children: M, A, %, all center-aligned
        group_2pt = next(c for c in cdefs if c.get('headerName') == '2PT')
        child_fields_2pt = [ch['field'] for ch in group_2pt['children']]
        self.assertEqual(child_fields_2pt, ['2M', '2A', '2FG%'])
        for group_name in ('2PT', '3PT', 'FT', 'REB'):
            group = next(c for c in cdefs if c.get('headerName') == group_name)
            self.assertEqual(group['headerClass'], 'ag-header-group-center')
            self.assertTrue(group['suppressMovable'])
            for index, ch in enumerate(group['children']):
                self.assertTrue(ch['sortable'])
                self.assertTrue(ch['suppressMovable'])
                edge = ' braves-group-end' if index == len(group['children']) - 1 else ''
                self.assertEqual(ch['headerClass'], 'ag-header-align-center')
                self.assertEqual(ch['cellClass'], 'ag-cell-align-center' + edge)

        # Check REB children: O, D, T
        group_reb = next(c for c in cdefs if c.get('headerName') == 'REB')
        child_fields_reb = [ch['field'] for ch in group_reb['children']]
        self.assertEqual(child_fields_reb, ['OR', 'DR', 'REB'])
        child_headers_reb = [ch['headerName'] for ch in group_reb['children']]
        self.assertEqual(child_headers_reb, ['O', 'D', 'T'])

        # Check tail standalone columns order: AST, TO, ST, BS, PF, FD, PTS, eFG%, USG%, PM
        tail_cols = [c['field'] for c in cdefs if 'field' in c and c['field'] not in ('#', 'Player', 'S', 'Min', '+/-')]
        self.assertEqual(tail_cols, ['AST', 'TO', 'ST', 'BS', 'PF', 'FD', 'PTS', 'eFG%', 'USG%', 'PM'])
        headers = {c['field']: c['headerName'] for c in cdefs if 'field' in c}
        self.assertEqual(headers['AST'], 'AS')
        self.assertEqual(headers['PTS'], 'PT')
        self.assertEqual(headers['BS'], 'BS')
        for c in cdefs:
            if 'field' in c and c['field'] in tail_cols:
                self.assertEqual(c['headerClass'], 'ag-header-align-center')
                self.assertEqual(c['cellClass'], 'ag-cell-align-center')
        widths = _leaf_widths(cdefs)
        self.assertEqual(widths['Min'], (50, 56))
        self.assertEqual(widths['+/-'], (46, 48))
        self.assertEqual(widths['2M'], (36, 38))
        self.assertEqual(widths['2FG%'], (52, 56))
        self.assertEqual(widths['REB'], (36, 38))
        self.assertEqual(widths['AST'], (42, 44))
        self.assertEqual(widths['PTS'], (44, 46))
        self.assertEqual(widths['eFG%'], (54, 58))

    def test_lineup_column_defs_structure_and_order(self):
        from pages.game import _build_stats_column_defs
        cols = [
            'Lineup', 'Min', '+/-', '2M', '2A', '2FG%', '3M', '3A', '3FG%',
            'FTM', 'FTA', 'FT%', 'OR', 'DR', 'REB', 'AST', 'TO', 'ST', 'BS',
            'PF', 'FD', 'PTS', 'PIP', 'SCP', 'FBP', 'POT', 'PPP'
        ]
        cdefs = _build_stats_column_defs(cols, lineup_size=5)
        self.assertEqual(cdefs[0]['field'], 'Lineup')
        self.assertEqual(cdefs[0]['pinned'], 'left')
        self.assertEqual(cdefs[0]['headerClass'], 'ag-header-align-center')
        self.assertEqual(cdefs[0]['cellClass'], 'ag-cell-align-center')
        self.assertEqual(cdefs[0]['minWidth'], 240)
        self.assertEqual(cdefs[0]['width'], 250)
        self.assertEqual(cdefs[0]['designedWidth'], 250)
        self.assertNotIn('flex', cdefs[0])
        self.assertTrue(cdefs[0].get('wrapText'))
        self.assertTrue(cdefs[0].get('autoHeight'))
        two = _build_stats_column_defs(cols, lineup_size=2)
        self.assertEqual(two[0]['minWidth'], 140)
        self.assertEqual(two[0]['width'], 150)
        edged_fields = {'+/-', 'PTS'}
        for cdef in cdefs:
            if 'field' in cdef:
                edge = ' braves-group-end' if cdef['field'] in edged_fields else ''
                self.assertEqual(cdef['headerClass'], 'ag-header-align-center')
                self.assertEqual(cdef['cellClass'], 'ag-cell-align-center' + edge)
                self.assertTrue(cdef['suppressMovable'])
            children = cdef.get('children') or []
            if children:
                self.assertEqual(cdef['headerClass'], 'ag-header-group-center')
                self.assertTrue(cdef['suppressMovable'])
            for index, ch in enumerate(children):
                edge = ' braves-group-end' if index == len(children) - 1 else ''
                self.assertEqual(ch['headerClass'], 'ag-header-align-center')
                self.assertEqual(ch['cellClass'], 'ag-cell-align-center' + edge)
                self.assertTrue(ch['suppressMovable'])
        group_headers = [c.get('headerName') for c in cdefs if 'children' in c]
        self.assertEqual(group_headers, ['2PT', '3PT', 'FT', 'REB', 'Key Stats'])
        key_stats = next(c for c in cdefs if c.get('headerName') == 'Key Stats')
        self.assertEqual([ch['field'] for ch in key_stats['children']], ['PIP', 'SCP', 'FBP', 'POT'])
        self.assertEqual([ch['headerName'] for ch in key_stats['children']], ['PIP', 'SCP', 'FBP', 'POT'])
        tail_cols = [c['field'] for c in cdefs if 'field' in c and c['field'] not in ('Lineup', 'Min', '+/-')]
        self.assertEqual(tail_cols, ['AST', 'TO', 'ST', 'BS', 'PF', 'FD', 'PTS', 'PPP'])
        headers = {c['field']: c['headerName'] for c in cdefs if 'field' in c}
        self.assertEqual(headers['AST'], 'AS')
        self.assertEqual(headers['PTS'], 'PT')
        self.assertEqual(headers['BS'], 'BS')
        self.assertEqual(headers['PPP'], 'PPP')
        self.assertNotIn('eFG%', headers)
        self.assertNotIn('PM', headers)
        widths = _leaf_widths(cdefs)
        self.assertEqual(widths['Min'], (44, 48))
        self.assertEqual(widths['+/-'], (34, 36))
        self.assertEqual(widths['2M'], (22, 22))
        self.assertEqual(widths['2A'], (22, 22))
        self.assertEqual(widths['3M'], (22, 22))
        self.assertEqual(widths['FTM'], (22, 22))
        self.assertEqual(widths['FTA'], (22, 22))
        self.assertEqual(widths['OR'], (22, 22))
        self.assertEqual(widths['DR'], (22, 22))
        self.assertEqual(widths['REB'], (22, 22))
        self.assertEqual(widths['2FG%'], (42, 42))
        self.assertEqual(widths['3FG%'], (42, 42))
        self.assertEqual(widths['FT%'], (42, 42))
        self.assertEqual(widths['AST'], (28, 30))
        self.assertEqual(widths['TO'], (28, 30))
        self.assertEqual(widths['ST'], (28, 30))
        self.assertEqual(widths['BS'], (28, 30))
        self.assertEqual(widths['PF'], (28, 30))
        self.assertEqual(widths['FD'], (28, 30))
        self.assertEqual(widths['PTS'], (36, 40))
        self.assertEqual(widths['PIP'], (26, 26))
        self.assertEqual(widths['SCP'], (26, 26))
        self.assertEqual(widths['FBP'], (26, 26))
        self.assertEqual(widths['POT'], (26, 26))
        self.assertEqual(widths['PPP'], (36, 40))
        self.assertEqual(sum(pair[1] for pair in widths.values()), 1022)

    def test_dmc_table_from_df_group_headers_and_alignments(self):
        from pages.game import _dmc_table_from_df
        import pandas as pd
        df = pd.DataFrame([{
            'Team': 'Taipei Fubon Braves', 'Min': '265:00',
            '2M': 26, '2A': 44, '2FG%': '59.1%',
            '3M': 8, '3A': 34, '3FG%': '23.5%',
            'FTM': 21, 'FTA': 37, 'FT%': '56.8%',
            'OR': 16, 'DR': 42, 'REB': 58,
            'AST': 18, 'TO': 23, 'ST': 12, 'BS': 5, 'PF': 24, 'FD': 29, 'PTS': 97
        }])
        card = _dmc_table_from_df(df, is_team_summary=True)
        # Verify component contains dmc.Table with Thead containing 2 rows (group header + sub header)
        tbl = card.children if hasattr(card, 'children') and not isinstance(card.children, list) else card
        # Find the dmc.Table inside
        import dash_mantine_components as dmc
        def _find_dmc_table(node):
            if isinstance(node, dmc.Table):
                return node
            if hasattr(node, 'children'):
                ch = node.children
                if isinstance(ch, list):
                    for c in ch:
                        res = _find_dmc_table(c)
                        if res:
                            return res
                else:
                    return _find_dmc_table(ch)
            return None
        dmc_tbl = _find_dmc_table(card)
        self.assertIsNotNone(dmc_tbl)
        thead = dmc_tbl.children[0]
        # Thead has 2 Tr rows
        self.assertEqual(len(thead.children), 2)
        top_row = thead.children[0]
        sub_row = thead.children[1]
        top_titles = [th.children for th in top_row.children]
        self.assertIn('TEAM', top_titles)
        self.assertIn('2PT', top_titles)
        self.assertIn('3PT', top_titles)
        self.assertIn('FT', top_titles)
        self.assertIn('REB', top_titles)
        self.assertIn('AS', top_titles)
        self.assertIn('PT', top_titles)
        self.assertIn('BS', top_titles)
        self.assertNotIn('AST', top_titles)
        self.assertNotIn('PTS', top_titles)
        self.assertNotIn('BL', top_titles)
        self.assertIn('FD', top_titles)
        sub_titles = [th.children for th in sub_row.children]
        self.assertEqual(sub_titles, ['M', 'A', '%', 'M', 'A', '%', 'M', 'A', '%', 'O', 'D', 'T'])

        def walk(node):
            yield node
            ch = getattr(node, 'children', None)
            if isinstance(ch, (list, tuple)):
                for child in ch:
                    yield from walk(child)
            elif ch is not None:
                yield from walk(ch)

        header_kinds = {
            'braves-th-span',
            'braves-th-span-tight',
            'braves-th-group',
            'braves-th-sub',
            'braves-th-single',
        }

        def assert_header_tokens(table):
            for node in walk(table):
                if isinstance(node, dmc.TableTh):
                    tokens = (node.className or '').split()
                    self.assertTrue(tokens)
                    self.assertIn(tokens[0], header_kinds)
                    self.assertEqual(tokens, [tokens[0]])
                    self.assertFalse(getattr(node, 'style', None))
                if isinstance(node, dmc.TableTd):
                    self.assertFalse((node.style or {}).get('textAlign'))

        assert_header_tokens(dmc_tbl)
        self.assertFalse(any(
            'braves-group-end' in (th.className or '').split()
            for th in list(top_row.children) + list(sub_row.children)
        ))
        body_edge = [
            'braves-group-end' in (td.className or '').split()
            for td in dmc_tbl.children[1].children[0].children
        ]
        self.assertEqual(body_edge, [
            False, True,
            False, False, True,
            False, False, True,
            False, False, True,
            False, False, True,
            False, False, False, False, False, False, False,
        ])

        pace = pd.DataFrame([{
            'Team': 'Braves', 'Pace': '70.0',
            'eFG%': '52.0%', 'TO%': '12.0%', 'ORB%': '28.0%', 'FT-R': '25.0%',
        }, {
            'Team': 'Visitors', 'Pace': '70.0',
            'eFG%': '48.0%', 'TO%': '16.0%', 'ORB%': '22.0%', 'FT-R': '20.0%',
        }])
        pace_card = _dmc_table_from_df(pace, is_team_summary=True, title='Pace & Four Factors')
        pace_tbl = _find_dmc_table(pace_card)
        pace_top = [th.children for th in pace_tbl.children[0].children[0].children]
        pace_sub = [th.children for th in pace_tbl.children[0].children[1].children]
        self.assertEqual(pace_top, ['TEAM', 'PACE', 'FOUR FACTORS'])
        self.assertEqual(pace_sub, ['eFG%', 'TO%', 'ORB%', 'FT-R'])
        assert_header_tokens(pace_tbl)
        self.assertFalse(any(
            'braves-group-end' in (th.className or '').split()
            for th in walk(pace_tbl) if isinstance(th, dmc.TableTh)
        ))
        pace_body = [
            'braves-group-end' in (td.className or '').split()
            for td in pace_tbl.children[1].children[0].children
        ]
        self.assertEqual(pace_body, [False, True, False, False, False, True])
        advanced = pd.DataFrame([{
            'Team': 'Braves', 'PPP': '1.15', 'AS/TO': '1.50', 'AST%': '62.5%', '3P-R': '40.0%', 'TS%': '55.0%',
        }, {
            'Team': 'Visitors', 'PPP': '0.90', 'AS/TO': '1.00', 'AST%': '33.3%', '3P-R': '35.0%', 'TS%': '48.0%',
        }])
        advanced_card = _dmc_table_from_df(advanced, is_team_summary=True, title='ADVANCED')
        advanced_tbl = _find_dmc_table(advanced_card)
        advanced_top = [th.children for th in advanced_tbl.children[0].children[0].children]
        self.assertEqual(advanced_top, ['TEAM', 'PPP', 'AS/TO', 'AST%', '3P-R', 'TS%'])
        self.assertEqual(len(advanced_tbl.children[0].children), 1)
        assert_header_tokens(advanced_tbl)
        self.assertFalse(any(
            'braves-group-end' in (th.className or '').split()
            for th in walk(advanced_tbl) if isinstance(th, dmc.TableTh)
        ))
        advanced_tds = [n for n in walk(advanced_card) if isinstance(n, dmc.TableTd)]
        ppp = next(td for td in advanced_tds if td.children == '1.15')
        self.assertEqual(ppp.style.get('color'), '#0077b6')
        three_rate = next(td for td in advanced_tds if td.children == '40.0%')
        self.assertFalse(three_rate.style)
        assist_pct = next(td for td in advanced_tds if td.children == '62.5%')
        self.assertEqual(assist_pct.style.get('color'), '#0077b6')
        assist_ratio = next(td for td in advanced_tds if td.children == '1.50')
        self.assertEqual(assist_ratio.style.get('color'), '#0077b6')
        true_shooting = next(td for td in advanced_tds if td.children == '55.0%')
        self.assertEqual(true_shooting.style.get('color'), '#0077b6')
        key = pd.DataFrame([{
            'Team': 'Braves',
            'PIPM': 4, 'PIPA': 8, 'PIP': 10,
            'SCP2M': 1, 'SCP2A': 2, 'SCP3M': 1, 'SCP3A': 1, 'SCP': 5,
            'FBP2M': 1, 'FBP2A': 1, 'FBP3M': 0, 'FBP3A': 1, 'FBP': 4,
            'POT2M': 0, 'POT2A': 0, 'POT3M': 1, 'POT3A': 1, 'POT': 3,
            'BP': 7,
        }])
        key_card = _dmc_table_from_df(key, is_team_summary=True, title='Paint / 2nd Chance / Fastbreak / Off TO / Bench')
        key_tbl = _find_dmc_table(key_card)
        key_top = [th.children for th in key_tbl.children[0].children[0].children]
        key_sub = [th.children for th in key_tbl.children[0].children[1].children]
        self.assertEqual(key_top, [
            'TEAM', 'Points in the Paint', 'Second Chance Points',
            'Fast Break Points', 'Points off Turnovers', 'BP',
        ])
        self.assertEqual(key_sub, ['M', 'A', 'PT', '2M', '2A', '3M', '3A', 'PT', '2M', '2A', '3M', '3A', 'PT', '2M', '2A', '3M', '3A', 'PT'])
        assert_header_tokens(key_tbl)
        self.assertFalse(any(
            'braves-group-end' in (th.className or '').split()
            for th in walk(key_tbl) if isinstance(th, dmc.TableTh)
        ))
        key_body = [
            'braves-group-end' in (td.className or '').split()
            for td in key_tbl.children[1].children[0].children
        ]
        self.assertEqual(key_body, [
            True,
            False, False, True,
            False, False, False, False, True,
            False, False, False, False, True,
            False, False, False, False, True,
            False,
        ])

    def test_dmc_table_winner_color_and_team_stripe(self):
        from pages.game import _dmc_table_from_df
        import pandas as pd
        import dash_mantine_components as dmc
        df = pd.DataFrame([
            {'Team': 'Home', 'PTS': 88},
            {'Team': 'Away', 'PTS': 79},
        ])
        card = _dmc_table_from_df(df, is_team_summary=True)

        def walk(node):
            yield node
            ch = getattr(node, 'children', None)
            if isinstance(ch, (list, tuple)):
                for child in ch:
                    yield from walk(child)
            elif ch is not None:
                yield from walk(ch)

        tds = [n for n in walk(card) if isinstance(n, dmc.TableTd)]
        pts_home = next(td for td in tds if td.children == '88')
        pts_away = next(td for td in tds if td.children == '79')
        self.assertEqual(pts_home.style.get('color'), '#0077b6')
        self.assertEqual(pts_home.style.get('fontWeight'), 700)
        self.assertFalse(pts_away.style)
        team_home = next(td for td in tds if td.children == 'Home')
        team_away = next(td for td in tds if td.children == 'Away')
        self.assertEqual(team_home.style.get('borderLeft'), '3.5px solid #0077b6')
        self.assertEqual(team_away.style.get('borderLeft'), '3.5px solid #94a3b8')

        ordered = pd.DataFrame([
            {'Team': 'Zebra', 'PTS': 79},
            {'Team': 'Alpha', 'PTS': 88},
        ])
        named = _dmc_table_from_df(
            ordered, is_team_summary=True, away_name='Zebra', home_name='Alpha',
        )
        named_tds = [n for n in walk(named) if isinstance(n, dmc.TableTd)]
        self.assertEqual(named_tds[0].children, 'Zebra')
        self.assertEqual(named_tds[0].style.get('borderLeft'), '3.5px solid #94a3b8')
        alpha = next(td for td in named_tds if td.children == 'Alpha')
        self.assertEqual(alpha.style.get('borderLeft'), '3.5px solid #0077b6')
        winner = next(td for td in named_tds if td.children == '88')
        self.assertEqual(winner.style.get('color'), '#0077b6')
        self.assertEqual(winner.style.get('fontWeight'), 700)

        def pts_colors(frame, title=None):
            painted = _dmc_table_from_df(frame, is_team_summary=True, title=title)
            cells = [n for n in walk(painted) if isinstance(n, dmc.TableTd)]
            found = {}
            for td in cells:
                if td.children in ('Home', 'Away', 'A', 'B', 'C', 'Zebra', 'Alpha'):
                    continue
                found.setdefault(td.children, []).append((td.style or {}).get('color'))
            return found

        shared = pts_colors(pd.DataFrame([
            {'Team': 'A', 'PTS': 20},
            {'Team': 'B', 'PTS': 18},
            {'Team': 'C', 'PTS': 20},
        ]))
        self.assertEqual(shared['20'], ['#0077b6', '#0077b6'])
        self.assertEqual(shared['18'], [None])
        tied = pts_colors(pd.DataFrame([
            {'Team': 'A', 'PTS': '20'},
            {'Team': 'B', 'PTS': ''},
            {'Team': 'C', 'PTS': '20'},
        ]))
        self.assertEqual(tied.get('20'), [None, None])
        self.assertNotIn('#0077b6', tied.get('', []))
        best = pts_colors(pd.DataFrame([
            {'Team': 'A', 'PTS': '20'},
            {'Team': 'B', 'PTS': ''},
            {'Team': 'C', 'PTS': '18'},
        ]))
        self.assertEqual(best['20'], ['#0077b6'])
        self.assertEqual(best['18'], [None])
        alone = pts_colors(pd.DataFrame([
            {'Team': 'A', 'PTS': '12'},
            {'Team': 'B', 'PTS': ''},
        ]))
        self.assertEqual(alone['12'], [None])
        zeros = pts_colors(pd.DataFrame([
            {'Team': 'A', 'PTS': 0},
            {'Team': 'B', 'PTS': 5},
        ]))
        self.assertEqual(zeros['0'], [None])
        self.assertEqual(zeros['5'], ['#0077b6'])
        lower = pts_colors(pd.DataFrame([
            {'Team': 'A', 'TO': 4},
            {'Team': 'B', 'TO': 1},
            {'Team': 'C', 'TO': 1},
        ]))
        self.assertEqual(lower['1'], ['#0077b6', '#0077b6'])
        self.assertEqual(lower['4'], [None])
        fouls = pts_colors(pd.DataFrame([
            {'Team': 'A', 'PTS': 9},
            {'Team': 'B', 'PTS': 3},
            {'Team': 'C', 'PTS': 3},
        ]), title='Fouls')
        self.assertEqual(fouls['3'], ['#0077b6', '#0077b6'])
        self.assertEqual(fouls['9'], [None])
        timeouts = pts_colors(pd.DataFrame([
            {'Team': 'A', 'Full': 2},
            {'Team': 'B', 'Full': 0},
        ]), title='Timeouts')
        self.assertEqual(timeouts['2'], [None])
        self.assertEqual(timeouts[''], [None])


class ReportPlayerSummaryContractTests(unittest.TestCase):
    def test_report_payload_includes_side_matched_player_summary_rows(self):
        from synergy_reporter.report_components import report_table_payload

        home_rows = [
            {'#': 'TEAM / COACHES', 'OR': 1, 'DR': None, 'REB': 1, 'TO': None, 'PF': None},
            {'#': 'TOTAL', 'Min': '200:00', '+/-': 9, 'BS': 0, 'PTS': 88},
        ]
        away_rows = [
            {'#': 'TEAM / COACHES', 'OR': None, 'DR': 2, 'REB': 2, 'TO': 1, 'PF': None},
            {'#': 'TOTAL', 'Min': '200:00', '+/-': -9, 'BS': 0, 'PTS': 79},
        ]
        match = {'home_team': 'Braves', 'away_team': 'Kings'}
        payload = report_table_payload(
            {'p_summary_dict': {'Braves': home_rows, 'Kings': away_rows}},
            {},
            match,
        )
        self.assertEqual(payload['p_summary_home'], home_rows)
        self.assertEqual(payload['p_summary_away'], away_rows)

        missing_away = report_table_payload(
            {'p_summary_dict': {'Braves': home_rows}},
            {},
            match,
        )
        self.assertEqual(missing_away['p_summary_home'], home_rows)
        self.assertEqual(missing_away['p_summary_away'], [])

        empty = report_table_payload({}, {}, match)
        self.assertEqual(empty['p_summary_home'], [])
        self.assertEqual(empty['p_summary_away'], [])

    def test_report_player_summary_css_js_and_pdf_contracts(self):
        import os
        assets_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'assets')
        with open(os.path.join(assets_dir, 'report.css'), encoding='utf-8') as handle:
            css = handle.read()
        with open(os.path.join(assets_dir, 'report_blocks.js'), encoding='utf-8') as handle:
            blocks_js = handle.read()
        with open(os.path.join(assets_dir, 'report_pdf.js'), encoding='utf-8') as handle:
            pdf_js = handle.read()

        self.assertIn('.report-js-table tfoot tr.report-summary-row td', css)
        self.assertIn('background-color: #f1f5f9;', css)
        self.assertIn('border-top: 2px solid #cbd5e1;', css)
        self.assertIn('function summaryRowsFor', blocks_js)
        self.assertIn("label === 'TEAM / COACHES' || isTotal", blocks_js)
        self.assertIn('td.colSpan = 2;', blocks_js)
        self.assertIn('formatCell(col, row[col], isTotal)', blocks_js)
        self.assertIn('_summaryLabelNeed', blocks_js)
        self.assertIn('borderTopWidth', pdf_js)








