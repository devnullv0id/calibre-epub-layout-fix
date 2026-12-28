#!/usr/bin/env python3
"""The two panels this plugin contributes.

Both subclass ``calibre.gui2.convert.Widget`` so they drop straight into calibre's own conversion
window and inherit its look, the left-hand category entry, the help pane and Restore defaults.
They are equally usable inside the plugin's own compact dialog.

* :class:`LayoutFixWidget` - the image and cover repairs
* :class:`PolishWidget`    - calibre's polish operations, driven by calibre's own option list so
  the set stays correct across calibre versions instead of drifting from a hardcoded copy
"""

from __future__ import annotations

from qt.core import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox,
                     QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, Qt)

from calibre.gui2.convert import Widget

from calibre_plugins.epub_layout_fix.config import EPUB_VERSIONS, prefs

__license__ = 'GPL v3'


class _PluginWidget(Widget):
    """Common plumbing for a panel whose settings live in our JSONConfig rather than in the
    conversion pipeline.

    ``Widget`` normally maps ``opt_*`` attributes onto conversion options. We pass no options and
    override the three hooks calibre calls, so the panel behaves correctly in the conversion
    window without pretending to be a conversion option group.

    calibre insists on a ``COMMIT_NAME`` for every panel, although we store nothing under it.
    """

    def __init__(self, parent):
        Widget.__init__(self, parent, [])
        self.build()
        self.load()

    # -- hooks called by calibre.gui2.convert.single.Config ------------------------------
    def initialize_options(self, get_option, get_help, db=None, book_id=None):
        self.load()

    def pre_commit_check(self):
        return True

    def commit(self, save_defaults=False):
        """Persist our settings and return an EMPTY RECOMMENDATIONS MAPPING.

        calibre's Config.accept() does ``recommendations.update(widget.commit(...))`` against a
        GuiRecommendations, which is a dict. Returning a bool here raises
        "TypeError: 'bool' object is not iterable" and the dialog cannot be accepted. We
        contribute no conversion options, so the correct return value is ``{}``.
        """
        self.save()
        return {}

    def commit_options(self, save_defaults=False):
        self.save()
        return {}

    def restore_defaults(self, get_option=None):
        """Show the defaults. Like any other change here, ``commit`` saves them."""
        self.load(prefs.defaults)

    def apply_recommendations(self, recs):
        pass

    def setup_help(self, help_provider):
        pass

    # -- to implement -------------------------------------------------------------------
    def build(self):
        raise NotImplementedError

    def load(self, prefs=prefs):
        raise NotImplementedError

    def save(self):
        raise NotImplementedError


