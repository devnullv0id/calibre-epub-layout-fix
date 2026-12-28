#!/usr/bin/env python3
"""Library-level test: the calls the toolbar actions make against a real calibre library.

    calibre-debug tests/test_library.py

Creates a throwaway library, adds a book with a deliberately broken EPUB, runs the same sequence
the GUI action does, and checks the outcome - including that calibre's own Restore original works
afterwards. No existing library is touched.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES = []


def check(name, cond, msg):
    print(('  PASS  ' if cond else '  FAIL  ') + '%-24s %s' % (name, msg))
    if not cond:
        FAILURES.append('%s: %s' % (name, msg))


def make_broken_epub(dest, name='anchors'):
    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    shutil.copy(os.path.join(HERE, 'fixtures', name + '.epub'), dest)
    shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)
    return dest


def check_convert_dialog(legacy_db, book_id):
    """Build the real conversion window with our panels and drive its category list.

    Selecting a category must actually change the visible pane - replacing the group model
    hands the view a new selection model, which silently orphans calibre's own connection.
    """
    from calibre_plugins.epub_layout_fix.dialog import make_convert_dialog
    from calibre_plugins.epub_layout_fix.panel import LayoutFixWidget, PolishWidget

    from qt.core import QApplication, QWidget
    # calibre's own Application subclass, not a bare QApplication: the metadata panel reaches for
    # Application.is_dark_theme, and a plain QApplication takes the whole process down.
    from calibre.gui2 import Application
    QApplication.instance() or Application(sys.argv[:1])

    # Config expects the legacy database wrapper, not the new_api Cache. The parent must be held
    # in a local - a temporary QWidget is collected and takes the dialog's children with it.
    parent = QWidget()
    d = make_convert_dialog(parent, legacy_db, book_id)
    titles = [w.TITLE for w in d.widgets]
    check('dialog', 'Layout fixes' in titles, 'Layout fixes panel present (%d panels)' % len(titles))
    check('dialog', 'Polish' in titles, 'Polish panel present')
    check('dialog', sum(isinstance(w, (LayoutFixWidget, PolishWidget)) for w in d.widgets) == 2,
          'exactly one of each plugin panel (no duplicates)')

    fmts = [d.output_formats.itemText(i) for i in range(d.output_formats.count())]
    check('dialog', fmts == ['EPUB'], 'output format restricted to EPUB (got %r)' % fmts)
    check('dialog', not d.output_formats.isEnabled(), 'output format combo disabled')

    # every category must swap the pane in
    seen = []
    for row in range(d._groups_model.rowCount()):
        d.groups.setCurrentIndex(d._groups_model.index(row))
        seen.append(d.scrollArea.widget() is d.widgets[row])
    check('dialog', all(seen), 'selecting each category shows its pane (%d/%d correct)'
          % (sum(seen), len(seen)))

    # Config.accept() does recommendations.update(widget.commit(...)) against a dict, so every
    # panel must return a mapping. Returning a bool raises "'bool' object is not iterable" and
    # the OK button simply fails.
    for w in d.widgets:
        got = w.commit(save_defaults=False)
        check('dialog', hasattr(got, 'keys'),
              '%s.commit() returns a mapping, not %s' % (w.TITLE.replace('\n', ' '),
                                                         type(got).__name__))

    # and the real thing: accepting the dialog must not raise
    try:
        d.accept()
        check('dialog', True, 'accept() completes without raising')
    except Exception as e:                                     # noqa: BLE001
        check('dialog', False, 'accept() raised %s: %s' % (type(e).__name__, e))

    # re-running setup_pipeline (what the input-format combo does) must not duplicate panels
    d.setup_pipeline()
    n = sum(isinstance(w, (LayoutFixWidget, PolishWidget)) for w in d.widgets)
    check('dialog', n == 2, 'panels not duplicated after setup_pipeline re-runs (found %d)' % n)
    d.groups.setCurrentIndex(d._groups_model.index(0))
    check('dialog', d.scrollArea.widget() is d.widgets[0],
          'pane switching still works after the rebuild')

    toc = next(w for w in d.widgets if hasattr(w, 'manually_fine_tune_toc'))
    check('dialog', toc.manually_fine_tune_toc.isHidden(),
          'no offer to fine-tune the ToC afterwards, which only calibre itself can do')

    # the button of the window is meant for everything in it, but saves nothing by itself
    from calibre_plugins.epub_layout_fix.config import prefs
    saved = {k: prefs[k] for k in ('min_width_percent', 'polish_enabled')}

    def shown():
        layout, polish = [next(w for w in d.widgets if isinstance(w, cls))
                          for cls in (LayoutFixWidget, PolishWidget)]
        return layout.min_width.value(), polish.enabled.isChecked()

    try:
        prefs['min_width_percent'], prefs['polish_enabled'] = 42.0, False
        d.setup_pipeline()
        before = shown()
        d.restore_defaults()
        check('dialog', before == (42.0, False) and shown() == (80.0, True),
              'Restore defaults resets our panels: %s -> %s' % (before, shown()))
        check('dialog', prefs['min_width_percent'] == 42.0 and not prefs['polish_enabled'],
              'and leaves the saved settings alone until the window is accepted')
    finally:
        for k, v in saved.items():
            prefs[k] = v
    d.break_cycles()


def check_bulk_convert_dialog(legacy_db, book_ids):
    """Selecting several books must give calibre's Bulk convert window, not the single-book one.

    The difference is not cosmetic: the single-book window carries Metadata and a Search & replace
    written against one book's text, which were being applied to every selected book.
    """
    from calibre_plugins.epub_layout_fix.dialog import make_bulk_convert_dialog
    from calibre_plugins.epub_layout_fix.panel import LayoutFixWidget, PolishWidget
    from calibre_plugins.epub_layout_fix.ui import bulk_recommendations

    from qt.core import QApplication, QWidget
    from calibre.gui2 import Application
    QApplication.instance() or Application(sys.argv[:1])

    parent = QWidget()
    d = make_bulk_convert_dialog(parent, legacy_db, book_ids)

    title = d.windowTitle()
    check('bulk', str(len(book_ids)) in title and 'ulk' in title,
          'window is the bulk one: %r' % title)

    titles = [w.TITLE.replace('\n', ' ') for w in d.widgets]
    check('bulk', sum(isinstance(w, (LayoutFixWidget, PolishWidget)) for w in d.widgets) == 2,
          'exactly one of each plugin panel (%s)' % ', '.join(titles))
    # the point of the bulk window: no per-book categories
    check('bulk', not any(t.startswith('Metadata') for t in titles),
          'no Metadata category, which cannot be shared across books')

    fmts = [d.output_formats.itemText(i) for i in range(d.output_formats.count())]
    check('bulk', fmts == ['EPUB'], 'output format restricted to EPUB (got %r)' % fmts)
    check('bulk', not d.output_formats.isEnabled(), 'output format combo disabled')

    seen = []
    for row in range(d._groups_model.rowCount()):
        d.groups.setCurrentIndex(d._groups_model.index(row))
        d.show_pane(d._groups_model.index(row))
        seen.append(d.scrollArea.widget() is d.widgets[row])
    check('bulk', all(seen), 'selecting each category shows its pane (%d/%d correct)'
          % (sum(seen), len(seen)))

    # BulkConfig.accept() iterates _groups_model.widgets and does recs.update(w.commit(...)),
    # so every panel in the model must return a mapping
    for w in d._groups_model.widgets:
        got = w.commit(save_defaults=False)
        check('bulk', hasattr(got, 'keys'),
              '%s.commit() returns a mapping, not %s' % (w.TITLE.replace('\n', ' '),
                                                         type(got).__name__))
    try:
        d.accept()
        check('bulk', True, 'accept() completes without raising')
    except Exception as e:                                     # noqa: BLE001
        check('bulk', False, 'accept() raised %s: %s' % (type(e).__name__, e))

    d.setup_pipeline()
    n = sum(isinstance(w, (LayoutFixWidget, PolishWidget)) for w in d.widgets)
    check('bulk', n == 2, 'panels not duplicated after setup_pipeline re-runs (found %d)' % n)

    # --- per-book recommendations honour the saved-settings checkbox ---
    # The checkbox promises, in calibre's own words, that "for settings that cannot be specified
    # in this dialog" the values saved for that book are used. So the marker has to be an option
    # the bulk window does not carry - debug_pipeline, since there is no Debug category here -
    # and an option it does carry must come from the window instead.
    from calibre.ebooks.conversion.config import GuiRecommendations, save_specifics

    marker = GuiRecommendations()
    marker['debug_pipeline'] = '/tmp/eplf-debug-marker'
    marker['change_justification'] = 'center'
    save_specifics(legacy_db, book_ids[0], marker)

    d.opt_individual_saved_settings.setChecked(True)
    recs_for = bulk_recommendations(legacy_db, d)
    got = recs_for(book_ids[0], 'EPUB')
    as_dict = {r[0]: r[1] for r in got}
    check('bulk', all(isinstance(r, tuple) and len(r) == 3 for r in got),
          'recommendations are (name, value, level) triples (%d of them)' % len(got))
    check('bulk', as_dict.get('debug_pipeline') == '/tmp/eplf-debug-marker',
          "a setting the window cannot specify comes from the book's saved settings")

    window = {r[0]: r[1] for r in (d.recommendations or ())}
    shared = [k for k in ('change_justification',) if k in window]
    check('bulk', all(as_dict.get(k) == window[k] for k in shared),
          'a setting the window does carry comes from the window, not the book (%s)'
          % ', '.join('%s=%r' % (k, as_dict.get(k)) for k in shared))

    other = recs_for(book_ids[1], 'EPUB') if len(book_ids) > 1 else []
    check('bulk', not any(r[0] == 'debug_pipeline' and r[1] == marker['debug_pipeline']
                          for r in other),
          "another book does not inherit the first book's saved setting")

    d.opt_individual_saved_settings.setChecked(False)
    off = bulk_recommendations(legacy_db, d)(book_ids[0], 'EPUB')
    check('bulk', not any(r[0] == 'debug_pipeline' and r[1] == marker['debug_pipeline']
                          for r in off),
          'unticking the checkbox drops the saved settings')

    d.break_cycles()


class FakeSignal(object):
    def __init__(self):
        self.emitted = []

    def emit(self, *args):
        self.emitted.append(args)


class FakeViewport(object):
    def __init__(self):
        self.updates = 0

    def update(self):
        self.updates += 1


class FakeHeader(object):
    def __init__(self):
        self._vp = FakeViewport()

    def viewport(self):
        return self._vp


class FakeModel(object):
    """Close enough to BooksModel that a wrong call signature shows up here."""

    def __init__(self):
        self.refreshed = []
        self.headerDataChanged = FakeSignal()
        self.rows = 3
        #: calibre stores ``(colour, QIcon)`` pairs here, never bare icons
        self.marked_text_icons = {}

    def refresh_ids(self, ids, current_row=-1):
        self.refreshed.extend(ids)

    def rowCount(self, parent=None):
        return self.rows

    def marked_text_icon_for(self, key):
        """The same subscripting BooksModel does, so a wrong shape fails here too.

        Seeding this cache with a bare QIcon made the real method raise inside ``headerData``,
        which cost *every* row its pin - and the fake, having no such attribute at all, quietly
        swallowed the seeding attempt and reported success.
        """
        colour, icon = self.marked_text_icons[key]
        return icon


class FakeView(object):
    def __init__(self):
        self._model = FakeModel()
        self._header = FakeHeader()
        self._vp = FakeViewport()

    def model(self):
        return self._model

    def verticalHeader(self):
        return self._header

    def viewport(self):
        return self._vp


class FakeSearch(object):
    """Stands in for calibre's search box, which the flagging filters with."""

    def __init__(self):
        self.current_text = ''
        self.history = []

    def set_search_string(self, text):
        self.current_text = text
        self.history.append(text)


