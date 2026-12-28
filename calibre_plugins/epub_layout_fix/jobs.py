#!/usr/bin/env python3
"""Worker entry points.

Everything here runs on calibre's job thread, but for :func:`_convert`, which gets a process of its
own. It must not touch the GUI or the library database - book data arrives as file paths and
results go back through the return value, with the caller writing to the library on the GUI thread.
"""

from __future__ import annotations

import os
import re
import time
import traceback
import zlib
from collections import Counter
from io import BytesIO

from calibre_plugins.epub_layout_fix import fixer

__license__ = 'GPL v3'

#: Preference order when a book has several formats to convert from. Richer formats first: an
#: AZW3 carries more structure than the PDF of the same book.
SOURCE_PREFERENCE = ('KFX', 'AZW3', 'MOBI', 'AZW', 'EPUB', 'KEPUB', 'DOCX', 'FB2', 'PDF')


#: The polish operations that have to wait for the layout fix. The pages it rebuilds need none of the
#: CSS that was there for them, and what is found unused by the next run would save the book again.
POLISH_LAST = frozenset({'remove_unused_css', 'remove_unused_images'})

#: The time in the OPF of an EPUB 3 at which it was packed
_PACKED_AT_RE = re.compile(rb'(?<=property="dcterms:modified")[^<]*')


def pick_source(fmts, preferred=None):
    """The format to convert from, out of the ones this book actually has and calibre can read."""
    from calibre.customize.ui import available_input_formats
    from calibre.ebooks.conversion.config import sort_formats_by_preference
    from calibre.utils.config import prefs

    fmts = {f.upper() for f in available_input_formats()}.intersection(fmts)
    if preferred and preferred.upper() in fmts:
        return preferred.upper()
    for f in SOURCE_PREFERENCE:
        if f in fmts:
            return f
    others = sort_formats_by_preference(sorted(fmts), prefs['input_format_order'])
    return others[0] if others else None


def original_of(fmt, fmts):
    """What calibre converts a format from: its original, if that is among ``fmts``."""
    original = 'ORIGINAL_' + fmt
    return original if original in fmts else fmt


def saved_recommendations(db, book_id, src_fmt):
    """-> the recommendations for a conversion that nobody sees a window for.

    calibre's content server is in the same position, so this follows its
    ``get_conversion_options``: Preferences > Conversion, and on top of that what an earlier
    conversion saved for the book. A file that is not in a library has no ``db`` and no such thing.
    """
    from calibre.customize.conversion import OptionRecommendation
    from calibre.ebooks.conversion.config import (OPTIONS, load_defaults, load_specifics,
                                                  options_for_input_fmt, options_for_output_fmt)

    groups = [g for g in OPTIONS['pipe'].items() if g[0] not in ('debug', 'metadata')]
    groups += [options_for_input_fmt(src_fmt), options_for_output_fmt('EPUB')]
    specifics = load_specifics(db, book_id) if db is not None else {}
    recs = []
    for name, options in groups:
        if name:                                               # an archive has no plugin
            recs += load_defaults(name).to_recommendations()
            recs += [(o, specifics[o], OptionRecommendation.HIGH)
                     for o in options if o in specifics]
    return recs


class Cancelled(Exception):
    """The user cancelled the job."""


def _stop_if_cancelled(abort):
    """To cancel a running job, calibre sets ``abort`` and leaves it to the worker to stop."""
    if abort is not None and abort.is_set():
        raise Cancelled


def upgrade_to_epub3(path, log=None):
    """Run calibre's own "Upgrade book internals" on a file in place.

    Returns ``(ok, message, changed)``. Already-EPUB 3 books are left alone.
    """
    if fixer.is_epub3(path):
        return True, 'already EPUB 3', False
    return run_polish(path, {'upgrade_book': True}, log=log)


def _checksums(folder):
    """What the files in a folder hold, to compare it with what they hold later."""
    found = {}
    for where, _folders, names in os.walk(folder):
        for name in names:
            path = os.path.join(where, name)
            with open(path, 'rb') as f:
                found[path] = zlib.crc32(f.read())
    return found


