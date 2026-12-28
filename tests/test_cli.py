#!/usr/bin/env python3
"""The command line, end to end.

    calibre-debug tests/test_cli.py

Runs against the installed plugin, the same as the other suites here. Every check goes through
:func:`cli.main` rather than poking at helpers, because the interesting failures - a flag that
never reaches the settings, an output that lands in the wrong place, a book written back when it
should not have been - only show up from the outside.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES = []


def check(name, cond, msg):
    print(('  PASS  ' if cond else '  FAIL  ') + '%-10s %s' % (name, msg))
    if not cond:
        FAILURES.append('%s: %s' % (name, msg))


def run(args):
    """-> ``(exit_code, output)``. Never raises; a usage error is an exit code like any other."""
    from calibre_plugins.epub_layout_fix import cli
    buf = io.StringIO()
    real_stdout, real_stderr = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = buf
    try:
        code = cli.main(args, out=buf)
    except SystemExit as e:                                    # argparse errors exit directly
        code = e.code if isinstance(e.code, int) else 2
    finally:
        sys.stdout, sys.stderr = real_stdout, real_stderr
    return code, buf.getvalue()


def digest(path):
    import hashlib
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


_sha = digest


def fixtures(tmp):
    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    src = os.path.join(HERE, 'fixtures')
    dest = os.path.join(tmp, 'books')
    shutil.copytree(src, dest)
    shutil.rmtree(src, ignore_errors=True)
    return dest


# -- the checks -------------------------------------------------------------------------

def check_usage():
    print('\n=== usage errors ===')
    code, out = run([])
    check('usage', code == 2, 'no arguments is a usage error (exit %s)' % code)
    code, out = run(['--library', 'x', '--all', 'book.epub'])
    check('usage', code == 2, 'PATHs and --library together are refused')
    code, out = run(['--library', 'x'])
    check('usage', code == 2, '--library without a selection is refused')
    code, out = run(['--output-dir', 'o', '--library', 'x', '--all'])
    check('usage', code == 2, '--output-dir is refused in library mode')
    code, out = run(['--backup', '--output-dir', 'o', 'b.epub'])
    check('usage', code == 2, '--backup and --output-dir together are refused')
    code, out = run(['--library', 'x', '--all', '--backup'])
    check('usage', code == 2, '--backup is refused in library mode rather than ignored')

    # flags that cannot do anything in the mode they were given with. Accepting them silently is
    # how someone ends up believing a --dry-run wrote something to --output-dir.
    for args, why in ((['--report', '--backup', 'b.epub'], '--report --backup'),
                      (['--dry-run', '--output-dir', 'o', 'b.epub'], '--dry-run --output-dir'),
                      (['--fail-on-change', 'b.epub'], '--fail-on-change on a real run')):
        code, out = run(args)
        check('usage', code == 2, '%s is refused (got %s)' % (why, code))

    # neither x nor the books exist, so again it is the complaint that matters
    for option, args in (('--search', ['--library', 'x', '--ids', '1', '--search', 'a']),
                         ('--search', ['--search', 'a', 'b.epub']),
                         ('--all', ['--all', 'b.epub']),
                         ('--from-format', ['--library', 'x', '--all', '--from-format', 'azw3']),
                         ('--from-format', ['--convert', '--from-format', 'azw3', 'b.azw3'])):
        code, out = run(args)
        check('usage', code == 2 and option in out.splitlines()[-1],
              '%s: %s' % (' '.join(args), out.splitlines()[-1]))

    # values the engine would otherwise take at face value
    for bad in ('-1', '101', 'nan', 'inf'):
        code, out = run(['--report', '--min-width', bad, 'b.epub'])
        check('usage', code == 2, '--min-width %s is refused (got %s)' % (bad, code))
    # b.epub does not exist, so this exits 2 either way - what matters is *which* complaint
    code, out = run(['--report', '--min-width', '80', 'b.epub'])
    check('usage', 'percentage' not in out, 'but --min-width 80 draws no complaint')
    for bad in ('red', '#gggggg', '#12345', ''):
        code, out = run(['--report', '--cover-color', bad, 'b.epub'])
        check('usage', code == 2, '--cover-color %r is refused (got %s)' % (bad, code))
    code, out = run(['--report', '--cover-color', '#1a2B3c', 'b.epub'])
    check('usage', '#RRGGBB' not in out, 'but a real #RRGGBB draws none either')


def check_settings():
    print('\n=== settings resolution ===')
    from calibre_plugins.epub_layout_fix import cli, fixer

    parser = cli.build_parser()
    warnings = []

    opts = parser.parse_args(['--defaults', 'x.epub'])
    s = cli.resolve_settings(opts, warnings)
    check('settings', s == fixer.DEFAULT_SETTINGS,
          '--defaults gives exactly the built-in settings')

    opts = parser.parse_args(['--defaults', '--no-covers', '--captioned',
                              '--min-width', '55.5', '--cover-color', '#123456', 'x.epub'])
    s = cli.resolve_settings(opts, warnings)
    check('settings', s['fix_covers'] is False, '--no-covers turns covers off')
    check('settings', s['fix_captioned'] is True, '--captioned turns captioned pages on')
    check('settings', s['min_width_percent'] == 55.5, '--min-width is a number: %r'
          % s['min_width_percent'])
    check('settings', s['cover_color'] == '#123456', '--cover-color is carried through')
    check('settings', s['fix_images'] is fixer.DEFAULT_SETTINGS['fix_images'],
          'a setting nobody mentioned keeps its default')

    # the saved settings are the starting point unless --defaults says otherwise
    from calibre_plugins.epub_layout_fix.config import current_settings
    opts = parser.parse_args(['x.epub'])
    check('settings', cli.resolve_settings(opts, warnings) == current_settings(),
          'with no flags the saved settings are used unchanged')

    opts = parser.parse_args(['--defaults', '--no-polish', 'x.epub'])
    ops, version, beautify, check_book = cli.resolve_pipeline(opts, warnings)
    check('settings', ops is None, '--no-polish means no polish operations')
    check('settings', check_book is True, 'what Check book finds is corrected by default')
    opts = parser.parse_args(['--defaults', '--polish', '--epub-version', '2',
                              '--beautify', '--no-check-book', 'x.epub'])
    ops, version, beautify, check_book = cli.resolve_pipeline(opts, warnings)
    check('settings', not ops and any('--polish' in w for w in warnings),
          '--polish says so if no operation is switched on: %r, %r' % (ops, warnings))
    check('settings', version == '2', '--epub-version reaches the pipeline')
    check('settings', beautify is True, '--beautify reaches the pipeline')
    check('settings', check_book is False, 'and so does --no-check-book')

    # "Embed referenced fonts" copies fonts off this machine into the book and "Download external
    # resources" fetches remote URLs. config.AUTO_POLISH_EXCLUDED already rules both out of
    # anything unattended, and a command line in a script is exactly that.
    from calibre_plugins.epub_layout_fix.config import AUTO_POLISH_EXCLUDED, prefs
    saved = dict(prefs.get('polish_ops') or {})
    try:
        prefs['polish_ops'] = {k: True for k in
                               list(AUTO_POLISH_EXCLUDED) + ['remove_unused_css']}
        prefs['polish_enabled'] = True
        ops, _v, _b, _c = cli.resolve_pipeline(parser.parse_args(['x.epub']), warnings)
        leaked = sorted(k for k in AUTO_POLISH_EXCLUDED if (ops or {}).get(k))
        check('settings', not leaked,
              'the command line never runs %s: leaked %r'
              % ('/'.join(sorted(AUTO_POLISH_EXCLUDED)), leaked))
        check('settings', (ops or {}).get('remove_unused_css'),
              'while the rest of the saved polish operations still come through')
    finally:
        prefs['polish_ops'] = saved


def check_collect(tmp):
    print('\n=== collecting files ===')
    from calibre_plugins.epub_layout_fix import cli
    books = os.path.join(tmp, 'books')
    warnings = []

    flat = cli.collect_files([books], False, warnings)
    check('collect', flat and all(f.lower().endswith('.epub') for f in flat),
          'a directory yields its EPUBs (%d)' % len(flat))

    nested = os.path.join(books, 'deeper')
    os.makedirs(nested, exist_ok=True)
    shutil.copy(os.path.join(books, 'anchors.epub'), os.path.join(nested, 'buried.epub'))
    check('collect', len(cli.collect_files([books], False, warnings)) == len(flat),
          'without --recursive a sub-directory is left alone')
    deep = cli.collect_files([books], True, warnings)
    check('collect', any(f.endswith('buried.epub') for f in deep),
          'with --recursive it is found')
    shutil.rmtree(nested, ignore_errors=True)

    one = os.path.join(books, 'anchors.epub')
    check('collect', cli.collect_files([one, one], False, warnings) == [os.path.normpath(one)],
          'the same file named twice is processed once')

    warnings = []
    cli.collect_files([os.path.join(tmp, 'nope')], False, warnings)
    check('collect', warnings, 'a missing path is a warning, not a crash')

    # the shells of Windows hand wildcards on as they are
    odd = os.path.join(tmp, 'books [old]')
    os.makedirs(odd)
    for name in ('a [1].epub', 'b.epub', 'c.txt'):
        shutil.copy(one, os.path.join(odd, name))
    for pattern, wanted in (('*.epub', ['a [1].epub', 'b.epub']), ('a [1].epub', ['a [1].epub']),
                            ('?.*', ['b.epub', 'c.txt']), ('*.mobi', [])):
        warnings = []
        names = [os.path.basename(f)
                 for f in cli.collect_files([os.path.join(odd, pattern)], False, warnings)]
        check('collect', names == wanted and bool(warnings) == (not wanted),
              '%s stands for %r %r' % (pattern, names, warnings))

    # a directory scan must widen when --convert is on, or "--convert --recursive ~/Books" walks
    # straight past every AZW3 in the library
    from calibre_plugins.epub_layout_fix import jobs
    mixed = os.path.join(tmp, 'mixed')
    os.makedirs(mixed, exist_ok=True)
    shutil.copy(os.path.join(books, 'anchors.epub'), os.path.join(mixed, 'kept.epub'))
    with open(os.path.join(mixed, 'other.mobi'), 'wb') as f:
        f.write(b'not really a mobi')
    plain = cli.collect_files([mixed], False, warnings)
    check('collect', [os.path.basename(f) for f in plain] == ['kept.epub'],
          'without --convert a directory still yields EPUBs only: %r'
          % [os.path.basename(f) for f in plain])
    wide = cli.collect_files([mixed], False, warnings, jobs.SOURCE_PREFERENCE)
    check('collect', sorted(os.path.basename(f) for f in wide) == ['kept.epub', 'other.mobi'],
          'with --convert it yields the convertible formats too: %r'
          % sorted(os.path.basename(f) for f in wide))

    # and a convertible file must not be allowed to convert over the EPUB sitting next to it
    shutil.copy(os.path.join(books, 'anchors.epub'), os.path.join(mixed, 'twin.epub'))
    with open(os.path.join(mixed, 'twin.azw3'), 'wb') as f:
        f.write(b'x')
    names = [os.path.basename(f) for f in cli.collect_files([mixed], False, warnings,
                                                            jobs.SOURCE_PREFERENCE)]
    check('collect', 'twin.epub' in names and 'twin.azw3' not in names,
          'a twin.azw3 beside twin.epub is dropped: %r' % sorted(names))

    # it is one book as well if there is no EPUB, and then the best of its formats counts
    for ext in ('azw', 'azw3', 'pdf'):
        with open(os.path.join(mixed, 'several.' + ext), 'wb') as f:
            f.write(b'x')
    names = [os.path.basename(f) for f in cli.collect_files([mixed], False, warnings,
                                                            jobs.SOURCE_PREFERENCE)]
    check('collect', [n for n in names if 'several' in n] == ['several.azw3'],
          'of a book in several formats only the best is taken: %r' % sorted(names))
    shutil.rmtree(mixed, ignore_errors=True)


def check_report(tmp):
    print('\n=== --report ===')
    book = os.path.join(tmp, 'books', 'anchors.epub')
    before = digest(book)

    code, out = run(['--report', '-v', book])
    check('report', code == 0, 'exit 0 (got %s)' % code)
    check('report', 'would fix' in out, 'says what it would fix')
    check('report', 'rewrite' in out, 'and -v shows the ledger:\n%s'
          % '\n'.join(l for l in out.splitlines() if 'rewrite' in l))
    check('report', digest(book) == before, 'the book itself is untouched')

    code, out = run(['--report', '-q', '--fail-on-change', book])
    check('report', code == 3, '--fail-on-change exits 3 when work is needed (got %s)' % code)
    check('report', out.strip() == '', '-q prints nothing for a healthy run: %r' % out)

    clean = os.path.join(tmp, 'books', 'smallimg.epub')
    code, out = run(['--report', '-q', '--fail-on-change', clean])
    check('report', code == 0, 'and 0 when there is nothing to do (got %s)' % code)

    code, out = run(['--report', '--json', book])
    try:
        data = json.loads(out[out.index('{'):])
    except Exception as e:                                     # noqa: BLE001
        data = None
        check('report', False, '--json did not parse: %s' % e)
    if data:
        check('report', data['needing_work'] == 1 and data['failed'] == 0,
              '--json carries the totals: %r' % {k: data[k] for k in ('needing_work', 'failed')})
        check('report', data['books'][0]['ledger'], 'and the per-page ledger')


def check_dry_run(tmp):
    print('\n=== --dry-run ===')
    book = os.path.join(tmp, 'books', 'cover.epub')
    before = digest(book)
    code, out = run(['--dry-run', book])
    check('dry', code == 0, 'exit 0 (got %s)' % code)
    check('dry', digest(book) == before, 'the book is byte-identical afterwards')
    check('dry', 'nothing was written' in out, 'and it says so: %r' % out.strip().splitlines()[-1])


def check_fix_in_place(tmp):
    print('\n=== fixing in place ===')
    book = os.path.join(tmp, 'books', 'dangling.epub')
    before = digest(book)

    code, out = run(['--backup', book])
    check('fix', code == 0, 'exit 0 (got %s)' % code)
    check('fix', digest(book) != before, 'the book was rewritten')
    bak = book + '.bak'
    check('fix', os.path.exists(bak) and digest(bak) == before,
          '--backup kept the original alongside it')

    # the whole point: running again finds nothing left to do
    code, out = run(['--report', book])
    check('fix', 'nothing to do' in out, 'a second look finds nothing left: %s'
          % out.strip().splitlines()[0])

    # ... and a second real run must not touch the file at all. Polish rewrites a book every time
    # it runs, so a command line keying off the bytes churns a library forever.
    settled = digest(book)
    code, out = run([book])
    check('fix', digest(book) == settled,
          'a second real run leaves the file byte-identical: %s' % out.strip().splitlines()[0])
    code, out = run([book])
    check('fix', digest(book) == settled, 'and so does a third')

    # an existing .bak is from an earlier run, so it is closer to the original than anything a
    # later one could save
    fresh, bak = [os.path.join(tmp, 'books', 'pcthref2.epub' + ext) for ext in ('', '.bak')]
    for name, note in (('anchors.epub', 'backup: pcthref2.epub.bak'),
                       ('cover.epub', 'backup: pcthref2.epub.bak (kept from an earlier run)')):
        shutil.copy(os.path.join(tmp, 'books', name), fresh)
        code, out = run(['--backup', fresh])
        check('fix', out.splitlines()[0].endswith(note), 'the run says %s: %s'
              % (note, out.splitlines()[0]))
    check('fix', digest(bak) == digest(os.path.join(tmp, 'books', 'anchors.epub')),
          'the .bak from the first run is left alone')

    # a stage asked for by name is meant to rewrite, so its output is kept even when the layout
    # was already sound
    plain = os.path.join(tmp, 'books', 'smallimg.epub')
    run([plain])
    settled = digest(plain)
    for args, wanted in (([], 0), (['--beautify'], 3)):
        code, out = run(['--dry-run', '--fail-on-change'] + args + [plain])
        check('fix', code == wanted and ('would be rewritten' in out) == bool(wanted),
              'a dry run says beforehand what a run %s would do (exit %s): %s'
              % (' '.join(args), code, out.strip().splitlines()[0]))
    code, out = run(['--beautify', plain])
    check('fix', digest(plain) != settled,
          '--beautify keeps its output on a book needing no layout repair: %s'
          % out.strip().splitlines()[0])
    check('fix', 'rewritten by beautifying' in out and 'upgrade' not in out,
          'and says what has changed the book')

    # that does not make the next run a change as well. calibre packs every EPUB 3 with the time.
    settled = digest(plain)
    time.sleep(1.1)
    code, out = run(['--beautify', plain])
    check('fix', digest(plain) == settled and 'nothing to do' in out,
          'a book that is beautified already is left alone: %s' % out.strip().splitlines()[0])

    # what Check book finds is a fault like those of the layout, so nobody has to ask for this stage
    faulty = os.path.join(tmp, 'books', 'badimg.epub')
    for args, said in ((['--no-check-book'], 'nothing to do'),
                       (['-v'], 'rewritten by the Check book corrections'), ([], 'nothing to do')):
        before = digest(faulty)
        code, out = run(args + [faulty])
        check('fix', said in out and (digest(faulty) != before) == ('rewritten' in said),
              'a book with a wrong file type, %s: %s' % (' '.join(args) or 'once more', out.strip()))
        check('fix', ('        Check book, corrected: ' in out) == ('-v' in args),
              '-v lists what was corrected')


def check_long_name(tmp):
    """Windows allows 260 characters for a path, unless that was changed, and the temporary folder
    takes its share. So the working copy must not have the name of the book."""
    print('\n=== a long file name ===')
    from calibre_plugins.epub_layout_fix import cli
    name = 'x' * 120 + '.epub'
    folder = os.path.join(tmp, 'long')
    os.makedirs(folder)
    shutil.copy(os.path.join(tmp, 'books', 'anchors.epub'), os.path.join(folder, name))

    real, paths = cli.run_one, []
    cli.run_one = lambda job, opts, out: paths.append(job['path']) or real(job, opts, out)
    try:
        code, out = run(['--json', os.path.join(folder, name)])
    finally:
        cli.run_one = real
    book = json.loads(out[out.index('{'):])['books'][0]
    check('long', code == 0 and len(os.path.basename(paths[0])) < 20,
          'it is worked on under a short one: %s' % os.path.basename(paths[0]))
    check('long', book['name'] == name and book['written'] == os.path.join(folder, name),
          'which is not what the result says')


def check_swap(tmp):
    """The finished book takes the place of the old one in one step. Nothing is ever written over a
    book, so a full disk or an abort in the middle cannot leave half of one."""
    print('\n=== swapping the book ===')
    folder = os.path.join(tmp, 'swap')
    os.makedirs(folder)
    book, bak = [os.path.join(folder, n) for n in ('book.epub', 'book.epub.bak')]
    anchors = os.path.join(tmp, 'books', 'anchors.epub')
    before = digest(anchors)

    # a second name for the same file keeps the old content, unless the new one is written into it
    shutil.copy(anchors, book)
    other = os.path.join(tmp, 'other-name.epub')
    os.link(book, other)
    code, out = run([book])
    check('swap', code == 0 and digest(book) != before and digest(other) == before,
          'the old book is replaced, not overwritten: %s' % out.strip().splitlines()[0])
    check('swap', os.listdir(folder) == ['book.epub'], 'and nothing else is left: %s'
          % os.listdir(folder))

    # the disk is full before the backup is complete
    shutil.copy(anchors, book)
    real = shutil.copy2

    def full(src, dst, **kw):
        if os.path.dirname(dst) != folder:
            return real(src, dst, **kw)
        with open(dst, 'wb') as f:
            f.write(b'half a book')
        raise OSError(28, 'No space left on device')

    shutil.copy2 = full
    try:
        code, out = run(['--backup', book])
    finally:
        shutil.copy2 = real
    check('swap', code == 1 and 'No space left' in out and digest(book) == before,
          'a book that cannot be backed up is left alone: %s' % out.strip().splitlines()[0])
    check('swap', os.listdir(folder) == ['book.epub'],
          'and half a backup is none, or the next run would trust it: %s' % os.listdir(folder))
    code, out = run(['--backup', book])
    check('swap', code == 0 and digest(bak) == before, 'that run makes a proper one')

    # Windows does not let go of a book that another program is reading, Linux does
    shutil.copy(anchors, book)
    with open(book, 'rb'):
        code, out = run([book])
    check('swap', (digest(book) == before) == bool(code) and len(os.listdir(folder)) == 2,
          'a book in use is replaced or left alone, but never harmed (exit %s): %s'
          % (code, os.listdir(folder)))


def check_output_dir(tmp):
    print('\n=== --output-dir ===')
    book = os.path.join(tmp, 'books', 'pcthref.epub')
    before = digest(book)
    outdir = os.path.join(tmp, 'out', 'nested')          # deliberately does not exist yet

    notadir = os.path.join(tmp, 'books', 'plain-file')
    open(notadir, 'w').close()
    code, out = run(['--output-dir', notadir, book])
    check('outdir', code == 2, 'an --output-dir that is a file is refused up front (got %s)'
          % code)
    check('outdir', 'FileExistsError' not in out and 'WinError' not in out,
          'with a plain message, not an OS error: %s' % out.strip().splitlines()[-1][:90])

    code, out = run(['--output-dir', outdir, book])
    produced = os.path.join(outdir, 'pcthref.epub')
    check('outdir', code == 0, 'exit 0 (got %s)' % code)
    check('outdir', os.path.exists(produced), 'the result is written into a created directory')
    check('outdir', digest(book) == before, 'and the input is left exactly as it was')

    # the directory the book is in, by its own name, relative and in another spelling
    folder = os.path.dirname(book)
    here = os.getcwd()
    os.chdir(folder)
    try:
        for same in (folder, '.', os.path.join(outdir, '..', '..', 'books'), folder.upper()):
            if not os.path.isdir(same):                        # upper case is another name on Linux
                continue
            code, out = run(['--output-dir', same, book])
            check('outdir', code == 1 and digest(book) == before,
                  'the book is not replaced if that is where it is: %s'
                  % out.strip().splitlines()[0])
    finally:
        os.chdir(here)

    # a folder for the results may well be in the one with the books, where the next run finds it
    tree = os.path.join(tmp, 'tree')
    os.makedirs(tree)
    shutil.copy(os.path.join(folder, 'anchors.epub'), tree)
    for n in (1, 2):
        code, out = run(['--recursive', '--output-dir', os.path.join(tree, 'fixed'), tree])
        check('outdir', code == 0 and '1 book(s), 1 with layout repairs' in out,
              'run %d works on the books, not on its own results:\n%s' % (n, out))


def check_convert(tmp):
    print('\n=== --convert ===')
    src = os.path.join(tmp, 'books', 'plain.txt')
    with open(src, 'w', encoding='utf-8') as f:
        f.write('Chapter One\n\nJust enough text to convert.\n')

    code, out = run([src])
    check('convert', 'not an EPUB' in out, 'a non-EPUB is skipped unless asked: %s'
          % out.strip().splitlines()[0])

    # --report only ever opens a zip, so a non-EPUB used to come back as "BadZipFile: File is not
    # a zip file" - a failure about the reader, saying nothing about the book
    code, out = run(['--report', '--convert', src])
    check('convert', 'BadZipFile' not in out, '--report on a non-EPUB is not a zip error: %s'
          % out.strip().splitlines()[0])
    check('convert', '--dry-run' in out, 'it points at the mode that does work')
    check('convert', code == 0, 'and it is a skip, not a failure (exit %s)' % code)

    code, out = run(['--convert', '--no-covers', '--dry-run', '--fail-on-change', src])
    check('convert', code == 3 and 'would be rewritten by the conversion' in out
          and '1 needing work' in out,
          'a dry run counts a book that a real one would write, whatever the reason (exit %s): %s'
          % (code, out.strip().splitlines()[0]))

    code, out = run(['--convert', src])
    produced = os.path.join(tmp, 'books', 'plain.epub')
    check('convert', code == 0, 'exit 0 (got %s)' % code)
    check('convert', os.path.exists(produced), 'the EPUB is written next to the source')
    check('convert', os.path.exists(src), 'and the source is left in place')

    # an EPUB that is there already may be anything, a better edition or one edited by hand
    outdir = os.path.join(tmp, 'converted')
    os.makedirs(outdir)
    for args, mine in (([], produced), (['--backup'], produced), (['--dry-run'], produced),
                       (['--output-dir', outdir], os.path.join(outdir, 'plain.epub'))):
        shutil.copy(os.path.join(tmp, 'books', 'anchors.epub'), mine)
        before = digest(mine)
        code, out = run(['--convert'] + args + [src])
        check('convert', code == 0 and 'SKIP' in out and mine in out and digest(mine) == before,
              'an EPUB is not replaced by a conversion %s: %s'
              % (' '.join(args[:1]), out.strip().splitlines()[0]))

    # a shell makes names out of ~/Books/*, and the EPUB there is the better one of the two
    os.remove(os.path.join(outdir, 'plain.epub'))
    code, out = run(['--convert', '--output-dir', outdir, src, produced])
    check('convert', code == 0 and 'SKIP  %s: ' % src in out and '-> ' + outdir in out,
          'nor does it take the place of one that is worked on as well:\n%s' % out)


def made(epub):
    """The stylesheets and pages of a converted book, as one text."""
    with zipfile.ZipFile(epub) as z:
        return '\n'.join(z.read(n).decode('utf-8') for n in z.namelist()
                         if n.endswith(('.css', '.html', '.xhtml')))


def check_conversion_settings(tmp):
    """No window asks how to convert, so a conversion goes by Preferences > Conversion."""
    print('\n=== settings of a conversion ===')
    from calibre.ebooks.conversion.config import GuiRecommendations, load_defaults, save_defaults
    src = os.path.join(tmp, 'styled.txt')
    with open(src, 'w', encoding='utf-8') as f:
        f.write('Just enough text to convert.')

    before = load_defaults('look_and_feel')
    save_defaults('look_and_feel', GuiRecommendations({'extra_css': 'p { top: 3px }'}))
    try:
        for args, wanted in (([], True), (['--defaults'], False)):
            outdir = os.path.join(tmp, 'styled' + ''.join(args))
            code, out = run(['--convert', '--output-dir', outdir] + args + [src])
            check('settings', code == 0
                  and ('top: 3px' in made(os.path.join(outdir, 'styled.epub'))) == wanted,
                  'the extra CSS from the preferences is %s %s' % ('used' if wanted else 'not used',
                                                                   ' '.join(args)))
    finally:
        save_defaults('look_and_feel', before)


def check_robustness(tmp):
    """One book's problem must cost that book, not the run."""
    print('\n=== one bad book ===')
    books = os.path.join(tmp, 'books')
    work = os.path.join(tmp, 'rough')
    os.makedirs(work, exist_ok=True)
    good_a = os.path.join(work, 'a_good.epub')
    bad = os.path.join(work, 'b_bad.epub')
    good_b = os.path.join(work, 'c_good.epub')
    shutil.copy(os.path.join(books, 'anchors.epub'), good_a)
    shutil.copy(os.path.join(books, 'anchors.epub'), good_b)
    with open(bad, 'wb') as f:
        f.write(b'this is not an epub at all')

    code, out = run([good_a, bad, good_b])
    check('rough', code == 1, 'a failed book makes the run exit 1 (got %s)' % code)
    check('rough', 'FAIL' in out and 'WARN' not in out,
          'it is reported as a failure, and not once more for every stage')
    check('rough', out.count('  ok  ') == 2, 'and the books either side still ran:\n%s' % out)
    check('rough', '2 book(s)' not in out and '3 book(s)' in out,
          'the summary counts all three: %s'
          % [l for l in out.splitlines() if 'book(s)' in l])

    # calibre has something to say about such a book, but stdout is for the document
    from calibre_plugins.epub_layout_fix import cli
    real, sys.stdout = sys.stdout, io.StringIO()
    try:
        cli.main(['--json', '--beautify', bad], out=io.StringIO())
        text = sys.stdout.getvalue()
    finally:
        sys.stdout = real
    check('rough', text.startswith('{') and json.loads(text)['failed'] == 1,
          '--json writes nothing else to stdout: %r' % text[:80])

    # A destination claimed twice would silently lose the first result. Both copies are fresh:
    # good_a has already been repaired by the run above, and a book with nothing left to fix is
    # not written at all, so it would never claim a destination to collide with.
    same = os.path.join(work, 'sub')
    os.makedirs(same, exist_ok=True)
    first = os.path.join(work, 'clash.epub')
    second = os.path.join(same, 'clash.epub')
    shutil.copy(os.path.join(books, 'cover.epub'), first)
    shutil.copy(os.path.join(books, 'dangling.epub'), second)
    outdir = os.path.join(tmp, 'collide')
    code, out = run(['--output-dir', outdir, first, second])
    check('rough', code == 1, 'a colliding output is a failure, not a silent overwrite (exit %s)'
          % code)
    check('rough', 'would overwrite' in out, 'and says which file claimed it: %s'
          % [l for l in out.splitlines() if 'overwrite' in l])
    check('rough', len(os.listdir(outdir)) == 1, 'exactly one file was written')
    twins = [os.path.join(work, 'twin' + ext) for ext in ('.txt', '.md')]
    for path in twins:
        with open(path, 'w', encoding='utf-8') as f:
            f.write('Just enough text to convert.')
    for mode in (['--dry-run'], []):
        code, out = run(['--convert'] + mode + twins)
        check('rough', code == 1 and 'would overwrite the output of %s' % twins[0] in out,
              'the same goes for two conversions %s: %s'
              % (''.join(mode), [l for l in out.splitlines() if 'twin.md' in l]))

    # --json has to stay parseable even when there is nothing to do
    empty = os.path.join(tmp, 'empty')
    os.makedirs(empty, exist_ok=True)
    code, out = run(['--json', empty])
    check('rough', code == 2, 'an empty directory is still exit 2 (got %s)' % code)
    try:
        data = json.loads(out[out.index('{'):])
        ok = data['books'] == [] and data['warnings']
    except Exception as e:                                     # noqa: BLE001
        ok = False
        out = str(e)
    check('rough', ok, '--json still produces a parseable envelope: %s' % out.strip()[:120])