class FakeStatusBar(object):
    def __init__(self):
        self.messages = []

    def show_message(self, msg, timeout=0):
        self.messages.append(msg)


from qt.core import QObject as _QObject


class FakeGui(_QObject):
    """Just enough of calibre's main window for the action's job plumbing.

    A QObject rather than a plain object because InterfaceAction.__init__ passes it straight to
    QObject.__init__ as the parent.
    """

    def __init__(self, legacy_db):
        _QObject.__init__(self)
        self.current_db = legacy_db
        self.library_view = FakeView()
        self.search = FakeSearch()
        self.status_bar = FakeStatusBar()
        self.iactions = {}
        self.covers_refreshed = 0
        self.dialogs = []

    def refresh_cover_browser(self):
        self.covers_refreshed += 1

    def job_exception(self, *a, **kw):
        pass


def check_action_end_to_end(legacy_db, book_id, tmp):
    """The toolbar action's own path: build the spec, run it, write it back, report.

    Everything between picking a book and the summary dialog, driven for real - the only part
    stubbed out is calibre's main window.
    """
    print('\n=== toolbar action, spec to write-back ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import jobs, ui
    from calibre_plugins.epub_layout_fix.config import prefs

    db = legacy_db.new_api
    gui = FakeGui(legacy_db)
    act = ui.FixLayoutQuickGui(gui, None)
    act.gui = gui

    reported = {}
    act._report = lambda results, silent=False: reported.update(
        {'results': results, 'silent': silent})

    saved = {k: prefs.get(k) for k in ('dark_cover', 'cover_color', 'fix_images')}
    try:
        # --- settings the action reads must reach the spec ---
        prefs['cover_color'] = '#101010'
        prefs['dark_cover'] = True
        specs, missing = act._epub_jobs([book_id])
        check('action2', len(specs) == 1 and not missing, 'one spec built for one EPUB book')
        spec = specs[0]
        check('action2', spec['settings']['cover_color'] == '#101010',
              'the stored settings reach the job spec')
        check('action2', os.path.exists(spec['path']), 'the format was copied out to a temp file')
        check('action2', spec['book_id'] == book_id and spec['title'],
              'the spec carries the book id and title')

        # --- run it the way the job thread does ---
        result = jobs.run_single(spec)
        check('action2', not result['error'], 'the worker succeeded: %s' % (result['error'] or ''))
        check('action2', result['changed'], 'the book was changed')

        # --- write it back ---
        act._commit_results([result])
        check('action2', not result.get('error'), 'commit reported no error')
        check('action2', book_id in gui.library_view.model().refreshed,
              'the library view was refreshed for the book')
        check('action2', not os.path.exists(spec['path']),
              'the temp file was removed after committing')

        fmts = {f.upper() for f in db.formats(book_id)}
        check('action2', 'ORIGINAL_EPUB' in fmts, 'a backup was made (%s)' % sorted(fmts))

        out = os.path.join(tmp, 'committed.epub')
        db.copy_format_to(book_id, 'EPUB', out)
        with zipfile.ZipFile(out) as z:
            texts = [z.read(n).decode('utf-8', 'replace') for n in z.namelist()
                     if n.endswith('.xhtml')]
        check('action2', any('#101010' in t for t in texts) or not any(
            'epub-layout-fix' in t for t in texts),
            'the chosen letterbox colour is in the committed book')

        # --- a book with nothing to convert produces no spec, not a crash ---
        empty = db.add_books([(Metadata('No Formats', ['Nobody']), {})],
                             add_duplicates=True)[0][0]
        specs2, missing2 = act._epub_jobs([empty])
        check('action2', not specs2 and missing2 == [empty],
              'a book with no EPUB is reported as missing, not queued')
        check('action2', act._convert_jobs([empty]) == [],
              'a book with no formats at all yields no conversion job')

        # --- temp files are cleaned up even when nothing was committed ---
        specs3, _ = act._epub_jobs([book_id])
        path3 = specs3[0]['path']
        act._commit_results([{'book_id': book_id, 'path': path3, 'changed': False,
                              'error': None, 'name': 'x'}])
        check('action2', not os.path.exists(path3),
              'an unchanged book still has its temp file removed')

        # --- two runs over the same book must not eat its original ----------------------
        # calibre's save_original_format overwrites. Queue the same book twice before either
        # finishes - a double-clicked button, or a manual run racing the import listener - and
        # both jobs carry changed=True from the same pristine copy. The second commit would
        # then save the first one's output over the real original, leaving Restore original
        # restoring an already-processed book.
        import hashlib

        def sha(bid, fmt):
            p = db.format_abspath(bid, fmt)
            if not p:
                return None
            with open(p, 'rb') as f:
                return hashlib.sha256(f.read()).hexdigest()

        twice = db.add_books(
            [(Metadata('Double Run', ['Test Author']),
              {'EPUB': make_broken_epub(os.path.join(tmp, 'twice.epub'))})],
            add_duplicates=True)[0][0]
        pristine = sha(twice, 'EPUB')
        a_specs, _ = act._epub_jobs([twice])
        b_specs, _ = act._epub_jobs([twice])          # both copied out before either commits
        act._commit_results([jobs.run_single(a_specs[0])])
        first_backup = sha(twice, 'ORIGINAL_EPUB')
        check('twice', first_backup == pristine,
              'the first run backs up the pristine book')
        act._commit_results([jobs.run_single(b_specs[0])])
        check('twice', sha(twice, 'ORIGINAL_EPUB') == pristine,
              'and a second overlapping run leaves that backup alone')

        # --- a repaired cover is one with or without dark bands -------------------------
        prefs['dark_cover'] = False
        cover = db.add_books(
            [(Metadata('Plain Cover', ['Test Author']),
              {'EPUB': make_broken_epub(os.path.join(tmp, 'plain.epub'), 'imgcover')})],
            add_duplicates=True)[0][0]
        result = jobs.run_single(act._epub_jobs([cover])[0][0])
        act._commit_results([result])
        del act._report                                        # the real one again
        text = summary_of(act, [result])[0]
        check('action2', 'Covers repaired: 1' in text, 'the summary counts it:\n%s' % text)
    finally:
        for k, v in saved.items():
            if v is not None:
                prefs[k] = v


def check_target_version(legacy_db, tmp):
    """With EPUB 2 as the target a book keeps its version, whatever else is done to it."""
    print('\n=== target version ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.gui2 import gprefs
    from calibre_plugins.epub_layout_fix import fixer, jobs, ui
    from calibre_plugins.epub_layout_fix.config import prefs

    act = ui.FixLayoutQuickGui(FakeGui(legacy_db), None)
    act.gui = act.parent()
    book_id = legacy_db.new_api.add_books(
        [(Metadata('Stays EPUB 2', ['X']),
          {'EPUB': make_broken_epub(os.path.join(tmp, 'two.epub'), 'epub2')})],
        add_duplicates=True)[0][0]

    saved = {k: prefs.get(k) for k in ('target_epub_version', 'polish_enabled', 'polish_ops')}
    calibres = gprefs.get('polishing_settings')
    try:
        prefs['polish_enabled'] = True
        for target, ops, polishing, what in (
                ('2', {}, {}, 'as the plugin comes'),
                ('2', {}, {'upgrade_book': True}, "with calibre's own polish settings"),
                ('2', {'upgrade_book': True}, {}, 'with settings saved by an earlier version'),
                ('3', {'upgrade_book': False}, {}, 'and with EPUB 3 it is upgraded')):
            prefs['target_epub_version'], prefs['polish_ops'] = target, ops
            gprefs['polishing_settings'] = polishing
            spec = act._epub_jobs([book_id])[0][0]
            result = jobs.run_single(spec)
            version = fixer.epub_version(spec['path'])
            check('version', result['changed'] and version[0] == target,
                  '%s: EPUB %s' % (what, version))
            act._discard(spec)

        # two more of calibre's options need the library, and mean nothing to the polish stage
        prefs['polish_ops'] = {}
        for polishing, wanted in (({'do_cover': True, 'metadata': True}, []),
                                  ({'do_cover': True, 'metadata': True, 'subset': True}, ['subset'])):
            gprefs['polishing_settings'] = polishing
            spec = act._epub_jobs([book_id])[0][0]
            check('version', [k for k, on in spec['polish_ops'].items() if on] == wanted,
                  'of %s it takes what the Polish panel offers: %s'
                  % (', '.join(polishing), spec['polish_ops']))
            act._discard(spec)
    finally:
        gprefs['polishing_settings'] = calibres or {}
        for k, v in saved.items():
            prefs[k] = v


def check_saving(legacy_db, tmp):
    """A converted book is saved whatever there was to repair, and a book that polish or beautify
    changed is as well. An upgrade to EPUB 3 is no reason to replace a book that had no fault."""
    print('\n=== what gets saved ===')
    import calibre.gui2 as _gui2
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import jobs, ui
    from calibre_plugins.epub_layout_fix.config import prefs

    db = legacy_db.new_api
    gui = FakeGui(legacy_db)
    act = ui.ConvertAndFixGui(gui, None)
    act.gui = gui

    def add(title, fmt, path):
        return db.add_books([(Metadata(title, ['X']), {fmt: path})], add_duplicates=True)[0][0]

    def content(book_id, fmt='EPUB'):
        path = db.format_abspath(book_id, fmt)
        if path:
            with open(path, 'rb') as f:
                return f.read()

    def run(specs):
        result = jobs.run_single(specs[0])
        act._commit_results([result])
        return summary_of(act, [result])

    # an EPUB 2 and an EPUB 3 without anything to repair
    two = add('Without Fault 2', 'EPUB',
              make_broken_epub(os.path.join(tmp, 'sound2.epub'), 'textcover'))
    src = make_broken_epub(os.path.join(tmp, 'sound3.epub'), 'texttitle')
    three = add('Without Fault 3', 'EPUB', src)
    text = os.path.join(tmp, 'sound.txt')
    with open(text, 'w', encoding='utf-8') as f:
        f.write('Chapter One\n\nJust enough text to convert.\n')
    faulty = add('With A Fault', 'EPUB',
                 make_broken_epub(os.path.join(tmp, 'faulty.epub'), 'badimg'))
    pristine = content(three)
    off = {'polish_enabled': False, 'polish_ops': {}, 'beautify': False, 'fix_covers': False,
           'target_epub_version': '3', 'check_book': False}
    polish = {'polish_enabled': True, 'polish_ops': {'jacket': True}}
    saved = {k: prefs.get(k) for k in off}
    real_question = _gui2.question_dialog
    _gui2.question_dialog = lambda *a, **k: False              # the offer to filter
    try:
        for what, book_id, options, worth, stage in (
                ('an upgrade alone is not saved', two, {}, False, None),
                ('what polish changed is', three, polish, True, 'polishing'),
                ('but not again if it finds nothing more', three, polish, False, None),
                ('what beautify changed is', three, {'beautify': True}, True, 'beautifying'),
                ('but not again either', three, {'beautify': True}, False, None),
                ('nor if each of the two only undoes what the other does', three,
                 dict(polish, beautify=True), False, None),
                ('a fault that Check book finds is no reason if it is left', faulty, {}, False, None),
                ('what is corrected is saved', faulty, {'check_book': True}, True, 'the Check book'),
                ('but not again', faulty, {'check_book': True}, False, None)):
            for k, v in dict(off, **options).items():
                prefs[k] = v
            before = content(book_id)
            summary, details = run(act._epub_jobs([book_id])[0])
            check('save', (content(book_id) != before) == worth, what)
            check('save', ('Books changed: 1' in summary) == worth
                  and (not worth or 'rewritten by ' + stage in details),
                  'and the summary knows: %r' % (summary.splitlines()[1:2] + details.splitlines()))
            if worth and options.get('check_book'):
                check('save', 'Check book errors corrected: 1' in summary
                      and 'Check book errors left as they are: 1' in summary
                      and 'Check book, corrected: ' in details
                      and 'Check book, left as it is: ' in details,
                      'as well as what Check book found:\n%s\n%s' % (summary, details))
        check('save', content(three, 'ORIGINAL_EPUB') == pristine,
              'the first of them kept the original')

        # --- without that, nothing is replaced ------------------------------------------
        def no_space(*args):
            raise OSError(28, 'No space left on device')

        full = add('Full Disk', 'EPUB', make_broken_epub(os.path.join(tmp, 'full.epub')))
        before, real = content(full), db.save_original_format
        db.save_original_format = no_space
        try:
            summary, details = run(act._epub_jobs([full])[0])
        finally:
            db.save_original_format = real
        check('save', content(full) == before and 'No space left' in summary,
              'a book whose original cannot be kept is left as it is:\n%s' % summary)

        for k, v in off.items():
            prefs[k] = v
        converted = add('Converted', 'TXT', text)
        summary, details = run(act._convert_jobs([converted]))
        check('save', content(converted) and 'Books changed: 1' in summary,
              'a conversion is saved even if there was nothing to repair:\n%s' % summary)

        # --- and a dry run says what would have been saved ------------------------------
        prefs['beautify'] = act.dry_run = True
        dry = add('Dry', 'EPUB', src)
        summary, details = run(act._epub_jobs([dry])[0])
        check('save', content(dry) == pristine and '1 of 1 book(s) would have changed' in summary,
              'a dry run counts such a book, and saves none:\n%s' % summary)
        check('save', legacy_db.data.marked_ids.get(dry) == act.MARK_LABEL, 'and pins it')
    finally:
        _gui2.question_dialog = real_question
        for k, v in saved.items():
            prefs[k] = v


def check_book_jacket(legacy_db, tmp):
    """A book jacket shows what the library has about the book, not what is stored in the file."""
    print('\n=== book jacket ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.ebooks.metadata.meta import get_metadata
    from calibre.ptempfile import base_dir
    from calibre_plugins.epub_layout_fix import ui
    from calibre_plugins.epub_layout_fix.config import prefs

    db = legacy_db.new_api
    act = ui.FixLayoutQuickGui(FakeGui(legacy_db), None)
    act.gui = FakeGui(legacy_db)
    mi = Metadata('Library Title', ['First Author', 'Second Author'])
    mi.series, mi.series_index, mi.tags = 'Library Series', 2, ['library tag']
    mi.comments = '<p>Library comments</p>'
    known = ('Library Title', 'First Author', 'Second Author', 'Library Series', 'library tag',
             'Library comments')
    book = db.add_books([(mi, {'EPUB': make_broken_epub(os.path.join(tmp, 'jacket.epub'), 'cover')})],
                        add_duplicates=True)[0][0]

    def run(**ops):
        """-> the summary, the jacket, the title in the file, and its pictures"""
        prefs['polish_ops'] = ops
        shown = run_batch(act, act._epub_jobs([book])[0])
        path = db.format_abspath(book, 'EPUB')
        with zipfile.ZipFile(path) as z:
            files = {n: z.read(n) for n in z.namelist()}
        with open(path, 'rb') as f:
            title = get_metadata(f, 'epub').title
        jacket = ''.join(files[n].decode('utf-8') for n in files if n.endswith('jacket.xhtml'))
        return shown[0], jacket, title, {n: d for n, d in files.items() if n.endswith('.png')}

    saved = {k: prefs.get(k) for k in ('polish_enabled', 'polish_ops')}
    prefs['polish_enabled'] = True
    try:
        _summary, _jacket, title, pictures = run(smarten_punctuation=True)
        check('jacket', title == 'Fixture', 'without one, the metadata in the file stay: %r' % title)

        summary, jacket, title, now = run(jacket=True)
        check('jacket', [w for w in known if w not in jacket] == [],
              'it has all that the library has, but %s' % [w for w in known if w not in jacket])
        check('jacket', title == 'Library Title' and 'Books changed: 1' in summary,
              'and so has the file: %r' % title)
        check('jacket', pictures and now == pictures, 'the cover stays as it was')

        summary, _jacket, _title, _now = run(jacket=True)
        check('jacket', 'Books changed: 0' in summary, 'a second run saves nothing:\n%s' % summary)

        db.set_field('title', {book: 'Newer Title'})
        summary, jacket, title, _now = run(jacket=True)
        check('jacket', 'Newer Title' in jacket and 'Library Title' not in jacket
              and title == 'Newer Title' and 'Books changed: 1' in summary,
              'until the library has something new: %r' % title)
        left = [f for f in os.listdir(base_dir()) if f.endswith('.opf')]
        check('jacket', not left, 'the metadata for it leave no file behind: %s' % left)
    finally:
        for k, v in saved.items():
            prefs[k] = v


def check_unreadable_formats(legacy_db, tmp):
    """A book is converted from what calibre can read, and a book without that is no job."""
    print('\n=== formats calibre cannot read ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import dialog, ui
    from qt.core import QWidget

    act = ui.ConvertAndFixGui(FakeGui(legacy_db), None)
    act.gui = act.parent()
    files = {fmt: os.path.join(tmp, 'formats.' + fmt.lower()) for fmt in ('M4B', 'TXT')}
    for path in files.values():
        with open(path, 'w', encoding='utf-8') as f:
            f.write('Chapter One\n\nJust enough text to convert.\n')
    audio, both = [legacy_db.new_api.add_books(
        [(Metadata('Formats', ['X']), formats)], add_duplicates=True)[0][0]
        for formats in ({'M4B': files['M4B']}, files)]

    specs = act._convert_jobs([audio, both])
    check('formats', [(s['book_id'], s['convert_from'][-4:]) for s in specs] == [(both, '.txt')],
          'an audiobook is not converted, and not taken if there is a text: %s'
          % [s['convert_from'][-4:] for s in specs])
    for spec in specs:
        act._discard(spec)

    parent, shown = QWidget(), []
    real_dialog, real_error = dialog.make_convert_dialog, ui.error_dialog
    dialog.make_convert_dialog = lambda _gui, *args: real_dialog(parent, *args)
    ui.error_dialog = lambda *a, **k: shown.append(a[1])
    act.selected_book_ids = lambda: [audio]
    try:
        act.run()
    finally:
        dialog.make_convert_dialog, ui.error_dialog = real_dialog, real_error
    check('formats', shown == ['Nothing to convert'], 'the button says what is wrong: %s' % shown)

    class Accepted(object):
        recommendations = ()

        def exec(self):
            return True

    started, real_dialog = {}, dialog.make_bulk_convert_dialog
    dialog.make_bulk_convert_dialog = lambda *args: Accepted()
    act._start = lambda specs, _description, **kw: started.update(kw, specs=specs)
    act.selected_book_ids = lambda: [audio, both]
    try:
        act.run()
    finally:
        dialog.make_bulk_convert_dialog = real_dialog
    check('formats', len(started['specs']) == 1 and started.get('skipped') == 1,
          'of two books it converts one and counts the other as skipped: %s' % started)
    for spec in started['specs']:
        act._discard(spec)


def check_conversion_source(legacy_db, tmp):
    """The format calibre would take, and its original if the book has been changed."""
    print('\n=== what a book is converted from ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.utils.config import prefs
    from calibre_plugins.epub_layout_fix import jobs, ui

    order = [f for f in prefs['input_format_order'] if f in ('LIT', 'HTML', 'ODT', 'RTF', 'TXT')]
    for wanted in (order, order[::-1]):
        calibres, prefs['input_format_order'] = prefs['input_format_order'], wanted
        try:
            picked = [jobs.pick_source(set(wanted[i:])) for i in range(len(wanted))]
        finally:
            prefs['input_format_order'] = calibres
        check('source', len(order) == 5 and picked == wanted,
              'formats the plugin has no opinion on go by the order set in calibre: %s' % picked)

    act = ui.ConvertAndFixGui(FakeGui(legacy_db), None)
    act.gui = act.parent()
    db = legacy_db.new_api
    texts = [os.path.join(tmp, name + '.txt') for name in ('original', 'changed')]
    for path in texts:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(os.path.basename(path))
    for fmt, original, changed in (
            ('EPUB', make_broken_epub(os.path.join(tmp, 'original.epub')),
             make_broken_epub(os.path.join(tmp, 'changed.epub'), 'textcover')),
            ('TXT', texts[0], texts[1])):
        book_id = db.add_books([(Metadata('Changed', ['X']), {fmt: original})],
                               add_duplicates=True)[0][0]
        db.save_original_format(book_id, fmt)
        db.add_format(book_id, fmt, changed)
        spec = act._convert_jobs([book_id])[0]
        with open(spec['convert_from'], 'rb') as f, open(original, 'rb') as g:
            check('source', f.read() == g.read()
                  and spec['convert_from'].endswith('.' + fmt.lower()),
                  'a changed %s is converted from its original' % fmt)
        act._discard(spec)


def check_books_without_epub(legacy_db, tmp):
    """There is nothing to repair in a book without an EPUB, but whoever selected it is told."""
    print('\n=== books without an EPUB ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import ui

    gui = FakeGui(legacy_db)
    text = os.path.join(tmp, 'without.txt')
    with open(text, 'w', encoding='utf-8') as f:
        f.write('Just a text.\n')
    epub = make_broken_epub(os.path.join(tmp, 'with.epub'))
    without, with_one = [legacy_db.new_api.add_books(
        [(Metadata('Without', ['X']), formats)], add_duplicates=True)[0][0]
        for formats in ({'TXT': text}, {'EPUB': epub})]

    shown, real_error = [], ui.error_dialog
    ui.error_dialog = lambda *a, **k: shown.append(a[1])
    try:
        for cls, name in ((ui.FixLayoutQuickGui, 'run'), (ui.FixLayoutGui, 'run_quick'),
                          (ui.FixLayoutGui, 'run_dry'), (ui.ReportGui, 'run')):
            act = cls(gui, None)
            act.gui, started = gui, {}
            act._start = lambda specs, _description, **kw: started.update(kw, specs=specs)
            what = '%s.%s' % (cls.__name__, name)
            del shown[:]
            act.selected_book_ids = lambda: [without]
            getattr(act, name)()
            check('noepub', shown == ['No EPUB'] and not started,
                  '%s says that there is nothing to do: %s' % (what, shown))
            act.selected_book_ids = lambda: [without, with_one]
            getattr(act, name)()
            check('noepub', len(started['specs']) == 1 and started.get('skipped') == 1,
                  '%s counts a book it skips: %s' % (what, started.get('skipped')))
            for spec in started['specs']:
                act._discard(spec)
    finally:
        ui.error_dialog = real_error

    act = ui.FixLayoutQuickGui(gui, None)
    act.gui = gui
    shown = run_batch(act, act._epub_jobs([with_one])[0], skipped=1)
    check('noepub', shown and 'Books processed: 1' in shown[0] and 'Skipped' in shown[0],
          'and the summary has it:\n%s' % '\n'.join(shown))


def check_conversion_metadata(legacy_db, tmp):
    """A converted book says what the library says, and that includes a field left empty there."""
    print('\n=== metadata of a converted book ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.ebooks.metadata.meta import get_metadata, set_metadata
    from calibre_plugins.epub_layout_fix import jobs, ui

    act = ui.ConvertAndFixGui(FakeGui(legacy_db), None)
    act.gui = act.parent()
    src = make_broken_epub(os.path.join(tmp, 'metadata.epub'))
    of_file = Metadata('Of the File', ['X'])
    of_file.publisher, of_file.tags, of_file.series = 'Old House', ['old'], 'Old Series'
    with open(src, 'r+b') as f:
        set_metadata(f, of_file, 'epub')

    def said(path):
        with open(path, 'rb') as f:
            mi = get_metadata(f, 'epub')
        return mi.title, mi.publisher, mi.tags, mi.series

    of_library = Metadata('Of the Library', ['X'])
    of_library.tags = ['new']
    book_id = legacy_db.new_api.add_books([(of_library, {'EPUB': src})],
                                          add_duplicates=True)[0][0]
    spec = act._convert_jobs([book_id])[0]
    jobs.run_single(spec)
    check('metadata', said(spec['path']) == ('Of the Library', None, ['new'], None),
          'what the library does not have does not come from the file: %r' % (said(spec['path']),))
    act._discard(spec)

    out = os.path.join(tmp, 'metadata-out.epub')
    jobs.convert_to_epub(src, out)
    check('metadata', said(out) == ('Of the File', 'Old House', ['old'], 'Old Series'),
          'without a library the book keeps its own: %r' % (said(out),))


def check_conversion_options(legacy_db, tmp):
    """What the plugin forces wins, whatever the conversion window says."""
    print('\n=== options of a conversion ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import fixer, jobs
    from calibre_plugins.epub_layout_fix.dialog import make_convert_dialog
    from qt.core import QWidget

    src = make_broken_epub(os.path.join(tmp, 'options.epub'), 'imgcover')
    out = os.path.join(tmp, 'options-out.epub')
    book_id = legacy_db.new_api.add_books([(Metadata('Options', ['X']), {'EPUB': src})],
                                          add_duplicates=True)[0][0]
    parent = QWidget()
    d = make_convert_dialog(parent, legacy_db, book_id)
    d.accept()
    window = {name: value for name, value, _level in d.recommendations}
    target = '3' if window['epub_version'] == '2' else '2'
    jobs.convert_to_epub(src, out, d.recommendations, target_version=target)
    version = fixer.epub_version(out)
    check('options', version[0] == target, 'the window for one book says EPUB %s, the plugin %s: %s'
          % (window['epub_version'], target, version))
    with zipfile.ZipFile(out) as z:
        cover = z.read('titlepage.xhtml').decode('utf-8')
    check('options', not window['preserve_cover_aspect_ratio'] and '"none"' not in cover
          and 'xMidYMid meet' in cover, 'and calibre does not stretch the cover')


def check_automatic_conversion(legacy_db, tmp):
    """Nobody sees a window for these, so they go by Preferences > Conversion, and by what was set
    for the book before."""
    print('\n=== options of an automatic conversion ===')
    from calibre.ebooks.conversion.config import (GuiRecommendations, load_defaults,
                                                  save_defaults, save_specifics)
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import jobs, ui
    from calibre_plugins.epub_layout_fix.config import prefs

    act = ui.FixLayoutGui(FakeGui(legacy_db), None)
    act.gui, specs = act.parent(), []
    act._start = lambda jobs, *a, **k: specs.extend(jobs)
    src = os.path.join(tmp, 'automatic.txt')
    with open(src, 'w', encoding='utf-8') as f:
        f.write('Just **enough** text to convert.\n')
    ids = [legacy_db.new_api.add_books([(Metadata('Automatic', ['X']), {'TXT': src})],
                                       add_duplicates=True)[0][0] for _i in range(2)]
    save_specifics(legacy_db, ids[1], GuiRecommendations({'margin_top': 17.0}))

    preferences = {'page_setup': {'margin_top': 42.0},
                   'look_and_feel': {'extra_css': 'p { top: 3px }'},
                   'txt_input': {'formatting_type': 'markdown'}}
    before = {group: load_defaults(group) for group in preferences}
    converting = prefs.get('auto_convert_formats')
    try:
        prefs['auto_convert_formats'] = True
        for group, values in preferences.items():
            save_defaults(group, GuiRecommendations(values))
        act.run_automatic(ids)
        check('automatic', len(specs) == 2, 'both books are converted')
        for spec, margin, what in zip(specs, ('42pt', '17pt'),
                                      ('the preferences', 'the settings saved for the book')):
            result = jobs.run_single(spec)
            with zipfile.ZipFile(spec['path']) as z:
                made = '\n'.join(z.read(n).decode('utf-8') for n in z.namelist()
                                 if n.endswith(('.css', '.html')))
            check('automatic', 'margin-top: %s' % margin in made,
                  'the margin comes from %s (%s)' % (what, result['error'] or margin))
            check('automatic', 'top: 3px' in made, 'and the extra CSS from the preferences')
            check('automatic', '<strong' in made, 'as does how to read a text file')
            act._discard(spec)
    finally:
        prefs['auto_convert_formats'] = converting
        for group, values in before.items():
            save_defaults(group, values)


def check_dry_run(legacy_db, tmp):
    """A dry run runs the whole pipeline and leaves the library untouched.

    The distinction that matters: the work really happens, and really is verified, on the
    temporary copy. Only the write-back is skipped. So a dry run tells you what a real run would
    produce, which analysing the existing EPUB cannot.
    """
    print('\n=== dry run ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import jobs, ui

    db = legacy_db.new_api
    gui = FakeGui(legacy_db)
    act = ui.FixLayoutQuickGui(gui, None)
    act.gui = gui
    act._report = lambda results, silent=False: None

    book_id = db.add_books([(Metadata('Dry Run Book', ['Nobody']),
                             {'EPUB': make_broken_epub(os.path.join(tmp, 'dry.epub'))})],
                           add_duplicates=True)[0][0]
    before = os.path.getsize(os.path.join(tmp, 'dry-before.epub')) if False else None
    out = os.path.join(tmp, 'dry-before.epub')
    db.copy_format_to(book_id, 'EPUB', out)
    with zipfile.ZipFile(out) as z:
        original = z.read('p1.xhtml').decode()
    check('dry', '<svg' not in original, 'the library copy starts unfixed')

    act.dry_run = True
    specs, _missing = act._epub_jobs([book_id])
    check('dry', specs and specs[0].get('dry_run') is True,
          'the flag reaches the job spec')

    result = jobs.run_single(specs[0])
    check('dry', not result['error'] and result['changed'],
          'the pipeline really ran: %s' % (result['error'] or 'changed'))
    check('dry', result['image_pages'] >= 1, 'and really did the work (%d image page(s))'
          % result['image_pages'])
    check('dry', result['dry_run'] is True, 'the result is marked as a dry run')

    act._commit_results([result])
    fmts = {f.upper() for f in db.formats(book_id)}
    check('dry', 'ORIGINAL_EPUB' not in fmts, 'no backup was made (%s)' % sorted(fmts))
    check('dry', not os.path.exists(specs[0]['path']), 'the temporary copy was cleaned up')

    after = os.path.join(tmp, 'dry-after.epub')
    db.copy_format_to(book_id, 'EPUB', after)
    with zipfile.ZipFile(after) as z:
        still = z.read('p1.xhtml').decode()
    check('dry', still == original, 'the library copy is byte-identical afterwards')
    check('dry', not gui.library_view.model().refreshed,
          'nothing was refreshed, because nothing changed')

    # and with the flag off, the same book does get written
    act.dry_run = False
    specs, _missing = act._epub_jobs([book_id])
    check('dry', specs[0].get('dry_run') is False, 'the flag is off again')
    result = jobs.run_single(specs[0])
    act._commit_results([result])
    check('dry', 'ORIGINAL_EPUB' in {f.upper() for f in db.formats(book_id)},
          'a real run does write, so the dry run was the only thing holding it back')

    # --- calibre's list of jobs keeps the two apart as well, also after a while ----------
    del act._report
    for dry_run, cancel, said in ((True, (), 'Dry run - discarded'), (True, (0,), 'Stopped'),
                                  (False, (), 'Finished')):
        act.dry_run = dry_run
        run_batch(act, act._epub_jobs([book_id])[0], cancel)
        status = act.gui.job_manager.jobs[0].status_text
        check('dry', status == said, 'the job is listed as %r' % status)


def check_report_action(legacy_db, tmp):
    """Drive the report action the way the toolbar does, not just its widgets.

    The widget smoke test cannot catch a signature mismatch between an action and the shared
    job plumbing, because it never calls run(). This does.
    """
    print('\n=== report action, end to end ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import ui

    db = legacy_db.new_api
    gui = FakeGui(legacy_db)
    act = ui.ReportGui(gui, None)
    act.gui = gui

    book_id = db.add_books([(Metadata('Report Me', ['X']),
                             {'EPUB': make_broken_epub(os.path.join(tmp, 'rep.epub'))})],
                           add_duplicates=True)[0][0]

    # every call the action makes must accept the arguments it passes
    import inspect
    start = inspect.signature(ui._BaseGui._start).parameters
    check('report', 'worker' in start and 'kind' in start,
          '_start accepts the worker and kind the report action passes: %s' % list(start))
    base_report = inspect.signature(ui._BaseGui._report).parameters
    check('report', 'kind' in base_report,
          '_BaseGui._report accepts kind, which ReportGui._report forwards: %s'
          % list(base_report))

    specs, missing = act._epub_jobs([book_id])
    check('report', specs and not missing, 'a spec was built for the book')

    from calibre_plugins.epub_layout_fix.jobs import run_report
    result = run_report(specs[0])
    check('report', not result['error'], 'the report worker ran: %s' % (result['error'] or 'ok'))
    check('report', result['changed'] is True, 'it says the book would change')
    check('report', result['ledger'], 'and it produced a ledger (%d rows)' % len(result['ledger']))

    class Manager(object):
        def run_threaded_job(self, job):
            shown['job'] = job.description

    shown, gui.job_manager = {}, Manager()
    act._start([dict(specs[0], dry_run=True)], '', worker=run_report, kind='report')
    check('report', shown['job'] == 'Examine book 1 of 1 (Report Me)',
          'it is not called a dry run if that setting is on: %s' % shown['job'])

    before = os.path.getsize(os.path.join(tmp, 'rep.epub'))
    act._commit_results([result])
    check('report', 'ORIGINAL_EPUB' not in {f.upper() for f in db.formats(book_id)},
          'a report writes nothing back')

    # and the whole reporting path, including the flagging, without opening a window
    shown = {}
    act._report = lambda results, silent=False, kind='fix': shown.update(
        {'kind': kind, 'flagged': act._flag_books(
            [r['book_id'] for r in results if r.get('changed')])})
    act._report([result], kind='report')
    check('report', shown.get('kind') == 'report', 'the batch kind reaches the reporter')
    check('report', shown.get('flagged') == 1, 'the book that needs work got flagged')
    marks = dict(legacy_db.data.marked_ids)
    check('report', marks.get(book_id) == act.MARK_LABEL,
          'and carries the pin: %r' % marks.get(book_id))


def check_flagging(legacy_db, tmp):
    """Books that still need work get calibre's marked pin; fixing one takes it off again."""
    print('\n=== flagging books that need work ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import ui

    db = legacy_db.new_api
    gui = FakeGui(legacy_db)
    act = ui.FixLayoutQuickGui(gui, None)
    act.gui = gui

    a = db.add_books([(Metadata('Flag A', ['X']),
                       {'EPUB': make_broken_epub(os.path.join(tmp, 'fa.epub'))})],
                     add_duplicates=True)[0][0]
    b = db.add_books([(Metadata('Flag B', ['X']),
                       {'EPUB': make_broken_epub(os.path.join(tmp, 'fb.epub'))})],
                     add_duplicates=True)[0][0]
    c = db.add_books([(Metadata('Flag C', ['X']),
                       {'EPUB': make_broken_epub(os.path.join(tmp, 'fc.epub'))})],
                     add_duplicates=True)[0][0]

    # something else already marked a book: that mark must survive untouched
    legacy_db.data.set_marked_ids({b: 'someone-elses-mark'})

    n = act._flag_books([a])
    marks = dict(legacy_db.data.marked_ids)
    check('flag', n == 1 and marks.get(a) == act.MARK_LABEL,
          'the book that needs work is marked %r' % marks.get(a))
    check('flag', marks.get(b) == 'someone-elses-mark',
          "another plugin's mark is left alone: %r" % marks.get(b))

    # a second report must not accumulate stale pins
    n = act._flag_books([b, c])
    marks = dict(legacy_db.data.marked_ids)
    check('flag', act.MARK_LABEL not in [marks.get(a)],
          'a book that no longer needs work loses our pin (%r)' % marks.get(a))
    check('flag', marks.get(c) == act.MARK_LABEL, 'and the newly failing one gains it')
    # calibre has room for one mark per book
    check('flag', n == 1 and marks.get(b) == 'someone-elses-mark',
          "a book with another mark keeps that, and does not count as pinned: %d, %r"
          % (n, marks.get(b)))

    # fixing a book clears it
    act._unflag_books([b, c])
    marks = dict(legacy_db.data.marked_ids)
    check('flag', marks.get(c) != act.MARK_LABEL and marks.get(b) == 'someone-elses-mark',
          'a real run takes our pin off, and only ours: %r' % marks)

    # --- the user learns why there are fewer pins than books --------------------------
    from calibre_plugins.epub_layout_fix import report_dialog
    from qt.core import QLabel
    broken = [{'book_id': i, 'title': 'T', 'name': 't.epub', 'changed': True} for i in (a, b, c)]
    said, asked = [], []

    class Quiet(report_dialog.ReportDialog):
        def __init__(self, _parent, *args, **kw):
            super().__init__(None, *args, **kw)
            said.append(self.findChild(QLabel).text())

        def exec(self):
            pass

    report = ui.ReportGui(gui, None)
    report.gui = gui
    report._offer_filter = act._offer_filter = asked.append
    real_dialog, report_dialog.ReportDialog = report_dialog.ReportDialog, Quiet
    try:
        for marked, cancelled in ({}, 2), ({b: 'someone-elses-mark'}, 0):
            legacy_db.data.set_marked_ids(marked)
            report._report(broken, kind='report', cancelled=cancelled, skipped=4)
            said.append(summary_of(act, [dict(r, dry_run=True) for r in broken])[0])
    finally:
        report_dialog.ReportDialog = real_dialog
        del act._offer_filter
    check('flag', asked == [3, 3, 2, 2], 'report and dry run offer to list what is pinned: %s'
          % asked)
    check('flag', ['another mark' in s for s in said] == [False, False, True, True],
          'and tell about a book that is not:\n%s' % '\n'.join(said[2:]))
    check('flag', 'suitable format: 4' in said[0], 'the report counts skipped books as well')
    check('flag', 'Cancelled: 2' in said[0] and 'Cancelled' not in said[2],
          'and cancelled ones, if there are any:\n%s\n%s' % (said[0], said[2]))

    check('flag', act.MARK_LABEL == 'needs-fix',
          'the label is searchable as marked:needs-fix')

    # --- and the wiring, not just the helper -------------------------------------------
    # Calling _flag_books directly proves nothing about whether _report ever calls it. It did
    # not, for a while, and every direct test still passed.
    legacy_db.data.set_marked_ids({})
    shown = []
    import calibre.gui2 as _gui2
    real_info = ui.info_dialog
    real_question = _gui2.question_dialog
    ui.info_dialog = lambda *a, **k: shown.append(a)
    _gui2.question_dialog = lambda *a, **k: False        # never filter behind the run's back
    try:
        act._report([{'book_id': a, 'title': 'A', 'name': 'a.epub', 'changed': True,
                      'dry_run': True, 'details': [], 'problems': [], 'ledger': []}])
    finally:
        ui.info_dialog = real_info
        _gui2.question_dialog = real_question
    check('flag', dict(legacy_db.data.marked_ids).get(a) == act.MARK_LABEL,
          'a dry run through _report pins the book: %r'
          % dict(legacy_db.data.marked_ids).get(a))
    check('flag', shown and 'Dry run' in str(shown[0][1]),
          'and the summary is titled as a dry run: %r' % (shown[0][1] if shown else None))
    check('flag', gui.search.current_text == '',
          'declining the offer leaves the view unfiltered: %r' % gui.search.current_text)

    # a real run through _report takes it off again
    shown = []
    ui.info_dialog = lambda *a, **k: shown.append(a)
    try:
        act._report([{'book_id': a, 'title': 'A', 'name': 'a.epub', 'changed': True,
                      'details': [], 'problems': [], 'ledger': []}])
    finally:
        ui.info_dialog = real_info
    check('flag', dict(legacy_db.data.marked_ids).get(a) != act.MARK_LABEL,
          'a real run through _report unpins it: %r'
          % dict(legacy_db.data.marked_ids).get(a))

    # --- the pin has to be repainted, not just recorded --------------------------------
    # It is drawn by BooksModel.headerData for the vertical header, which refresh_ids does not
    # invalidate. Setting the ids without that leaves the margin showing whatever it drew last.
    model = gui.library_view.model()
    model.headerDataChanged.emitted = []
    gui.library_view.verticalHeader().viewport().updates = 0
    act._flag_books([a])
    check('flag', model.headerDataChanged.emitted,
          'headerDataChanged is emitted so the margin redraws: %r'
          % model.headerDataChanged.emitted)
    from qt.core import Qt
    orient = model.headerDataChanged.emitted[0][0]
    check('flag', orient == Qt.Orientation.Vertical,
          'for the vertical header, which is where the pin lives: %r' % orient)
    check('flag', gui.library_view.verticalHeader().viewport().updates >= 1,
          'and the header viewport is told to update')

    # --- the icon itself ---------------------------------------------------------------
    # The pin is only red because the model's icon cache is seeded before the marks are set,
    # and that cache holds (colour, QIcon) pairs. A bare icon there is not a cosmetic slip:
    # marked_text_icon_for raises, headerData dies, and no row gets a pin at all.
    entry = model.marked_text_icons.get(act.MARK_LABEL)
    check('flag', isinstance(entry, tuple) and len(entry) == 2,
          'the icon cache is seeded with a (colour, icon) pair: %r' % (entry,))
    check('flag', entry and entry[0] == 'red', 'and the colour is red: %r' % (entry and entry[0],))
    icon = model.marked_text_icon_for(act.MARK_LABEL)
    check('flag', icon is not None and not icon.isNull(),
          'which yields a real icon the way BooksModel reads it')

    # --- filtering is offered, never imposed -------------------------------------------
    # The pin is a few pixels in the margin, so narrowing the view to the flagged books is a
    # genuine help - but it changes what the user is looking at, so it is asked for first.
    gui.search.history = []
    act._flag_books([a])
    check('flag', gui.search.current_text == '',
          'flagging on its own does not touch the search box: %r' % gui.search.current_text)

    asked = []
    import calibre.gui2 as _g2
    real_g2 = _g2.question_dialog
    _g2.question_dialog = lambda *a, **k: (asked.append(k.get('skip_dialog_name')), False)[1]
    try:
        filtered = act._offer_filter(1)
    finally:
        _g2.question_dialog = real_g2
    check('flag', asked, 'the user is asked before the view is filtered')
    check('flag', asked and asked[0] == 'epub_layout_fix_filter_marked',
          'and the answer is remembered under a stable name: %r' % (asked[0] if asked else None))
    check('flag', filtered is False and gui.search.current_text == '',
          'declining leaves the library exactly as it was: %r' % gui.search.current_text)

    _g2.question_dialog = lambda *a, **k: True
    try:
        filtered = act._offer_filter(1)
    finally:
        _g2.question_dialog = real_g2
    check('flag', filtered and gui.search.current_text == 'marked:%s' % act.MARK_LABEL,
          'accepting filters the view: %r' % gui.search.current_text)

    # nothing flagged means nothing to ask about
    asked = []
    _g2.question_dialog = lambda *a, **k: (asked.append(1), True)[1]
    try:
        act._offer_filter(0)
    finally:
        _g2.question_dialog = real_g2
    check('flag', not asked, 'and with nothing flagged the question is not asked at all')

    # clearing the last pin must not leave the user on an empty list
    act._unflag_books([a])
    check('flag', gui.search.current_text == '',
          'unpinning the last book drops the filter again: %r' % gui.search.current_text)

    # a filter the user typed themselves is never cleared behind their back
    gui.search.set_search_string('author:Nobody')
    act._unflag_books([a])
    check('flag', gui.search.current_text == 'author:Nobody',
          "a search the user typed is left alone: %r" % gui.search.current_text)


def summary_of(act, results):
    """What the user is told after an automatic run, which only shows the summary if there is
    something to tell. -> ``(text, details)``, both empty if it stays closed"""
    from calibre_plugins.epub_layout_fix import ui
    shown, real = [], ui.info_dialog
    ui.info_dialog = lambda *a, **k: shown.append((a[2], k.get('det_msg') or ''))
    try:
        act._report(results, silent=True)
    finally:
        ui.info_dialog = real
    return shown[0] if shown else ('', '')


def check_refused_book(legacy_db, tmp):
    """A book whose repaired copy fails the check has failed, and the summary has to say so."""
    print('\n=== a refused book ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import fixer, jobs, ui

    db = legacy_db.new_api
    gui = FakeGui(legacy_db)
    act = ui.FixLayoutQuickGui(gui, None)
    act.gui = gui
    book_id = db.add_books([(Metadata('Refused Book', ['X']),
                             {'EPUB': make_broken_epub(os.path.join(tmp, 'ref.epub'))})],
                           add_duplicates=True)[0][0]

    specs, _missing = act._epub_jobs([book_id])
    real = fixer.verify_epub
    fixer.verify_epub = lambda *a: ['not well-formed XML: p1.xhtml']
    try:
        result = jobs.run_single(specs[0])
    finally:
        fixer.verify_epub = real
    act._commit_results([result])

    text, details = summary_of(act, [result])
    check('refused', text and not gui.status_bar.messages,
          'the summary is shown, not "nothing to do": %r' % gui.status_bar.messages)
    check('refused', 'Failed: 1' in text and 'Refused Book: ' in text,
          'the book is listed as failed:\n%s' % text)
    check('refused', 'Full-page images rewritten: 0' in text, 'its repairs do not count as done')
    check('refused', '!! not well-formed XML: p1.xhtml' in details,
          'the details say what was wrong with the copy: %r' % details)
    check('refused', 'ORIGINAL_EPUB' not in {f.upper() for f in db.formats(book_id)},
          'nothing was written to the library')


def check_failed_stage(legacy_db, tmp):
    """A stage that does not work costs the book that stage, and the summary has to name it."""
    print('\n=== a stage that fails ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import jobs, ui

    db = legacy_db.new_api
    gui = FakeGui(legacy_db)
    act = ui.FixLayoutQuickGui(gui, None)
    act.gui = gui

    # calibre cannot open a book without its container.xml, the layout fix can
    broken = os.path.join(tmp, 'nocontainer.epub')
    with zipfile.ZipFile(make_broken_epub(os.path.join(tmp, 'whole.epub'))) as zin:
        with zipfile.ZipFile(broken, 'w') as zout:
            for info in zin.infolist():
                if info.filename != 'META-INF/container.xml':
                    zout.writestr(info, zin.read(info))
    book_id = db.add_books([(Metadata('No Container', ['X']), {'EPUB': broken})],
                           add_duplicates=True)[0][0]

    def run():
        spec = act._epub_jobs([book_id])[0][0]
        result = jobs.run_single(dict(spec, polish_ops={'smarten_punctuation': True}))
        act._commit_results([result])
        return result, summary_of(act, [result])[0]

    result, text = run()
    check('stage', result['changed'] and not result['error'],
          'the layout is repaired all the same: %s' % (result['error'] or result['details']))
    check('stage', 'Stages that failed: 2' in text and 'No Container: polishing failed: ' in text
          and 'No Container: the Check book corrections failed: ' in text,
          'the summary names the stages:\n%s' % text)
    result, text = run()
    check('stage', not result['changed'] and 'polishing failed' in text,
          'and does so when there was nothing to repair:\n%s' % text)


def wait_for(ready, seconds):
    """Let calibre work until something is the case, but not for ever."""
    from qt.core import QApplication
    deadline = time.time() + seconds
    while not ready() and time.time() < deadline:
        QApplication.processEvents()
        time.sleep(0.02)


def run_batch(act, specs, cancel=(), worker=None, **start):
    """Hand jobs to calibre's own job manager, and cancel some of them while the first is running.

    -> the text of every summary that was shown
    """
    from calibre.gui2.jobs import JobManager
    from calibre_plugins.epub_layout_fix import jobs, ui

    act.gui.job_manager = manager = JobManager()
    cancelled = threading.Event()

    def wait_and_work(spec, **kw):
        cancelled.wait(30)
        return (worker or jobs.run_single)(spec, **kw)

    shown, real = [], ui.info_dialog
    ui.info_dialog = lambda *a, **k: shown.append(a[2])
    try:
        act._start(specs, 'A batch', worker=wait_and_work, **start)
        wait_for(lambda: len(manager.jobs) == len(specs)
                 and any(j.start_time for j in manager.jobs), 10)
        queued = sorted(manager.jobs, key=lambda j: j.id)
        for i in cancel:
            manager.kill_job(queued[i], None)
        cancelled.set()
        wait_for(lambda: shown, 120 if len(cancel) < len(specs) else 0)
        wait_for(lambda: False, 2)                             # for one that comes too much
    finally:
        ui.info_dialog = real
        manager.timer.stop()
        manager.threaded_server.close()
        manager.server.close()
    return shown


def check_cancelling(legacy_db, tmp):
    """Cancelling a book in calibre's job list costs that book, not the summary of the others."""
    print('\n=== cancelling a job ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import ui

    db = legacy_db.new_api
    src = make_broken_epub(os.path.join(tmp, 'cancel.epub'))
    gui = FakeGui(legacy_db)
    act = ui.FixLayoutQuickGui(gui, None)
    act.gui = gui

    def cancel(*which):
        """Three books, some of them cancelled. -> the summaries, and which books were saved"""
        ids = [db.add_books([(Metadata('Cancel %d' % i, ['X']), {'EPUB': src})],
                            add_duplicates=True)[0][0] for i in range(3)]
        shown = run_batch(act, act._epub_jobs(ids)[0], cancel=which)
        return shown, ['ORIGINAL_EPUB' in (db.formats(i) or ()) for i in ids]

    shown, repaired = cancel(2)
    check('cancel', len(shown) == 1 and 'Books processed: 2' in shown[0],
          'a job cancelled while it waits does not hold the summary back:\n%s' % '\n'.join(shown))
    check('cancel', shown and 'Cancelled: 1' in shown[0], 'which says that one was cancelled')
    check('cancel', repaired == [True, True, False], 'the others are repaired: %s' % repaired)

    shown, repaired = cancel(0)
    check('cancel', len(shown) == 1 and 'Books processed: 2' in shown[0]
          and 'Cancelled: 1' in shown[0] and 'Failed' not in shown[0],
          'one cancelled while it runs is not a failed one, and counted once:\n%s'
          % '\n'.join(shown))
    check('cancel', repaired == [False, True, True], 'it is not saved: %s' % repaired)

    shown, repaired = cancel(0, 1, 2)
    check('cancel', not shown and not any(repaired),
          'with every job cancelled there is nothing to sum up: %s' % shown)


def check_closing_calibre(legacy_db, tmp):
    """calibre can be closed while a book is converted, and the conversion ends with it. It has a
    process of its own, which would go on otherwise."""
    print('\n=== closing calibre during a conversion ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.gui2.jobs import JobManager
    from calibre_plugins.epub_layout_fix import ui
    from calibre_plugins.epub_layout_fix.automation import ImportWatcher

    gui = FakeGui(legacy_db)
    gui.job_manager = manager = JobManager()
    act = ui.FixLayoutGui(gui, None)
    act.gui, act.watcher = gui, ImportWatcher(act)
    text = os.path.join(tmp, 'long.txt')
    with open(text, 'w', encoding='utf-8') as f:
        f.write('Just one of many paragraphs.\n\n' * 40000)
    book_id = legacy_db.new_api.add_books([(Metadata('Long', ['X']), {'TXT': text})],
                                          add_duplicates=True)[0][0]
    shown, real = [], ui.info_dialog
    ui.info_dialog = lambda *a, **k: shown.append(a[2])
    try:
        specs = act._convert_jobs([book_id])
        act._start(specs, 'A long conversion')
        wait_for(lambda: manager.jobs and 'TXT Input' in manager.jobs[0].log.plain_text, 30)
        job = manager.jobs[0]
        check('closing', job.duration is None, 'the conversion is running')
        act.shutting_down()
        began = time.time()
        wait_for(lambda: job.duration is not None, 30)
        check('closing', job.result and job.result['error'] == 'cancelled'
              and time.time() - began < 5, 'and stops at once: %.1fs' % (time.time() - began))
        # calibre lets waiting events through once more if it has a content server to stop
        left = lambda: [f for f in specs[0]['temp_files'] if os.path.exists(f)]
        wait_for(lambda: not left(), 10)
        check('closing', not shown and not left(),
              'without a window in the way or files left behind: %s' % (shown + left()))
    finally:
        ui.info_dialog = real
        manager.timer.stop()
        manager.threaded_server.close()
        manager.server.close()


def check_temp_files(legacy_db, tmp):
    """The files made for a job go when the job is over, whatever became of it. calibre would only
    remove them when it is closed."""
    print('\n=== temporary files ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.ptempfile import base_dir
    from calibre_plugins.epub_layout_fix import ui

    db = legacy_db.new_api
    gui = FakeGui(legacy_db)
    act = ui.ConvertAndFixGui(gui, None)
    act.gui = gui

    text = os.path.join(tmp, 'plain.txt')
    with open(text, 'w', encoding='utf-8') as f:
        f.write('Chapter One\n\nJust enough text to convert.\n')
    junk = os.path.join(tmp, 'junk.docx')
    with open(junk, 'wb') as f:
        f.write(b'not really a docx')
    ids = [db.add_books([(Metadata(title, ['X']), {fmt: path})], add_duplicates=True)[0][0]
           for title, fmt, path in (('Stopped', 'TXT', text), ('Works', 'TXT', text),
                                    ('Broken', 'DOCX', junk), ('Never started', 'TXT', text))]

    def files():
        """Without what calibre keeps there for itself: job logs, and what it counts pages in."""
        return {f for f in os.listdir(base_dir()) if f != 'threaded_job_logs' and '.pc' not in f}

    def left():
        """What is new. calibre counts the pages of new books meanwhile, so not at first sight."""
        deadline = time.time() + 10
        while files() - before and time.time() < deadline:
            time.sleep(0.2)
        return sorted(files() - before)

    before = files()
    shown = run_batch(act, act._convert_jobs(ids), cancel=(0, 3))
    check('temp', shown and 'Cancelled: 2' in shown[0] and 'Failed: 1' in shown[0]
          and 'EPUB' in (db.formats(ids[1]) or ()),
          'one converted, one failed, one cancelled running and one waiting:\n%s'
          % '\n'.join(shown))
    check('temp', not left(), 'none of them leaves a file: %s' % left())

    def crash(spec, **kw):
        raise ValueError('a bug in the worker')

    shown = run_batch(act, act._convert_jobs(ids[:1]), worker=crash)
    check('temp', shown and 'Failed: 1' in shown[0] and not left(),
          'nor does a job that crashes: %s' % left())

    # --- the button itself, for one book -----------------------------------------------
    # calibre's window writes the metadata and the cover to files of its own when it is accepted,
    # and leaves them to whoever opened it.
    from calibre_plugins.epub_layout_fix import dialog
    from qt.core import QWidget
    with zipfile.ZipFile(make_broken_epub(os.path.join(tmp, 'cover.epub'))) as z:
        db.set_cover({ids[0]: z.read('a.png')})
    parent, made, real_dialog = QWidget(), [], dialog.make_convert_dialog

    def accepted(_gui, legacy, book_id):
        d = real_dialog(parent, legacy, book_id)
        d.exec = lambda: d.accept() or True
        return d

    act.selected_book_ids = lambda: ids[:1]
    act._start = lambda specs, *a, **k: made.extend(specs)
    dialog.make_convert_dialog = accepted
    try:
        act.run()
    finally:
        dialog.make_convert_dialog = real_dialog
        del act._start
    shown = run_batch(act, made)
    check('temp', shown and 'Books changed: 1' in shown[0] and not left(),
          'nor does converting one book from its window: %s' % left())

    # --- a run that is called off before it starts -------------------------------------
    fix = ui.FixLayoutGui(gui, None)
    fix.gui = gui
    fix.selected_book_ids = lambda: [ids[1], ids[2]]           # one with an EPUB, one without

    class Accepted(object):
        def __init__(self, parent):
            pass

        def exec(self):
            return True

    real_dialog, real_question = dialog.FixOnlyDialog, ui.question_dialog
    dialog.FixOnlyDialog, ui.question_dialog = Accepted, lambda *a, **k: False
    try:
        fix.run()
    finally:
        dialog.FixOnlyDialog, ui.question_dialog = real_dialog, real_question
    check('temp', not left(), 'nor does answering no when some books have no EPUB: %s' % left())


def check_import_watcher(db, make_epub, tmp):
    """The automatic run must fire on a real import - and exactly once per book.

    Committing a repaired book calls add_format, which raises the same event that started the
    run. If the guards were wrong the plugin would process its own output forever, so the
    important assertion here is the second one: nothing fires while a book is suppressed.
    """
    print('\n=== automatic run on import ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from qt.core import QApplication, QEventLoop
    from calibre.gui2 import Application
    QApplication.instance() or Application(sys.argv[:1])

    from calibre.db.legacy import LibraryDatabase
    from calibre.db.listeners import EventType
    from calibre_plugins.epub_layout_fix.automation import ImportWatcher
    from calibre_plugins.epub_layout_fix.config import prefs

    calls = []

    class FakeAction(object):
        gui = None

        def run_automatic(self, book_ids):
            calls.append(list(book_ids))

    saved = {k: prefs.get(k) for k in ('auto_on_import', 'auto_debounce_secs')}
    prefs['auto_on_import'] = True
    prefs['auto_debounce_secs'] = 1

    watcher = ImportWatcher(FakeAction())
    watcher.attach(db)

    def pump(seconds, until=lambda: False):
        """Spin the event loop - the listener thread and the debounce timer both need it."""
        deadline = time.time() + seconds
        while time.time() < deadline and not until():
            QApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
            time.sleep(0.02)

    try:
        # --- a book arriving normally is picked up ---
        src = make_epub(os.path.join(tmp, 'imported.epub'))
        mi = Metadata('Imported Book', ['Someone'])
        new_id = db.add_books([(mi, {'EPUB': src})], add_duplicates=True)[0][0]
        pump(4)
        check('auto', calls and new_id in calls[0],
              'a newly added book reaches run_automatic (%r)' % calls)
        check('auto', len(calls) == 1, 'exactly one batch, not one call per event (%d)' % len(calls))

        # --- our own write-back must not start it again ---
        calls[:] = []
        watcher.suppress([new_id])
        with open(src, 'rb') as f:
            db.add_format(new_id, 'EPUB', f, run_hooks=False)
        pump(4)
        check('auto', not calls, 'a suppressed book does not re-trigger (%r)' % calls)

        # --- and a book already carrying our backup is left alone ---
        calls[:] = []
        watcher._seen.clear()
        watcher._suppressed.clear()
        db.save_original_format(new_id, 'EPUB')
        with open(src, 'rb') as f:
            db.add_format(new_id, 'EPUB', f, run_hooks=False)
        pump(4)
        check('auto', not calls, 'a book with ORIGINAL_EPUB is skipped (%r)' % calls)

        # --- nor is a repair the user has just taken back ---
        watcher._seen.clear()                                  # as after a restart of calibre
        db.restore_original_format(new_id, 'ORIGINAL_EPUB')
        pump(2)
        check('auto', not calls and 'ORIGINAL_EPUB' not in db.formats(new_id),
              'Restore original is not undone (%r)' % calls)
        calls[:] = []

        # --- a file may take longer than the record ---
        # calibre creates the record first, and only then lets import plugins work on the file
        text = os.path.join(tmp, 'late.txt')
        with open(text, 'w', encoding='utf-8') as f:
            f.write('Just enough text to convert.')
        late = db.create_book_entry(Metadata('Late', ['Someone']))
        pump(2)
        check('auto', not calls, 'a book without a file is not run (%r)' % calls)
        db.add_format(late, 'TXT', text)
        pump(5, until=lambda: calls)
        check('auto', calls == [[late]], 'but it is once the file is there, an EPUB or not (%r)'
              % calls)

        # an audiobook is nothing to work on, but what comes after it is
        calls[:] = []
        sound = os.path.join(tmp, 'late.m4b')
        shutil.copy(text, sound)
        late = db.add_books([(Metadata('Audiobook', ['Someone']), {'M4B': sound})],
                            add_duplicates=True)[0][0]
        pump(2)
        check('auto', not calls, 'a book calibre cannot read is not run (%r)' % calls)
        calls[:] = []
        db.add_format(late, 'EPUB', src)
        pump(5, until=lambda: calls)
        check('auto', calls == [[late]], 'but it is once it has a format calibre can (%r)' % calls)

        # one more file on its way starts the wait again
        late = db.create_book_entry(Metadata('Two Files', ['Someone']))
        pump(0.3)
        watcher._timer.stop()
        db.add_format(late, 'TXT', text)
        pump(5, until=watcher._timer.isActive)
        check('auto', watcher._timer.isActive(), 'the wait starts again with every file')

        calls[:] = []
        watcher._seen.clear()
        db.add_format(new_id, 'TXT', text)
        pump(2)
        check('auto', new_id not in sum(calls, []),
              'another format for a book from before is no new book (%r)' % calls)
        calls[:] = []

        # --- the thread that brings the events never waits for this one ---
        # calibre waits for that thread when it closes a library, and would wait for ever.
        def event(book_id):
            t = threading.Thread(target=watcher._listener, daemon=True,
                                 args=(EventType.format_added, '', (book_id, 'EPUB')))
            t.start()
            t.join(3)
            return not t.is_alive()

        other = LibraryDatabase(os.path.join(tmp, 'other')).new_api
        theirs = other.add_books([(Metadata('Another Library', ['Someone']), {'EPUB': src})])[0][0]
        watcher._seen.clear()
        check('auto', event(theirs), 'an event is taken while the window is busy')
        watcher.attach(other)
        pump(2)
        check('auto', not calls, 'and does not count for a library opened since (%r)' % calls)
        watcher.attach(db)
        other.close()

        # --- off means off ---
        calls[:] = []
        watcher._seen.clear()
        prefs['auto_on_import'] = False
        mi2 = Metadata('Second Book', ['Someone'])
        db.add_books([(mi2, {'EPUB': make_epub(os.path.join(tmp, 'imported2.epub'))})],
                     add_duplicates=True)
        pump(3)
        check('auto', not calls, 'nothing happens while the setting is off (%r)' % calls)
    finally:
        watcher.detach()
        for k, v in saved.items():
            if v is None:
                prefs.pop(k, None)
            else:
                prefs[k] = v


def main():
    from calibre.customize.ui import initialize_plugins
    initialize_plugins()

    from calibre.db.legacy import LibraryDatabase
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre_plugins.epub_layout_fix import jobs
    from calibre_plugins.epub_layout_fix.config import current_settings

    # calibre refuses library paths longer than 75 characters, and the usual temp directory is
    # already most of that, so anchor the throwaway library near the home directory instead.
    tmp = tempfile.mkdtemp(prefix='eplf', dir=os.path.expanduser('~'))
    try:
        lib = os.path.join(tmp, 'lib')
        os.makedirs(lib)
        ldb = LibraryDatabase(lib)
        db = ldb.new_api

        book = make_broken_epub(os.path.join(tmp, 'broken.epub'))
        mi = Metadata('Test Book', ['Test Author'])
        book_id = db.add_books([(mi, {'EPUB': book})], add_duplicates=True)[0][0]
        check('library', book_id is not None, 'book added with id %s' % book_id)
        check('library', 'EPUB' in {f.upper() for f in db.formats(book_id)},
              'EPUB format present')

        # --- exactly what the toolbar action does -------------------------------------
        work = os.path.join(tmp, 'work.epub')
        db.copy_format_to(book_id, 'EPUB', work)
        before = zipfile.ZipFile(work).read('p1.xhtml').decode()
        check('action', '<svg' not in before, 'the copy starts unfixed')

        res = jobs.process_book(work, current_settings(), polish_ops=None, target_version='3')
        check('action', not res['error'], 'pipeline ok: %s' % (res['error'] or 'yes'))
        check('action', res['changed'] and res['image_pages'] == 1,
              'one image page rewritten')

        db.save_original_format(book_id, 'EPUB')
        with open(work, 'rb') as f:
            db.add_format(book_id, 'EPUB', f, run_hooks=False)

        fmts = {f.upper() for f in db.formats(book_id)}
        check('backup', 'ORIGINAL_EPUB' in fmts,
              'ORIGINAL_EPUB created (formats: %s)' % ', '.join(sorted(fmts)))

        after = os.path.join(tmp, 'after.epub')
        db.copy_format_to(book_id, 'EPUB', after)
        t = zipfile.ZipFile(after).read('p1.xhtml').decode()
        check('result', '<svg' in t, 'the library copy is now fixed')
        for anchor in ('wrap', 'page_42', 'theimg'):
            check('result', 'id="%s"' % anchor in t, 'anchor %r preserved' % anchor)

        with zipfile.ZipFile(after) as z:
            i0 = z.infolist()[0]
            check('result', i0.filename == 'mimetype' and i0.compress_type == 0
                  and z.testzip() is None, 'archive sound in the library')

        # --- the combined conversion windows, single and bulk ---------------------------
        check_convert_dialog(ldb, book_id)

        second = db.add_books(
            [(Metadata('Second Book', ['Test Author']),
              {'EPUB': make_broken_epub(os.path.join(tmp, 'broken2.epub'))})],
            add_duplicates=True)[0][0]
        check_bulk_convert_dialog(ldb, [book_id, second])

        # --- the toolbar action's own path, end to end ----------------------------------
        third = db.add_books(
            [(Metadata('Third Book', ['Test Author']),
              {'EPUB': make_broken_epub(os.path.join(tmp, 'broken3.epub'))})],
            add_duplicates=True)[0][0]
        check_action_end_to_end(ldb, third, tmp)

        # --- what decides about the version of the book ---------------------------------
        check_target_version(ldb, tmp)

        # --- what is saved, and what is not worth it ------------------------------------
        check_saving(ldb, tmp)

        # --- the page with the metadata that polish can add -----------------------------
        check_book_jacket(ldb, tmp)

        # --- what a book can be converted from ------------------------------------------
        check_unreadable_formats(ldb, tmp)
        check_conversion_source(ldb, tmp)
        check_books_without_epub(ldb, tmp)
        check_conversion_metadata(ldb, tmp)
        check_conversion_options(ldb, tmp)
        check_automatic_conversion(ldb, tmp)

        # --- a dry run must do the work and keep none of it -----------------------------
        check_dry_run(ldb, tmp)

        # --- the report action, driven the way the toolbar drives it --------------------
        check_report_action(ldb, tmp)

        # --- flagging books that need work ----------------------------------------------
        check_flagging(ldb, tmp)

        # --- a book the plugin damaged and therefore left alone ------------------------
        check_refused_book(ldb, tmp)

        # --- a stage that fails on a book that is repaired regardless ------------------
        check_failed_stage(ldb, tmp)

        # --- cancelling jobs of a batch ------------------------------------------------
        check_cancelling(ldb, tmp)

        # --- closing calibre while a job runs ------------------------------------------
        check_closing_calibre(ldb, tmp)

        # --- what a job leaves behind --------------------------------------------------
        check_temp_files(ldb, tmp)

        # --- the automatic run on import -----------------------------------------------
        check_import_watcher(db, make_broken_epub, tmp)

        # --- calibre's own Restore original --------------------------------------------
        db.restore_original_format(book_id, 'ORIGINAL_EPUB')
        restored = os.path.join(tmp, 'restored.epub')
        db.copy_format_to(book_id, 'EPUB', restored)
        rt = zipfile.ZipFile(restored).read('p1.xhtml').decode()
        check('restore', '<svg' not in rt, "calibre's Restore original reverts the fix")
        check('restore', 'ORIGINAL_EPUB' not in {f.upper() for f in db.formats(book_id)},
              'the ORIGINAL_EPUB format is consumed by the restore')
    finally:
        try:
            db.close()
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)

    print('\n%d failure(s)' % len(FAILURES))
    for f in FAILURES:
        print('   !!', f)
    return 1 if FAILURES else 0


if __name__ == '__main__':
    sys.exit(main())