def _change_book(path, change, log=None, **kwargs):
    """Unpack a book, let ``change(container)`` work on it and pack it. -> whether it was changed

    The files have to tell that. calibre says "changed" of some operations whenever they ran, of a
    book jacket for example, and says nothing about downloads or beautifying. If they are the same,
    the book is not packed: calibre would put the current time into every EPUB 3, and of a damaged
    package file only what it can read would be left.

    calibre itself unpacks a book into a folder that is only removed when the program ends. For
    calibre that is a process of its own for every job. And it packs a book in its place, so a full
    disk would leave half a book to the stages that follow.
    """
    from calibre.ebooks.oeb.polish.container import get_container
    from calibre.ptempfile import TemporaryDirectory
    from calibre.utils.filenames import atomic_rename
    from calibre.utils.logging import Log

    packed = path + '.eplf-tmp'
    with TemporaryDirectory('_epub_container') as unpacked:
        container = get_container(path, log or Log(), tdir=unpacked, **kwargs)
        before = _checksums(unpacked)
        change(container)
        for name in tuple(container.dirtied):
            container.commit_item(name)
        if _checksums(unpacked) == before:
            return False
        try:
            container.commit(packed)
            atomic_rename(packed, path)
        finally:
            if os.path.exists(packed):
                _remove(packed)
    return True


def _content(path):
    """What is in a book, to compare it with what is in it later, or ``None`` if it cannot be read.

    Without the time in the OPF of an EPUB 3, which calibre sets whenever it packs one.
    """
    try:
        with fixer.open_epub(path) as zf:
            return {i.filename: _PACKED_AT_RE.sub(b'', zf.read(i))
                    if i.filename.endswith('.opf') else i.CRC for i in zf.infolist()}
    except Exception:                                          # noqa: BLE001 - the stages will say
        return None


def _embed_fonts(container, report):
    """calibre's *Embed referenced fonts* without those that a page has already.

    For a weight that a font does not come in, calibre embeds the nearest one. It does not see in
    the next run that this one is there, and every run would add another copy of it.
    """
    from calibre.ebooks.oeb.polish.embed import embed_all_fonts, find_matching_font, matching_rule
    from calibre.ebooks.oeb.polish.stats import StatsCollector
    from calibre.utils.fonts.scanner import NoFonts, font_scanner

    stats = StatsCollector(container, do_embed=True)
    for page, used in stats.font_usage_map.items():
        for key, font in list(used.items()):
            try:
                nearest = find_matching_font(
                    font_scanner.fonts_for_family(font['font-family']),
                    font['font-weight'], font['font-style'], font['font-stretch'])
            except NoFonts:
                continue
            # a rule of the page has the weight as a number
            nearest = dict(nearest, **{'font-weight': str(nearest['weight'])})
            if matching_rule(nearest, stats.font_rule_map[page]):
                del used[key]
    embed_all_fonts(container, stats, report)


def _has_news(container, opf_path):
    """Whether the metadata in a file would change any that calibre reads from the book.

    calibre writes them into the book in any case, and in another form each time, so every run would
    save the book again.
    """
    from calibre.ebooks.metadata.opf import get_metadata, set_metadata

    def read(opf):
        mi = get_metadata(BytesIO(opf))[0]
        return {f: mi.get(f) for f in mi.all_field_keys()}, mi.get_all_user_metadata(False)

    stored = container.raw_data(container.opf_name, decode=False)
    with open(opf_path, 'rb') as f:
        new = get_metadata(f)[0]
    # the way update_metadata of calibre's polish does it
    updated = set_metadata(BytesIO(stored), new, apply_null=True, update_timestamp=True)[0]
    return read(updated) != read(stored)