def check_refused(tmp):
    """A book whose repaired copy fails the check has failed; it is not one with nothing to do."""
    print('\n=== a refused book ===')
    from calibre_plugins.epub_layout_fix import fixer
    book = os.path.join(tmp, 'books', 'refused.epub')
    shutil.copy(os.path.join(tmp, 'books', 'epub2.epub'), book)
    before = digest(book)

    real = fixer.verify_epub
    fixer.verify_epub = lambda *a: ['not well-formed XML: p1.xhtml']
    try:
        code, out = run([book])
        json_code, json_out = run(['--json', book])
    finally:
        fixer.verify_epub = real

    check('refused', code == 1, 'exit 1 (got %s)' % code)
    check('refused', 'FAIL' in out and '1 failed' in out and 'nothing to do' not in out,
          'it is listed and counted as a failure:\n%s' % out)
    check('refused', '!! not well-formed XML: p1.xhtml' in out, 'with what was wrong with the copy')
    data = json.loads(json_out[json_out.index('{'):])
    check('refused', json_code == 1 and data['failed'] == 1 and data['books'][0]['error'],
          '--json says the same: %r' % data['books'][0]['error'])
    check('refused', digest(book) == before, 'the book is left as it was')


def check_failed_stage(tmp):
    """A stage that does not work costs the book that stage, and it has to be said which one."""
    print('\n=== a stage that fails ===')
    from calibre_plugins.epub_layout_fix.config import prefs
    book = os.path.join(tmp, 'books', 'nocontainer.epub')

    def build():
        # calibre cannot open a book without this file, the layout fix can
        with zipfile.ZipFile(os.path.join(tmp, 'books', 'epub2.epub')) as zin:
            with zipfile.ZipFile(book, 'w') as zout:
                for info in zin.infolist():
                    if info.filename != 'META-INF/container.xml':
                        zout.writestr(info, zin.read(info))

    build()
    before = digest(book)
    saved = dict(prefs.get('polish_ops') or {})
    prefs['polish_ops'] = {'smarten_punctuation': True}
    try:
        code, out = run(['--polish', '--beautify', book])
    finally:
        prefs['polish_ops'] = saved
    check('stage', digest(book) != before and 'fixed - 1 image page(s)' in out,
          'the layout is repaired all the same:\n%s' % out)
    check('stage', code == 0, 'so the book has not failed (exit %s)' % code)
    for stage in ('polishing', 'the EPUB 3 upgrade', 'the Check book corrections', 'beautifying'):
        check('stage', 'WARN  %s: %s failed: ' % (book, stage) in out, '%s is named' % stage)
    check('stage', '1 book(s) with a stage that failed' in out, 'and the summary counts the book')

    build()
    code, out = run(['-q', '--defaults', '--beautify', '--no-check-book', '--epub-version', '2',
                     book])
    check('stage', out.startswith('WARN') and 'beautifying failed' in out and out.count('\n') == 1,
          '-q shows it as well, and nothing else: %r' % out)