class LayoutFixWidget(_PluginWidget):
    """The image and cover repairs."""

    COMMIT_NAME = 'epub_layout_fix'
    TITLE = _('Layout fixes')
    ICON = 'format-fill-color.png'
    HELP = _('Repair full-page images and covers so they fit the screen')

    def build(self):
        layout = QVBoxLayout(self)

        images = QGroupBox(_('Full-page images'))
        form = QFormLayout(images)
        self.fix_images = QCheckBox(_('Rewrite full-page images so they fit the page'))
        self.fix_images.setToolTip(_(
            'Qualifying pages are rebuilt as an SVG page object, which fits the image in both '
            'dimensions. This repairs images clipped at the edge as well as images that overrun '
            'the bottom of the page.'))
        form.addRow(self.fix_images)

        self.min_width = QDoubleSpinBox()
        self.min_width.setRange(0.0, 100.0)
        self.min_width.setDecimals(1)
        self.min_width.setSuffix(' %')
        self.min_width.setToolTip(_(
            'How wide an image must actually be displayed, relative to the column, to count as '
            'a full-page image. Measured across a real library, genuine full-page art resolves '
            'to 90-100% while deliberate ornaments sit near 40%.'))
        form.addRow(_('Treat as full-page from:'), self.min_width)

        self.preserve_anchors = QCheckBox(_('Preserve anchor ids on rewritten pages'))
        self.preserve_anchors.setToolTip(_(
            'The table of contents and page list can link to "page.xhtml#anchor". Rewriting a '
            'page would destroy those targets, so the ids are carried across. Leave this on.'))
        form.addRow(self.preserve_anchors)

        self.fix_captioned = QCheckBox(_('Also fix pages with a short caption'))
        self.fix_captioned.setToolTip(_(
            'A page holding one image and a caption of up to 120 characters. The image is fitted '
            'as usual and the caption is kept below it, with its own markup, taking 15% of the '
            'page height.\n\n'
            'Off by default because that 15% is a guess: a caption that needs more room than '
            'that will be clipped.'))
        form.addRow(self.fix_captioned)

        self.fix_multi_image = QCheckBox(_('Also fix pages holding several images'))
        self.fix_multi_image.setToolTip(_(
            'A page with two or more images and no text. Every image is fitted and they are '
            'stacked, sharing the page height equally.\n\n'
            'Off by default: the original may have intended them side by side, or at their own '
            'sizes, and stacking is only a reasonable guess. Every image must qualify on its own '
            'width, otherwise the page is left alone.'))
        form.addRow(self.fix_multi_image)
        layout.addWidget(images)

        cover = QGroupBox(_('Cover'))
        cform = QFormLayout(cover)
        self.fix_covers = QCheckBox(_('Repair stretched covers'))
        self.fix_covers.setToolTip(_(
            'calibre writes preserveAspectRatio="none" into its generated title page unless '
            '"Preserve cover aspect ratio" is enabled, which distorts the cover.'))
        cform.addRow(self.fix_covers)

        self.dark_cover = QCheckBox(_('Dark letterbox bands around the cover'))
        cform.addRow(self.dark_cover)

        row = QHBoxLayout()
        self.cover_color = QLineEdit()
        self.cover_color.setMaxLength(7)
        self.cover_color.setFixedWidth(90)
        row.addWidget(self.cover_color)
        pick = QPushButton(_('Choose...'))
        pick.clicked.connect(self.pick_colour)
        row.addWidget(pick)
        row.addStretch(1)
        cform.addRow(_('Letterbox colour:'), row)
        layout.addWidget(cover)

        out = QGroupBox(_('Output'))
        oform = QFormLayout(out)
        self.epub_version = QComboBox()
        for value, label in EPUB_VERSIONS:
            self.epub_version.addItem(label, value)
        self.epub_version.setToolTip(_(
            'EPUB 3 upgrades the book internals first, using calibre\'s own "Upgrade book '
            'internals" step. Choose EPUB 2 to leave the book at its current version; the '
            'EPUB 3-only properties="svg" manifest attribute is then not written.'))
        oform.addRow(_('Target EPUB version:'), self.epub_version)

        self.check_book = QCheckBox(_('Correct the errors that calibre\'s Check book finds'))
        self.check_book.setToolTip(_(
            'Check book is in the Tools menu of calibre\'s editor. The errors in it that can be '
            'corrected without changing how the book looks are corrected after the layout fixes. '
            'The others are left alone and listed in the summary.'))
        oform.addRow(self.check_book)

        self.dry_run = QCheckBox(_('Dry run: do all the work, then throw the result away'))
        self.dry_run.setToolTip(_(
            'The book is converted, polished and repaired exactly as it would be, and the result '
            'is then discarded instead of being saved. Nothing in your library changes and no '
            'ORIGINAL_EPUB backup is made.\n\n'
            'Unlike the Report action, this runs the whole pipeline, so it says what a real run '
            'would produce rather than only what the current EPUB looks like.\n\n'
            'This setting sticks until you turn it off. Every job and the summary say so.'))
        oform.addRow(self.dry_run)
        layout.addWidget(out)

        note = QLabel(_(
            'Content pages are never given a dark background: the reader draws its header and '
            'footer text on them in black, which would become unreadable.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch(1)

    def pick_colour(self):
        from qt.core import QColor, QColorDialog
        c = QColorDialog.getColor(QColor(self.cover_color.text() or '#000000'), self,
                                  _('Letterbox colour'))
        if c.isValid():
            self.cover_color.setText(c.name())

    def load(self, prefs=prefs):
        self.fix_images.setChecked(bool(prefs['fix_images']))
        self.min_width.setValue(float(prefs['min_width_percent']))
        self.preserve_anchors.setChecked(bool(prefs['preserve_anchors']))
        self.fix_captioned.setChecked(bool(prefs.get('fix_captioned', False)))
        self.fix_multi_image.setChecked(bool(prefs.get('fix_multi_image', False)))
        self.fix_covers.setChecked(bool(prefs['fix_covers']))
        self.dark_cover.setChecked(bool(prefs['dark_cover']))
        self.cover_color.setText(str(prefs['cover_color']))
        self.check_book.setChecked(bool(prefs.get('check_book', True)))
        self.dry_run.setChecked(bool(prefs.get('dry_run', False)))
        want = str(prefs.get('target_epub_version', '3'))
        idx = self.epub_version.findData(want)
        self.epub_version.setCurrentIndex(idx if idx >= 0 else 0)

    def save(self):
        import re
        prefs['fix_images'] = self.fix_images.isChecked()
        prefs['min_width_percent'] = float(self.min_width.value())
        prefs['preserve_anchors'] = self.preserve_anchors.isChecked()
        prefs['fix_captioned'] = self.fix_captioned.isChecked()
        prefs['fix_multi_image'] = self.fix_multi_image.isChecked()
        prefs['fix_covers'] = self.fix_covers.isChecked()
        prefs['dark_cover'] = self.dark_cover.isChecked()
        colour = (self.cover_color.text() or '').strip()
        prefs['cover_color'] = colour if re.match(r'^#[0-9A-Fa-f]{6}$', colour) else '#000000'
        prefs['target_epub_version'] = self.epub_version.currentData() or '3'
        prefs['check_book'] = self.check_book.isChecked()
        prefs['dry_run'] = self.dry_run.isChecked()


#: Labels for calibre's polish operations. The *set* of operations comes from calibre at runtime
#: (see :func:`polish_operations`) so a newly added one still appears; this only supplies nicer
#: text where we have it, matching calibre's own wording.
POLISH_LABELS = {
    'subset': _('Subset all embedded fonts'),
    'embed': _('Embed referenced fonts'),
    'smarten_punctuation': _('Smarten punctuation'),
    'jacket': _('Add/replace metadata as a "book jacket" page'),
    'remove_jacket': _('Remove a previously inserted book jacket'),
    'remove_unused_css': _('Remove unused CSS rules from the book'),
    'compress_images': _('Losslessly compress images'),
    'add_soft_hyphens': _('Add soft hyphens'),
    'remove_soft_hyphens': _('Remove soft hyphens'),
    'download_external_resources': _('Download external resources referenced by URL'),
    'remove_unused_images': _('Remove unused images'),
}

#: Not offered: the first two need a file argument rather than a checkbox, and the target EPUB
#: version decides about the third.
POLISH_SKIP = frozenset({'cover', 'opf', 'upgrade_book'})


def polish_operations():
    """calibre's polish operations, as ``[(key, label, help_text)]``."""
    try:
        from calibre.ebooks.oeb.polish.main import ALL_OPTS, HELP
    except ImportError:
        return []
    out = []
    for key in sorted(ALL_OPTS):
        if key in POLISH_SKIP:
            continue
        label = POLISH_LABELS.get(key, key.replace('_', ' ').capitalize())
        help_text = HELP.get(key, '')
        if help_text:
            import re as _re
            help_text = _re.sub(r'<[^>]+>', '', help_text).strip()
        if key == 'jacket':
            help_text += '\n\n' + _('The metadata in the book are updated from the library first, '
                                    'all but the cover.')
        out.append((key, label, help_text))
    return out


class PolishWidget(_PluginWidget):
    """calibre's Polish book operations, offered inside our window.

    Defaults are seeded from calibre's own saved polish settings the first time, so the panel
    opens matching what Polish book would already do.
    """

    COMMIT_NAME = 'epub_layout_fix_polish'
    TITLE = _('Polish')
    ICON = 'polish.png'
    HELP = _('Run calibre\'s polishing operations before the layout fixes')

    def build(self):
        layout = QVBoxLayout(self)

        self.enabled = QCheckBox(_('Polish the book before applying the layout fixes'))
        self.enabled.setToolTip(_(
            'Polishing runs first so the layout fixes always have the final say on the pages '
            'they own. Only unused CSS and images are removed after them, because a rebuilt page '
            'leaves some behind.'))
        layout.addWidget(self.enabled)

        self.ops_box = QGroupBox(_('Operations'))
        form = QVBoxLayout(self.ops_box)
        self.boxes = {}
        for key, label, help_text in polish_operations():
            cb = QCheckBox(label)
            if help_text:
                cb.setToolTip(help_text)
            form.addWidget(cb)
            self.boxes[key] = cb
        layout.addWidget(self.ops_box)

        row = QHBoxLayout()
        for text, slot in ((_('Select &all'), lambda: self._set_all(True)),
                           (_('Select &none'), lambda: self._set_all(False)),
                           (_('Use calibre\'s settings'), self._load_calibre_defaults)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        layout.addLayout(row)

        warn = QLabel(_(
            'Note: "Download external resources" fetches remote URLs from the internet, and '
            '"Embed referenced fonts" scans this computer for matching fonts.'))
        warn.setWordWrap(True)
        layout.addWidget(warn)

        self.beautify = QCheckBox(_('Beautify all files (pretty-print the book\'s source)'))
        self.beautify.setToolTip(_(
            'Runs calibre\'s own "Beautify all files", the one in the editor\'s Tools menu. It '
            'indents the markup only where that cannot change what the reader displays.\n\n'
            'It makes no difference to the rendered book - it is for reading the source in the '
            'editor - and it rewrites every content document, stylesheet and the OPF, so a book '
            'that needed no repair still comes out changed and still gets an ORIGINAL_EPUB '
            'backup. Leave it off unless you edit books by hand.'))
        layout.addWidget(self.beautify)

        self.enabled.toggled.connect(self.ops_box.setEnabled)
        layout.addStretch(1)

    def _set_all(self, state):
        for cb in self.boxes.values():
            cb.setChecked(bool(state))

    def _load_calibre_defaults(self):
        saved = calibre_polish_defaults()
        for key, cb in self.boxes.items():
            cb.setChecked(bool(saved.get(key, False)))

    def load(self, prefs=prefs):
        self.enabled.setChecked(bool(prefs.get('polish_enabled', True)))
        stored = prefs.get('polish_ops', None)
        if not stored:
            stored = calibre_polish_defaults()
        for key, cb in self.boxes.items():
            cb.setChecked(bool(stored.get(key, False)))
        self.ops_box.setEnabled(self.enabled.isChecked())
        self.beautify.setChecked(bool(prefs.get('beautify', False)))

    def save(self):
        prefs['polish_enabled'] = self.enabled.isChecked()
        prefs['polish_ops'] = {k: cb.isChecked() for k, cb in self.boxes.items()}
        prefs['beautify'] = self.beautify.isChecked()


class AutomationWidget(_PluginWidget):
    """Run the repairs by themselves whenever books arrive in the library.

    Only offered in Preferences -> Plugins -> Customize: it says nothing about a conversion the
    user started by hand, so it has no place in the conversion window.
    """

    COMMIT_NAME = 'epub_layout_fix_automatic'
    TITLE = _('Automatic')
    ICON = 'sync.png'
    HELP = _('Convert and fix books as they are added to the library')

    def build(self):
        layout = QVBoxLayout(self)

        self.enabled = QCheckBox(_('Fix books automatically when they are added to the library'))
        self.enabled.setToolTip(_(
            'Applies to every way a book can arrive: Add books, drag and drop, the content '
            'server, a connected device and a watched folder. Off by default.'))
        layout.addWidget(self.enabled)

        self.box = QGroupBox(_('What to do with an imported book'))
        form = QFormLayout(self.box)

        self.convert_formats = QCheckBox(_('Convert other formats to EPUB, keeping the original'))
        self.convert_formats.setToolTip(_(
            'A book added as MOBI, AZW3, PDF, DOCX and so on is converted to EPUB and repaired. '
            'The format it arrived in is never removed. Books that already have an EPUB are '
            'repaired without being converted.'))
        form.addRow(self.convert_formats)

        self.debounce = QSpinBox()
        self.debounce.setRange(1, 60)
        self.debounce.setSuffix(_(' seconds'))
        self.debounce.setToolTip(_(
            'How long to wait for the import to settle before starting. Adding fifty books '
            'produces fifty separate events; waiting collects them into one run with one '
            'summary at the end instead of fifty.'))
        form.addRow(_('Wait for the import to finish for:'), self.debounce)

        self.max_books = QSpinBox()
        self.max_books.setRange(1, 100000)
        self.max_books.setToolTip(_(
            'Importing a whole library at once would queue a job per book. Above this many, '
            'confirmation is asked for first.'))
        form.addRow(_('Ask before processing more than:'), self.max_books)
        layout.addWidget(self.box)

        note = QLabel(_(
            'Books that have already been processed once are left alone, so a book is never '
            'repaired twice. "Embed referenced fonts" and "Download external resources" are '
            'always skipped on automatic runs: neither should happen unattended.'))
        note.setWordWrap(True)
        layout.addWidget(note)

        self.enabled.toggled.connect(self.box.setEnabled)
        layout.addStretch(1)

    def load(self, prefs=prefs):
        self.enabled.setChecked(bool(prefs.get('auto_on_import', False)))
        self.convert_formats.setChecked(bool(prefs.get('auto_convert_formats', True)))
        self.debounce.setValue(int(prefs.get('auto_debounce_secs', 3) or 3))
        self.max_books.setValue(int(prefs.get('auto_max_books', 100) or 100))
        self.box.setEnabled(self.enabled.isChecked())

    def save(self):
        prefs['auto_on_import'] = self.enabled.isChecked()
        prefs['auto_convert_formats'] = self.convert_formats.isChecked()
        prefs['auto_debounce_secs'] = int(self.debounce.value())
        prefs['auto_max_books'] = int(self.max_books.value())


def calibre_polish_defaults():
    """Whatever the user already has saved in calibre's own Polish book dialog."""
    try:
        from calibre.gui2 import gprefs
        saved = gprefs.get('polishing_settings') or {}
        return dict(saved)
    except Exception:                                          # noqa: BLE001
        return {}