def run_polish(path, operations, log=None, cover_path=None, opf_path=None):
    """Run calibre's polish on a file in place. -> ``(ok, message, changed)``

    ``operations`` is the ``{option: bool}`` map from the Polish panel. Options calibre expects
    as file paths (cover, opf) are supplied separately when the caller has them.
    """
    enabled = {k: v for k, v in (operations or {}).items() if v}
    if not enabled and not cover_path and not opf_path:
        return True, 'nothing to do', False

    try:
        from calibre.ebooks.oeb.polish.main import ALL_OPTS, polish_one
    except ImportError as e:
        return False, 'polish unavailable: %s' % e, False

    class _Opts(object):
        pass

    opts = _Opts()
    for key, default in ALL_OPTS.items():
        setattr(opts, key, enabled.get(key, default))
    if cover_path:
        opts.cover = cover_path
    if opf_path:
        opts.opf = opf_path

    messages = []

    def report(msg):
        messages.append(str(msg))

    def polish(book):
        if opts.embed:
            _embed_fonts(book, report)
            opts.embed = False
        if opts.opf and not _has_news(book, opts.opf):
            opts.opf = None
        polish_one(book, opts, report)

    try:
        changed = _change_book(path, polish, log)
    except Exception as e:                                     # noqa: BLE001
        return False, '%s: %s' % (type(e).__name__, e), False
    return True, '; '.join(messages[-3:]), changed


def beautify_book(path, log=None):
    """Pretty-print every file in the book, using calibre's own *Beautify all files*.
    -> ``(ok, message, changed)``

    ``calibre.ebooks.oeb.polish.pretty.pretty_all`` is the exact implementation behind the
    editor's Tools -> Beautify all files, and it is careful about whitespace: it re-indents an
    element only when :func:`has_only_blocks` says every child is a block-level tag with a
    whitespace-only tail, so it never inserts whitespace into mixed inline content where it would
    become a visible space.

    Cosmetic only - nothing about the rendered book improves - and it rewrites every content
    document, stylesheet and the OPF, so a book that needed no repair still comes out changed.
    That is why it is off by default.
    """
    try:
        from calibre.ebooks.oeb.polish.pretty import pretty_all
    except ImportError as e:
        return False, 'beautify unavailable: %s' % e, False

    try:
        changed = _change_book(path, pretty_all, log, tweak_mode=True)
    except Exception as e:                                     # noqa: BLE001
        return False, '%s: %s' % (type(e).__name__, e), False
    return True, 'pretty-printed', changed


def correct_errors(path, log=None):
    """Correct what calibre's *Check book* finds. -> ``(ok, message, changed, corrected, left)``

    The last two are what :func:`checkbook.correct` returns.
    """
    from calibre_plugins.epub_layout_fix.checkbook import correct

    outcome = []
    try:
        changed = _change_book(path, lambda book: outcome.extend(correct(book)), log,
                               tweak_mode=True)
    except Exception as e:                                     # noqa: BLE001
        return False, '%s: %s' % (type(e).__name__, e), False, {}, {}
    return True, '', changed, *outcome


def convert_to_epub(src_path, dest_path, recommendations=None, log=None, target_version='3',
                    abort=None):
    """Convert any calibre-readable format to EPUB, in a process of its own as calibre does it.

    A conversion leaves what it has unpacked until its process ends, and it is by far the longest
    stage. This way it can be cancelled at any moment, and if it crashes, calibre does not.
    """
    from calibre.ptempfile import TemporaryDirectory
    from calibre.utils.config import prefs
    from calibre.utils.ipc.simple_worker import WorkerError, two_part_fork_job
    from calibre.utils.logging import Log
    from calibre.utils.serialize import msgpack_dumps
    from polyglot.binary import as_hex_unicode

    log = log or Log()
    job = (os.path.abspath(src_path), os.path.abspath(dest_path), list(recommendations or []),
           target_version, log.filter_level)
    with TemporaryDirectory('_conversion') as folder:
        # by default a worker uses the temporary folder of calibre itself
        run = two_part_fork_job({'CALIBRE_WORKER_TEMP_DIR': as_hex_unicode(msgpack_dumps(folder))},
                                prefs['worker_process_priority'])
        output = open(run.worker.log_path, encoding='utf-8', errors='replace')

        def relay():
            """Pass on what it has said. calibre calls this to ask whether the worker is alive."""
            said = output.read().rstrip()
            if said:
                log.print_with_flush(max(log.INFO, log.filter_level), said)
            return True

        try:
            outcome = run(__name__, '_convert', job, heartbeat=relay, abort=abort)['result']
        except WorkerError as e:
            log.error(e.orig_tb)
            outcome = False, str(e)
        finally:
            run.worker.child.wait()
            relay()
            output.close()
            _remove(run.worker.log_path)
    _stop_if_cancelled(abort)
    return outcome


