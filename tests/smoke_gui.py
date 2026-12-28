#!/usr/bin/env python3
"""Headless smoke test for the Qt pieces.

Run inside calibre's interpreter, with no display:

    set QT_QPA_PLATFORM=offscreen
    calibre-debug tests/smoke_gui.py

Instantiates the panels and the compact dialog for real, which catches layout and API errors
that importing alone would not.
"""

import sys
import traceback

FAILURES = []


def check(name, fn):
    try:
        fn()
        print('  PASS  %s' % name)
    except Exception:
        print('  FAIL  %s' % name)
        traceback.print_exc()
        FAILURES.append(name)


def main():
    from calibre.customize.ui import initialize_plugins
    initialize_plugins()

    from qt.core import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])

    state = {}

    def import_modules():
        from calibre_plugins.epub_layout_fix import (action_base, config, dialog, fixer,
                                                     jobs, panel, ui)
        state['mods'] = (action_base, config, dialog, fixer, jobs, panel, ui)

    check('modules import', import_modules)
    if FAILURES:
        return 1

    action_base, config, dialog, fixer, jobs, panel, ui = state['mods']

    def actions_registered():
        from calibre.customize.ui import initialized_plugins
        names = {p.name for p in initialized_plugins()}
        for want in ('EPUB Layout Fix', 'EPUB Layout Fix - quick run',
                     'EPUB Layout Fix - convert and fix', 'EPUB Layout Fix - report'):
            assert want in names, 'missing action: %s' % want
    check('all four actions registered', actions_registered)

    def build_report_dialog():
        from calibre_plugins.epub_layout_fix.report_dialog import ReportDialog
        results = [
            {'book_id': 1, 'title': 'Needs work', 'name': 'a.epub', 'changed': True,
             'image_pages': 2, 'svg_repaired': 0, 'cover_fixed': True, 'dead_links': 1,
             'skipped': 3,
             'ledger': [{'page': 'p1.xhtml', 'action': 'rewrite', 'category': 'full-page-image',
                         'reason': 'effective width 100%', 'width': 1200, 'height': 1800},
                        {'page': 'p2.xhtml', 'action': 'skip', 'category': 'too-narrow',
                         'reason': 'effective width 40%', 'width': 400, 'height': 600}]},
            {'book_id': 2, 'title': 'Already fine', 'name': 'b.epub', 'changed': False,
             'ledger': []},
            {'book_id': 3, 'title': 'Broken', 'name': 'c.epub', 'error': 'unreadable',
             'ledger': []},
        ]
        d = ReportDialog(None, results)
        assert d.tree.topLevelItemCount() == 3, 'one row per book'
        assert d.tree.topLevelItem(0).childCount() == 2, 'ledger rows hang off the book'
        rows = d.rows()
        assert len(rows) == 4, 'flattened export covers every ledger row plus the empties: %d' % len(rows)
        assert rows[0][1] == 'p1.xhtml' and rows[0][3] == 'full-page-image', rows[0]
    check('ReportDialog builds and flattens', build_report_dialog)

    def csv_is_not_a_formula():
        """Every exported field is book text, so it is whatever the EPUB said.

        Excel and LibreOffice evaluate a cell starting with =, +, - or @, which makes a book
        titled "=cmd|'/c calc'!A1" run when the report is opened.
        """
        from calibre_plugins.epub_layout_fix.report_dialog import ReportDialog
        for hostile in ("=cmd|'/c calc'!A1", '+1234', '-5', '@SUM(1+1)', '\tx', '\rx'):
            got = ReportDialog._csv_safe(hostile)
            assert got.startswith("'"), 'not neutralised: %r -> %r' % (hostile, got)
            assert got[1:] == hostile, 'text was altered: %r -> %r' % (hostile, got)
        for ordinary in ('Normal Title', 'a=b', '', '1200'):
            assert ReportDialog._csv_safe(ordinary) == ordinary, ordinary
        assert ReportDialog._csv_safe(None) == '', 'None becomes empty, not "None"'
        assert ReportDialog._csv_safe(1200) == '1200', 'numbers survive as text'
    check('CSV export cannot smuggle a spreadsheet formula', csv_is_not_a_formula)

    def polish_ops():
        ops = panel.polish_operations()
        assert ops, 'no polish operations discovered'
        keys = {k for k, _l, _h in ops}
        assert 'upgrade_book' not in keys, 'the target version decides about the upgrade'
        assert 'cover' not in keys and 'opf' not in keys, 'file-argument options should be hidden'
        assert 'from the library' in dict((k, h) for k, _l, h in ops)['jacket'], 'it does more'
        print('        %d operations: %s' % (len(ops), ', '.join(sorted(keys))))
    check('polish operations come from calibre', polish_ops)

    def build_layout_panel():
        w = panel.LayoutFixWidget(None)
        assert w.TITLE
        w.commit()
        state['layout_panel'] = w
    check('LayoutFixWidget builds and commits', build_layout_panel)

    def check_book_box():
        w = panel.LayoutFixWidget(None)
        assert w.check_book.isChecked(), 'it is on unless somebody turned it off'
        w.check_book.setChecked(False)
        w.commit()
        assert not config.check_book_enabled(), 'the box is not saved'
        again = panel.LayoutFixWidget(None)
        assert not again.check_book.isChecked(), 'and not shown as it was saved'
        w.restore_defaults()
        w.commit()
        assert config.check_book_enabled(), 'Restore defaults does not reach it'
    check('the box for the Check book corrections works', check_book_box)

    def build_polish_panel():
        w = panel.PolishWidget(None)
        assert w.boxes, 'no operation checkboxes'
        w.commit()
    check('PolishWidget builds and commits', build_polish_panel)

    def use_calibres_settings():
        """calibre shows an operation it has not saved as off, so that is what its settings say."""
        from calibre.gui2 import gprefs
        w, saved = panel.PolishWidget(None), gprefs.get('polishing_settings')
        try:
            for settings in ({}, {'subset': True}):
                gprefs['polishing_settings'] = settings
                w._set_all(True)
                w._load_calibre_defaults()
                on = {k: True for k, box in w.boxes.items() if box.isChecked()}
                assert on == settings, on
        finally:
            gprefs['polishing_settings'] = saved or {}
    check("the button takes calibre's settings over as they are", use_calibres_settings)

    def build_automation_panel():
        w = panel.AutomationWidget(None)
        assert w.TITLE
        w.commit()
        # the master switch has to survive a round-trip, and default to off
        assert isinstance(config.auto_settings()['enabled'], bool)
    check('AutomationWidget builds and commits', build_automation_panel)

    def panels_have_a_name():
        """calibre asserts it of every panel it builds. Its own packages run without asserts, those
        of Linux distributions with them, and there no window with our panels could open."""
        names = [w.COMMIT_NAME for w in (panel.LayoutFixWidget, panel.PolishWidget,
                                         panel.AutomationWidget)]
        assert all(names) and len(set(names)) == 3, names
    check('every panel has a name of its own', panels_have_a_name)

    def build_dialog():
        d = dialog.FixOnlyDialog(None)
        assert d.categories.count() == 2, 'expected two categories'
        assert d.stack.count() == 2
    check('FixOnlyDialog builds', build_dialog)

    def build_config_widget():
        w = config.ConfigWidget()
        titles = [p.TITLE for p in w.panels]
        assert 'Automatic' in titles, 'Automatic panel missing from the config widget: %s' % titles
        w.save_settings()
    check('ConfigWidget builds all three panels', build_config_widget)

    def settings_roundtrip():
        s = config.current_settings()
        for key in fixer.DEFAULT_SETTINGS:
            assert key in s, 'missing setting %s' % key
        enabled, ops = config.polish_settings()
        assert isinstance(ops, dict)
        assert config.target_epub_version() in ('2', '3')

        # nothing that reaches out to the network or scans the machine may run unattended
        _en, auto_ops = config.polish_settings(automatic=True)
        for key in config.AUTO_POLISH_EXCLUDED:
            assert not auto_ops.get(key), '%s must be off for automatic runs' % key

        a = config.auto_settings()
        assert set(a) == {'enabled', 'convert_formats', 'debounce', 'max_books'}
        assert 1 <= a['debounce'] <= 60
    check('settings round-trip', settings_roundtrip)

    def engine_is_gui_free():
        import inspect
        src = inspect.getsource(fixer)
        for bad in ('from qt', 'import qt', 'PyQt', 'from calibre'):
            assert bad not in src, 'engine imports %r - it must stay headless' % bad
    check('engine has no calibre/Qt imports', engine_is_gui_free)

    print('\n%d failure(s)' % len(FAILURES))
    return 1 if FAILURES else 0


if __name__ == '__main__':
    if __debug__:
        sys.exit(main())
    # calibre runs Python with -OO, which leaves out every assert, and without them nothing here
    # can fail but by an exception. So this file is compiled once more, with the asserts.
    with open(__file__, encoding='utf-8') as f:
        exec(compile(f.read(), __file__, 'exec', optimize=0))