def check_library(tmp):
    print('\n=== --library ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.library import db as open_library

    # calibre refuses a library path of 75 characters or more, and the system temp directory is
    # already most of that, so this one goes next to the user's home instead.
    root = tempfile.mkdtemp(prefix='eplfcli', dir=os.path.expanduser('~'))
    lib = os.path.join(root, 'lib')
    books = os.path.join(tmp, 'books')
    try:
        _check_library(lib, books, root)
        _check_from_format(lib, books, root)
        _check_original(lib, root)
        _check_saved_settings(lib, root)
        _check_jacket(lib, books, root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _check_library(lib, books, root):
    from calibre.db.cache import Cache
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.library import db as open_library

    api = open_library(lib).new_api
    ids = {}
    for title, name in (('Anchors', 'anchors.epub'), ('Cover', 'cover.epub')):
        ids[title] = api.add_books(
            [(Metadata(title, ['Tester']), {'EPUB': os.path.join(books, name)})],
            add_duplicates=True)[0][0]
    empty = api.add_books([(Metadata('NoEpub', ['Tester']), {})], add_duplicates=True)[0][0]
    # a book whose only format has to be converted first
    txt = os.path.join(root, 'src.txt')
    with open(txt, 'w', encoding='utf-8') as f:
        f.write('Chapter One\n\nJust enough text.\n')
    other = api.add_books([(Metadata('TextOnly', ['Tester']), {'TXT': txt})],
                          add_duplicates=True)[0][0]
    m4b = os.path.join(root, 'src.m4b')
    shutil.copy(txt, m4b)
    audio = api.add_books([(Metadata('AudioOnly', ['Tester']), {'M4B': m4b})],
                          add_duplicates=True)[0][0]
    api.close()

    missing = os.path.join(root, 'not-a-library')
    code, out = run(['--library', missing, '--all'])
    check('library', code == 2, 'a path with no metadata.db is a usage error (got %s)' % code)
    check('library', not os.path.exists(missing),
          'and no library is created there by the attempt')

    code, out = run(['--library', lib, '--all', '--report'])
    check('library', code == 0, 'a report over the library runs (exit %s)' % code)
    check('library', 'no EPUB format' in out, 'a book without an EPUB is skipped, not failed')
    check('library', out.count('would fix') == 2, 'both broken books are listed:\n%s' % out)

    # the converting branch has no EPUB to analyse yet, so it must skip rather than report a
    # FileNotFoundError about a temporary path the user has never heard of
    code, out = run(['--library', lib, '--ids', str(other), '--report', '--convert'])
    check('library', code == 0 and 'FAIL' not in out,
          '--report --convert skips a book that has no EPUB yet (exit %s): %s'
          % (code, out.strip().splitlines()[0]))
    check('library', '--dry-run' in out, 'and points at the mode that does work')
    code, out = run(['--library', lib, '--ids', str(audio), '--convert'])
    check('library', code == 0 and 'no convertible format' in out,
          'a book in a format calibre cannot read is skipped, not failed (exit %s): %s'
          % (code, out.strip().splitlines()[0]))

    code, out = run(['--library', lib, '--search', 'title:Cover', '--report'])
    check('library', out.count('would fix') == 1, '--search narrows it to one: %s'
          % out.strip().splitlines()[0])
    code, out = run(['--library', lib, '--search', '(title:Cover', '--report'])
    check('library', code == 2 and 'Traceback' not in out and '--search' in out.splitlines()[-1],
          'a --search with a mistake in it is a usage error (exit %s): %s'
          % (code, out.splitlines()[-1]))
    code, out = run(['--library', lib, '--ids', str(ids['Anchors']), '--report'])
    check('library', 'Anchors' in out and 'Cover' not in out, '--ids selects exactly that book')
    code, out = run(['--library', lib, '--ids', '4711'])
    check('library', code == 1 and 'no such book' in out,
          'an id that does not exist is a failure (exit %s): %s'
          % (code, out.strip().splitlines()[0]))

    # calibre writes a format in place, so it takes an original to come back from a full disk
    def no_space(*args):
        raise OSError(28, 'No space left on device')

    real, Cache.save_original_format = Cache.save_original_format, no_space
    try:
        code, out = run(['--library', lib, '--ids', str(ids['Anchors'])])
    finally:
        Cache.save_original_format = real
    api = open_library(lib).new_api
    try:
        check('library', code == 1 and 'No space left' in out
              and _sha(api.format_abspath(ids['Anchors'], 'EPUB')) == _sha(
                  os.path.join(books, 'anchors.epub')),
              'a book whose original cannot be kept is left as it is (exit %s): %s'
              % (code, out.strip().splitlines()[0]))
    finally:
        api.close()

    code, out = run(['--library', lib, '--all'])
    check('library', code == 0, 'the real run completes (exit %s)' % code)

    api = open_library(lib).new_api
    try:
        fmts = {t: {f.upper() for f in api.formats(i)} for t, i in ids.items()}
        check('library', all('ORIGINAL_EPUB' in f for f in fmts.values()),
              "the original is kept so calibre's Restore original works: %r" % fmts)
        check('library', not api.formats(empty), 'the book without an EPUB gained nothing')
    finally:
        api.close()

    code, out = run(['--library', lib, '--all', '--report'])
    check('library', 'would fix' not in out, 'and a second report finds nothing left:\n%s' % out)

    # The one that matters. calibre's save_original_format overwrites, so a run that writes on
    # every pass replaces ORIGINAL_EPUB with the previous pass's output until the real original
    # is gone - measured at three passes before this was fixed.
    api = open_library(lib).new_api
    pristine = {t: _sha(api.format_abspath(i, 'ORIGINAL_EPUB')) for t, i in ids.items()}
    settled = {t: _sha(api.format_abspath(i, 'EPUB')) for t, i in ids.items()}
    api.close()

    for pass_no in (2, 3):
        run(['--library', lib, '--all', '-q'])
    api = open_library(lib).new_api
    try:
        now_orig = {t: _sha(api.format_abspath(i, 'ORIGINAL_EPUB')) for t, i in ids.items()}
        now_epub = {t: _sha(api.format_abspath(i, 'EPUB')) for t, i in ids.items()}
    finally:
        api.close()
    check('library', now_orig == pristine,
          'two further passes leave ORIGINAL_EPUB pristine: %r'
          % {t: 'kept' if now_orig[t] == pristine[t] else 'REPLACED' for t in pristine})
    check('library', now_epub == settled,
          'and the books themselves are untouched: %r'
          % {t: 'same' if now_epub[t] == settled[t] else 'REWRITTEN' for t in settled})


def _check_from_format(lib, books, root):
    """--from-format converts over the EPUB a book has. No other format will do for that."""
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.library import db as open_library

    anchors, txt = os.path.join(books, 'anchors.epub'), os.path.join(root, 'src.txt')
    mobi = os.path.join(root, 'src.mobi')
    shutil.copy(txt, mobi)                                     # no MOBI, converting it would fail
    api = open_library(lib).new_api
    book = api.add_books([(Metadata('Several', ['Tester']),
                           {'EPUB': anchors, 'MOBI': mobi, 'TXT': txt})], add_duplicates=True)[0][0]
    api.close()

    for fmt, wanted in (('AZW3', False), ('txt', True)):
        code, out = run(['--library', lib, '--ids', str(book), '--convert', '--from-format', fmt])
        api = open_library(lib).new_api
        try:
            with zipfile.ZipFile(api.format_abspath(book, 'EPUB')) as z:
                converted = any(b'Just enough text' in z.read(n) for n in z.namelist())
            with open(anchors, 'rb') as f:
                kept = api.format(book, 'ORIGINAL_EPUB') == f.read()
        finally:
            api.close()
        check('library', code == 0 and converted == wanted and kept,
              '--from-format %s %s: %s' % (fmt, 'converts the book' if wanted else
                                           'leaves a book without one to the repair',
                                           out.strip().splitlines()[0]))


def _check_original(lib, root):
    """A book is converted from the original of a format if there is one."""
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.library import db as open_library

    api = open_library(lib).new_api
    book = api.add_books([(Metadata('Changed', ['Tester']),
                           {'TXT': os.path.join(root, 'src.txt')})], add_duplicates=True)[0][0]
    api.save_original_format(book, 'TXT')
    api.add_format(book, 'TXT', io.BytesIO(b'Something else.'))
    api.close()
    code, out = run(['--library', lib, '--ids', str(book), '--convert'])
    api = open_library(lib).new_api
    try:
        text = made(api.format_abspath(book, 'EPUB'))
        check('library', code == 0 and 'Just enough text' in text and 'Something else' not in text,
              'the original of a format is converted, not what has become of it')
    finally:
        api.close()


def _check_saved_settings(lib, root):
    """What was set when a book was converted before counts for it again."""
    from calibre.ebooks.conversion.config import GuiRecommendations, save_specifics
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.library import db as open_library

    for args, wanted in (([], True), (['--defaults'], False)):
        api = open_library(lib).new_api
        book = api.add_books([(Metadata('Margin', ['Tester']),
                               {'TXT': os.path.join(root, 'src.txt')})], add_duplicates=True)[0][0]
        save_specifics(api, book, GuiRecommendations({'margin_top': 17.0}))
        api.close()
        code, out = run(['--library', lib, '--ids', str(book), '--convert'] + args)
        api = open_library(lib).new_api
        try:
            epub = api.format_abspath(book, 'EPUB')
            check('library', code == 0 and ('margin-top: 17pt' in made(epub)) == wanted,
                  'the margin set for the book is %s %s' % ('used' if wanted else 'not used',
                                                            ' '.join(args)))
        finally:
            api.close()


def _check_jacket(lib, books, root):
    """A book jacket shows what the library has about the book. A file has nothing but its own."""
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.library import db as open_library
    from calibre_plugins.epub_layout_fix.config import prefs

    def title_of(path):
        with zipfile.ZipFile(path) as z:
            page = next((n for n in z.namelist() if n.endswith('jacket.xhtml')), None)
            text = z.read(page).decode('utf-8') if page else ''
        return [t for t in ('In The Library', 'Fixture') if t in text]

    alone = os.path.join(root, 'alone.epub')
    shutil.copy(os.path.join(books, 'cover.epub'), alone)
    api = open_library(lib).new_api
    book = api.add_books([(Metadata('In The Library', ['Tester']), {'EPUB': alone})],
                         add_duplicates=True)[0][0]
    api.close()
    saved = {k: prefs.get(k) for k in ('polish_enabled', 'polish_ops')}
    prefs['polish_enabled'], prefs['polish_ops'] = True, {'jacket': True}
    try:
        code, out = run(['--library', lib, '--ids', str(book), '--polish'])
        api = open_library(lib).new_api
        try:
            found = title_of(api.format_abspath(book, 'EPUB'))
        finally:
            api.close()
        check('library', code == 0 and found == ['In The Library'],
              'a book jacket has the title that the library has: %s' % found)
        code, out = run(['--library', lib, '--ids', str(book), '--polish', '--json'])
        check('library', code == 0 and '"changed_on_disk": false' in out,
              'and a second run saves nothing')
        code, out = run([alone, '--polish'])
        found = title_of(alone)
        check('library', code == 0 and found == ['Fixture'],
              'that of a file has its own title: %s' % found)
    finally:
        for k, v in saved.items():
            prefs[k] = v


def main():
    from calibre.customize.ui import initialize_plugins
    initialize_plugins()

    tmp = tempfile.mkdtemp(prefix='eplfcli')
    try:
        fixtures(tmp)
        check_usage()
        check_settings()
        check_collect(tmp)
        check_report(tmp)
        check_dry_run(tmp)
        check_fix_in_place(tmp)
        check_long_name(tmp)
        check_swap(tmp)
        check_output_dir(tmp)
        check_convert(tmp)
        check_conversion_settings(tmp)
        check_robustness(tmp)
        check_refused(tmp)
        check_failed_stage(tmp)
        check_library(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print('\n%d failure(s)' % len(FAILURES))
    for f in FAILURES:
        print('   !!', f)
    return 1 if FAILURES else 0


if __name__ == '__main__':
    sys.exit(main())