def _remove(path):
    """Remove a file as soon as nothing has it open any more, which matters on Windows."""
    for _attempt in range(50):
        try:
            return os.remove(path)
        except PermissionError:
            time.sleep(0.1)


def _convert(src_path, dest_path, recs, target_version, log_level):
    """What the process of a conversion does. -> ``(ok, message)``

    Two options are forced regardless of what the conversion window says:

    * ``preserve_cover_aspect_ratio`` - without it calibre regenerates the cover with
      preserveAspectRatio="none", which is one of the defects this plugin exists to repair.
    * ``epub_version`` - so the output starts at the requested version instead of being
      produced as EPUB 2 and upgraded afterwards.
    """
    try:
        from calibre.customize.conversion import OptionRecommendation
        from calibre.ebooks.conversion.plumber import Plumber
        from calibre.utils.logging import Log
    except ImportError as e:
        return False, 'conversion unavailable: %s' % e

    try:
        # like calibre: what is empty in the library is not filled from the file
        from_library = any(name == 'read_metadata_from_opf' for name, _value, _level in recs)
        plumber = Plumber(src_path, dest_path, Log(log_level),
                          override_input_metadata=from_library)
        # These go first: calibre keeps the first value of the highest level, and its window for
        # one book passes that level with everything it has.
        forced = [('preserve_cover_aspect_ratio', True, OptionRecommendation.HIGH)]
        if target_version in ('2', '3'):
            forced.append(('epub_version', target_version, OptionRecommendation.HIGH))
        plumber.merge_ui_recommendations(forced + recs)
        plumber.run()
    except Exception as e:                                     # noqa: BLE001
        return False, '%s: %s' % (type(e).__name__, e)
    return True, ''


def process_book(path, settings, polish_ops=None, target_version='3',
                 convert_from=None, recommendations=None, log=None, progress=None,
                 beautify=False, prefix='', abort=None, check_book=False, opf_path=None):
    """The whole pipeline for one file: convert -> polish -> upgrade -> fix -> check -> beautify.
    What polish finds unused is removed just before beautify.

    ``progress(fraction, message)`` is called as each stage starts, so the job list shows what
    is actually happening rather than a single "Starting ..." for the whole run. That is also
    where the run ends once ``abort`` is set.

    ``opf_path`` is a file with the metadata that polish writes into the book first.

    Returns a plain dict so it crosses the job boundary cleanly.
    """
    def step(frac, msg):
        _stop_if_cancelled(abort)
        # the prefix is what stops a dry run's job status reading exactly like a real one
        if progress is not None:
            progress(frac, (prefix + msg) if prefix else msg)

    steps, rewritten_by, corrected, left = [], [], {}, {}
    try:
        before = None if convert_from else _content(path)
        if convert_from:
            step(0.05, _('Converting to EPUB'))
            ok, msg = convert_to_epub(convert_from, path, recommendations, log, target_version,
                                      abort)
            steps.append(('convert', ok, msg))
            if not ok:
                return as_dict(path, steps, None, 'conversion failed: %s' % msg)
            rewritten_by.append('convert')

        # first of all, since each of the stages that follow would lose what it can't read
        mended = fixer.make_readable(path)
        if mended:
            rewritten_by.append('check')
            corrected = {_('File that calibre can only read in part'): len(mended)}

        polished = True
        if polish_ops:
            step(0.55, _('Polishing'))
            polished, msg, changed = run_polish(
                path, {k: on for k, on in polish_ops.items() if k not in POLISH_LAST}, log,
                opf_path=opf_path)
            steps.append(('polish', polished, msg))
            if changed:
                rewritten_by.append('polish')
            # a failed polish is not fatal; the layout fixes are still worth applying

        if target_version == '3':
            step(0.72, _('Upgrading to EPUB 3'))
            ok, msg, _changed = upgrade_to_epub3(path, log)
            steps.append(('upgrade', ok, msg))

        def correct():
            nonlocal corrected, left
            ok, msg, changed, now, still = correct_errors(path, log)
            steps.append(('check', ok, msg))
            if ok:
                corrected, left = dict(Counter(corrected) + Counter(now)), still
            if changed and 'check' not in rewritten_by:
                rewritten_by.append('check')
            # a failed correction is not fatal; the layout fixes are still worth saving

        if check_book and fixer.has_unreadable_page(path):
            step(0.76, _('Correcting what Check book finds'))
            correct()

        step(0.8, _('Repairing images and cover'))
        result = fixer.fix_epub(path, settings)
        result.details[:0] = mended
        error = result.error
        if result.problems:
            error = _('the repaired copy did not pass the check, so nothing was saved')
        steps.append(('fix', not error, result.error or '; '.join(result.problems)))

        if check_book and not error:
            # after the fix, which settles some errors with the pages it writes
            step(0.86, _('Correcting what Check book finds'))
            correct()

        unused = {k: on for k, on in (polish_ops or {}).items() if on and k in POLISH_LAST}
        if unused and polished and not error:
            step(0.89, _('Removing what is not used'))
            ok, msg, changed = run_polish(path, unused, log)
            steps.append(('polish', ok, msg))
            if changed and 'polish' not in rewritten_by:
                rewritten_by.append('polish')
            if changed and check_book:
                # a picture may have been there for one of those rules only
                correct()

        if beautify and not error:
            # last, or the pages the fix has written would be left for the next run to format, which
            # would save every repaired book once more
            step(0.92, _('Beautifying all files'))
            ok, msg, changed = beautify_book(path, log)
            steps.append(('beautify', ok, msg))
            if changed:
                rewritten_by.append('beautify')
            # a failed beautify is cosmetic; the layout fixes are still worth saving

        # polish makes a new book jacket, for example, and beautify formats it like the old one
        if rewritten_by and _content(path) == before:
            rewritten_by = []
        step(1.0, _('nothing saved') if prefix else _('Done'))
        return as_dict(path, steps, result, error, rewritten_by, corrected, left)
    except Cancelled:
        return as_dict(path, steps, None, 'cancelled')
    except Exception:                                          # noqa: BLE001
        return as_dict(path, steps, None, traceback.format_exc())


def as_dict(path, steps, result, error, rewritten_by=(), corrected=None, left=None):
    """The result shape every caller sees. Public: the command line builds one for a book
    that never reached the pipeline, so a skip and a run report the same way.

    ``changed`` is about the layout fix. ``rewritten_by`` has the other stages that left the book
    with another content, but for the upgrade, which :func:`worth_saving` explains. ``corrected`` and
    ``left`` are what *Check book* found, as ``{error: number}``."""
    d = {
        'path': path,
        'name': os.path.basename(path),
        'steps': steps,
        'rewritten_by': list(rewritten_by),
        'error': error,
        'image_pages': 0,
        'svg_repaired': 0,
        'cover_fixed': False,
        'dead_links': 0,
        'corrected': dict(corrected or {}),
        'left': dict(left or {}),
        'skipped': 0,
        'changed': False,
        'details': [],
        'ledger': [],
        'problems': [],
    }
    if result is not None:
        d.update({
            'image_pages': result.image_pages,
            'svg_repaired': result.svg_repaired,
            'cover_fixed': result.cover_fixed,
            'dead_links': result.dead_links,
            'skipped': result.skipped,
            'changed': result.changed,
            'details': list(result.details),
            'ledger': list(result.ledger),
            'problems': list(result.problems),
        })
    return d


#: What the stages around the layout fix are called where the user reads about them.
STAGE_NAMES = {'convert': _('the conversion'), 'polish': _('polishing'),
               'upgrade': _('the EPUB 3 upgrade'), 'check': _('the Check book corrections'),
               'beautify': _('beautifying')}


def worth_saving(result):
    """Whether a run has made something of the book that the buttons should save.

    A conversion always has, polish, the corrections and beautify if they changed something. The
    upgrade to EPUB 3 does not count: it would replace almost every EPUB 2 in a library, and none of
    them would look any different.
    """
    return bool(result.get('changed') or result.get('rewritten_by'))


def corrections(result):
    """What *Check book* found in a book, in up to two lines: what was corrected and what is left."""
    return [line % ', '.join('%s (%d)' % error for error in errors.items())
            for line, errors in ((_('Check book, corrected: %s'), result.get('corrected')),
                                 (_('Check book, left as it is: %s'), result.get('left')))
            if errors]


def failed_stages(result):
    """The stages that did not work on a book that went through regardless, each with the reason.

    The layout fix is worth keeping without them, so they do not make a book a failed one. But they
    were asked for, so whatever reports a run has to say that they are missing.
    """
    if result.get('error'):
        return []
    # the corrections can run more than once, and fail each time for the same reason
    return list(dict.fromkeys(
        _('%(stage)s failed: %(why)s') % {'stage': STAGE_NAMES[stage], 'why': why}
        for stage, ok, why in result.get('steps', ())
        if not ok and stage in ('polish', 'upgrade', 'check', 'beautify')))


def run_report(job, notifications=None, abort=None, log=None):
    """Classify one book and change nothing.

    The engine has always been able to do this - :func:`fixer.analyze_epub` plans every change
    and writes none of it - but until now only the tests could reach it.
    """
    _notify(notifications, 0.1, _('Examining'))
    fixer.make_readable(job['path'])                           # a copy, like the one a run works on
    result = fixer.analyze_epub(job['path'], job['settings'])
    res = as_dict(job['path'], [('report', not result.error, result.error or '')],
                   result, result.error)
    res['book_id'] = job.get('book_id')
    res['title'] = job.get('title') or os.path.basename(job['path'])
    # 'changed' keeps its usual meaning - this book WOULD change - because that is what the
    # report counts and what decides which books get flagged. Nothing is written regardless:
    # ReportGui._commit_results only deletes the temporary copy.
    res['report_only'] = True
    _notify(notifications, 1.0, _('Done'))
    return res


def _notify(notifications, frac, msg):
    if notifications is not None:
        try:
            notifications.put((frac, msg))
        except Exception:                                      # noqa: BLE001
            pass


def run_single(job, notifications=None, abort=None, log=None):
    """Process one book. Entry point for a per-book ThreadedJob.

    One job per book mirrors calibre's own Convert action: each book gets its own progress and
    can be cancelled individually, instead of a single opaque batch job.
    """
    title = job.get('title') or os.path.basename(job['path'])
    prefix = _('Dry run: ') if job.get('dry_run') else ''

    _notify(notifications, 0.01, prefix + _('Starting'))

    def progress(frac, msg):
        _notify(notifications, frac, msg)

    res = process_book(
        job['path'], job['settings'], job.get('polish_ops'),
        job.get('target_version', '3'), job.get('convert_from'),
        job.get('recommendations'), log, progress=progress,
        beautify=job.get('beautify', False), prefix=prefix, abort=abort,
        check_book=job.get('check_book', False), opf_path=job.get('opf_path'))

    res['book_id'] = job.get('book_id')
    res['title'] = title
    # carried back so the GUI knows not to write this one anywhere
    res['dry_run'] = bool(job.get('dry_run'))
    return res
