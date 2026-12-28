#!/usr/bin/env python3
"""End-to-end test of the convert / polish / upgrade / fix pipeline.

Must run inside calibre's interpreter, since it drives calibre's conversion and polish:

    calibre-debug tests/test_pipeline.py [source-book ...]

With no arguments it exercises the EPUB 2 -> EPUB 3 upgrade on a generated fixture, which is
the path the synthetic engine tests cannot reach.
"""

import difflib
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES = []


def check(name, cond, msg):
    print(('  PASS  ' if cond else '  FAIL  ') + '%-30s %s' % (name, msg))
    if not cond:
        FAILURES.append('%s: %s' % (name, msg))


def epub_version(path):
    from calibre_plugins.epub_layout_fix import fixer
    return fixer.epub_version(path)


def test_upgrade(workdir):
    print('\n=== EPUB 2 -> EPUB 3 upgrade, then fix ===')
    from calibre_plugins.epub_layout_fix import jobs
    from calibre_plugins.epub_layout_fix.config import current_settings

    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    src = os.path.join(HERE, 'fixtures', 'epub2.epub')
    book = os.path.join(workdir, 'epub2.epub')
    shutil.copy(src, book)
    shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)

    check('before', (epub_version(book) or '').startswith('2'),
          'fixture starts as EPUB %s' % epub_version(book))

    res = jobs.process_book(book, current_settings(), polish_ops=None, target_version='3')
    check('pipeline', not res['error'], 'no error: %s' % (res['error'] or 'ok'))
    for step, ok, msg in res['steps']:
        print('        step %-10s %s  %s' % (step, 'ok' if ok else 'FAILED', msg[:70]))

    check('after', (epub_version(book) or '').startswith('3'),
          'upgraded to EPUB %s' % epub_version(book))

    z = zipfile.ZipFile(book)
    opf = [n for n in z.namelist() if n.endswith('.opf')][0]
    opf_text = z.read(opf).decode('utf-8', 'replace')
    check('nav', 'properties="nav"' in opf_text, 'a nav document exists after the upgrade')
    check('fix', res['image_pages'] == 1, 'the full-page image was still rewritten')
    check('svgprop', 'properties="svg"' in opf_text,
          'properties="svg" now written, since the book is EPUB 3')

    page = [n for n in z.namelist() if n.endswith('p1.xhtml')][0]
    svg = ET.fromstring(z.read(page)).find('.//{http://www.w3.org/2000/svg}svg')
    check('svgpage', svg is not None and svg.get('preserveAspectRatio') == 'xMidYMid meet',
          'the page is a correct SVG page object')

    i0 = z.infolist()[0]
    check('zip', i0.filename == 'mimetype' and i0.compress_type == 0 and z.testzip() is None,
          'mimetype first + STORED, CRCs valid')

    print('\n=== target EPUB 2 leaves the version alone ===')
    book2 = os.path.join(workdir, 'stay2.epub')
    shutil.copy(src, book2) if os.path.exists(src) else None
    if not os.path.exists(book2):
        subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                       check=True, capture_output=True, cwd=HERE)
        shutil.copy(os.path.join(HERE, 'fixtures', 'epub2.epub'), book2)
        shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)
    res2 = jobs.process_book(book2, current_settings(), polish_ops=None, target_version='2')
    check('epub2 target', (epub_version(book2) or '').startswith('2'),
          'still EPUB %s' % epub_version(book2))
    check('epub2 target', res2['image_pages'] == 1, 'image page still rewritten')
    z2 = zipfile.ZipFile(book2)
    opf2 = z2.read([n for n in z2.namelist() if n.endswith('.opf')][0]).decode('utf-8', 'replace')
    check('epub2 target', 'properties="svg"' not in opf2,
          'properties="svg" correctly NOT written for EPUB 2')


def test_polish_twice(workdir):
    """A page the layout fix has written must not give polish anything to do in the next run, or
    the book is saved once more for nothing."""
    print('\n=== polish finds nothing to do in a rebuilt page ===')
    from calibre_plugins.epub_layout_fix import jobs
    from calibre_plugins.epub_layout_fix.config import current_settings

    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    for name, entry in (('imgcover', 'front.xhtml'), ('imagename', 'p1.xhtml'),
                        ('cover', 'c0.xhtml'), ('wrappedcover', 'front.xhtml')):
        for option in ('remove_unused_css', 'remove_soft_hyphens'):
            book = os.path.join(workdir, '%s-%s.epub' % (name, option))
            shutil.copy(os.path.join(HERE, 'fixtures', name + '.epub'), book)
            after = []
            for _run in range(2):
                res = jobs.process_book(book, current_settings(), {option: True}, '3')
                with zipfile.ZipFile(book) as z:
                    after.append(z.read(entry).decode('utf-8'))
            check('twice', '<svg' in after[0] and after[1] == after[0] and not res['error'],
                  '%s, %s: %s' % (name, option, '\n'.join(difflib.unified_diff(
                      after[0].splitlines(True), after[1].splitlines(True), n=0)) or 'same page'))

    # a rebuilt page needs no CSS and no other page may use what was there for it alone
    unused = {'remove_unused_css': True, 'remove_unused_images': True}
    for name in ('anchors', 'guidecover', 'linknames', 'webpsvg'):
        for check_book in (False, True):
            book = os.path.join(workdir, name + '-unused.epub')
            shutil.copy(os.path.join(HERE, 'fixtures', name + '.epub'), book)
            runs = [jobs.process_book(book, current_settings(), unused, '3', check_book=check_book)
                    for _run in range(2)]
            check('twice', runs[0]['changed'] and not jobs.worth_saving(runs[1])
                  and not runs[1]['error'],
                  '%s, unused CSS and images, check_book=%s: the second run changes nothing: %s'
                  % (name, check_book, [(r['changed'], r['rewritten_by']) for r in runs]))

    # beautify formats these pages in the same run, and a cover is known for a repaired one after it
    for name in ('cover', 'imgcover'):
        book = os.path.join(workdir, name + '-beautified.epub')
        shutil.copy(os.path.join(HERE, 'fixtures', name + '.epub'), book)
        runs = [jobs.process_book(book, current_settings(), None, '3', beautify=True)
                for _run in range(2)]
        check('twice', [r['cover_fixed'] for r in runs] == [True, False]
              and not jobs.worth_saving(runs[1]),
              '%s, beautify: repaired once, and the second run changes nothing: %s'
              % (name, [(r['cover_fixed'], r['rewritten_by']) for r in runs]))
    shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)


def test_fonts_embedded_once(workdir):
    """For a weight that a font does not come in, calibre embeds the nearest one. It does not see in
    the next run that this one is there, and embeds it again."""
    print('\n=== polish embeds a font once ===')
    from calibre_plugins.epub_layout_fix import jobs
    from calibre_plugins.epub_layout_fix.config import current_settings

    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    src, book = os.path.join(HERE, 'fixtures', 'namedanchor.epub'), None
    after = []
    # calibre brings this font along, in normal and bold and in italics of both
    for number, style in enumerate(('normal', 'normal', 'italic')):
        src, book = book or src, os.path.join(workdir, 'fonts-%d.epub' % number)
        with zipfile.ZipFile(src) as z, zipfile.ZipFile(book, 'w') as new:
            for entry in z.infolist():
                new.writestr(entry, z.read(entry) if not entry.filename.endswith('style.css') else
                             'p { font: %s 800 1em "Liberation Serif", serif }' % style)
        res = jobs.process_book(book, current_settings(), {'embed': True}, '3')
        with zipfile.ZipFile(book) as z:
            fonts = sorted(posixpath.basename(n) for n in z.namelist() if n.endswith('.ttf'))
        after.append((fonts, jobs.worth_saving(res)))
    check('fonts', after[0][0] == ['Liberation-Serif-Bold.ttf'],
          'the nearest one is embedded: %s' % after[0][0])
    check('fonts', after[1] == (after[0][0], False),
          'the second run changes nothing: %s, %s' % after[1])
    check('fonts', after[2][0] == ['Liberation-Serif-Bold-Italic.ttf', 'Liberation-Serif-Bold.ttf'],
          'one that is not there yet is still added: %s' % after[2][0])
    shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)


def test_unpacked_copies(workdir):
    """calibre unpacks a book to work on it, and keeps that copy until the program ends. For the
    plugin that is when calibre is closed, so it has to clear up behind every stage."""
    print('\n=== nothing stays unpacked ===')
    from calibre.ptempfile import base_dir
    from calibre_plugins.epub_layout_fix import jobs
    from calibre_plugins.epub_layout_fix.config import current_settings

    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    fixtures = os.path.join(workdir, 'unpacked')
    shutil.move(os.path.join(HERE, 'fixtures'), fixtures)
    broken = os.path.join(workdir, 'not-a-book.epub')
    with open(broken, 'wb') as f:
        f.write(b'not an epub at all')

    for what, book, options in (
            ('polish', 'epub2.epub', dict(polish_ops={'upgrade_book': True}, target_version='2')),
            ('the upgrade', 'epub2.epub', dict(target_version='3')),
            ('beautify', 'svgnone.epub', dict(target_version='2', beautify=True)),
            ('a book calibre cannot open', broken, dict(target_version='3', beautify=True,
                                                        polish_ops={'upgrade_book': True}))):
        work = os.path.join(workdir, 'unpacked.epub')
        shutil.copy(os.path.join(fixtures, book), work)
        before = set(os.listdir(base_dir()))
        res = jobs.process_book(work, current_settings(), **options)
        worked = [ok for stage, ok, _msg in res['steps']]
        check('unpacked', all(worked) == (book != broken), '%s: %s' % (what, res['steps']))
        left = sorted(set(os.listdir(base_dir())) - before)
        check('unpacked', not left, '%s leaves nothing behind: %s' % (what, left))


def test_nothing_to_do(workdir):
    """calibre saves the package file, with the time, whenever it packs an EPUB 3. If that file is
    damaged, only what calibre can read of it would be left."""
    print('\n=== a stage that has nothing to do ===')
    from calibre_plugins.epub_layout_fix import fixer, jobs

    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    whole, book = os.path.join(HERE, 'fixtures', 'notes.epub'), os.path.join(workdir, 'nothing.epub')
    with zipfile.ZipFile(whole) as z:
        package = z.read('content.opf').decode('utf-8')
    for what, text in ('an EPUB 3', package), ('a damaged one', package.partition('</spine>')[0]):
        fixer.write_epub(whole, book, {'content.opf': text})
        with open(book, 'rb') as f:
            before = f.read()
        ok, msg, changed = jobs.run_polish(book, {'upgrade_book': True})
        with open(book, 'rb') as f:
            check('nothing', ok and not changed and f.read() == before,
                  '%s stays as it is: %s' % (what, msg))
    shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)


def test_metadata_for_jacket(workdir):
    """calibre writes the metadata for a book jacket into the book in another form each time. That
    alone must not get the book saved, whatever they consist of."""
    print('\n=== metadata for a book jacket ===')
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.ebooks.metadata.opf2 import metadata_to_opf
    from calibre_plugins.epub_layout_fix import jobs

    def opf(cycle, index):
        """A book in a library with a column of its own for a second series"""
        mi = Metadata('Title', ['First Author', 'Second Author'])
        mi.uuid = mi.application_id = '1a2b3c4d-0000-4000-8000-000000000000'
        mi.series, mi.series_index, mi.tags, mi.comments = 'Series', 2.5, ['b', 'a'], '<p>Text</p>'
        mi.set_user_metadata('#cycle', {
            'name': 'Cycle', 'label': 'cycle', 'datatype': 'series', 'is_multiple': {}, 'display': {},
            'kind': 'field', 'is_custom': True, '#value#': cycle, '#extra#': index})
        path, data = os.path.join(workdir, 'library.opf'), metadata_to_opf(mi)
        with open(path, 'wb') as f:
            f.write(data if isinstance(data, bytes) else data.encode('utf-8'))
        return path

    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    for name in 'epub2.epub', 'notes.epub':
        book = os.path.join(workdir, 'jacket.epub')
        shutil.copy(os.path.join(HERE, 'fixtures', name), book)
        runs = [jobs.run_polish(book, {'jacket': True}, opf_path=opf(*cycle))
                for cycle in (('Cycle', 1.0), ('Cycle', 1.0), ('Cycle', 2.0), ('Cycle', 2.0))]
        check('jacket', all(ok for ok, _msg, _changed in runs)
              and [changed for _ok, _msg, changed in runs] == [True, False, True, False],
              '%s is new, the same, moved within its cycle, the same: %s' % (name, runs))
    shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)


def test_failed_packing(workdir):
    """If calibre cannot pack a book, on a full disk for example, that costs the stage and not the
    book."""
    print('\n=== a stage that cannot pack the book ===')
    from calibre.ebooks import tweak
    from calibre_plugins.epub_layout_fix import fixer, jobs
    from calibre_plugins.epub_layout_fix.config import current_settings

    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    folder = os.path.join(workdir, 'packing')
    os.makedirs(folder)
    book = os.path.join(folder, 'book.epub')
    shutil.copy(os.path.join(HERE, 'fixtures', 'epub2.epub'), book)
    shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)

    def half(_unpacked, packed):
        with open(packed, 'wb') as f:
            f.write(b'half a book')
        raise OSError('no space left')

    real, tweak.zip_rebuilder = tweak.zip_rebuilder, half
    try:
        res = jobs.process_book(book, current_settings(), {'remove_unused_css': True}, '3',
                                beautify=True)
    finally:
        tweak.zip_rebuilder = real
    check('packing', len(jobs.failed_stages(res)) == 3 and 'no space left' in str(res['steps']),
          'polish, the upgrade and beautify fail: %s' % res['steps'])
    left = fixer.analyze_epub(book, current_settings())
    check('packing', res['changed'] and not left.changed and not left.error,
          'the book is repaired without them: %s' % (res['error'] or 'yes'))
    check('packing', os.listdir(folder) == ['book.epub'],
          'and nothing is left beside it: %s' % os.listdir(folder))


def test_convert(workdir, sources):
    print('\n=== convert -> polish -> fix on real books ===')
    from calibre_plugins.epub_layout_fix import jobs
    from calibre_plugins.epub_layout_fix.config import current_settings

    for src in sources:
        name = os.path.basename(src)
        out = os.path.join(workdir, os.path.splitext(name)[0] + '.epub')
        res = jobs.process_book(out, current_settings(),
                                polish_ops={'upgrade_book': True},
                                target_version='3', convert_from=src)
        ok = not res['error']
        check('convert', ok, '%s -> %s' % (name, res['error'] or 'ok'))
        if not ok:
            continue
        for step, sok, msg in res['steps']:
            print('        step %-10s %s  %s' % (step, 'ok' if sok else 'FAILED', msg[:70]))
        check('convert', (epub_version(out) or '').startswith('3'),
              '%s is EPUB %s' % (name, epub_version(out)))
        z = zipfile.ZipFile(out)
        check('convert', z.testzip() is None and z.infolist()[0].filename == 'mimetype',
              '%s: archive sound' % name)


def test_metadata(workdir):
    """The library's metadata must reach the converted book.

    Without a ``read_metadata_from_opf`` recommendation the output keeps whatever the source file
    had embedded, which showed up as the author appearing in sort form ("Rowling, J.K."), the
    file-as refinement reading "Unknown", multi-author order flipped, and the calibre identifier
    that ties the file back to its library record missing altogether.
    """
    print('\n=== library metadata survives the conversion ===')
    from calibre.customize.conversion import OptionRecommendation
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.ebooks.metadata.opf2 import metadata_to_opf

    from calibre_plugins.epub_layout_fix import jobs
    from calibre_plugins.epub_layout_fix.config import current_settings

    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    src = os.path.join(workdir, 'meta-src.epub')
    shutil.copy(os.path.join(HERE, 'fixtures', 'epub2.epub'), src)
    shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)

    mi = Metadata('The Copper Gauntlet', ['Cassandra Clare', 'Holly Black'])
    mi.author_sort = 'Clare, Cassandra & Black, Holly'
    mi.title_sort = 'Copper Gauntlet, The'
    mi.uuid = '11111111-2222-3333-4444-555555555555'
    mi.set_identifiers({'mobi-asin': 'B00TEST123'})
    mi.cover = None
    mi.cover_data = (None, None)

    opf_path = os.path.join(workdir, 'meta.opf')
    data = metadata_to_opf(mi)
    with open(opf_path, 'wb') as f:
        f.write(data if isinstance(data, bytes) else data.encode('utf-8'))

    out = os.path.join(workdir, 'meta-out.epub')
    res = jobs.process_book(
        out, current_settings(), polish_ops=None, target_version='3', convert_from=src,
        recommendations=[('read_metadata_from_opf', opf_path, OptionRecommendation.HIGH)])
    check('metadata', not res['error'], 'converted: %s' % (res['error'] or 'ok'))
    if res['error']:
        return

    z = zipfile.ZipFile(out)
    opf = z.read([n for n in z.namelist() if n.endswith('.opf')][0]).decode('utf-8', 'replace')
    z.close()

    creators = re.findall(r'<dc:creator[^>]*>([^<]*)</dc:creator>', opf)
    check('metadata', creators[:2] == ['Cassandra Clare', 'Holly Black'],
          'authors in display form and original order: %s' % creators)
    check('metadata', 'Clare, Cassandra &amp; Black, Holly' in opf or
                      'Clare, Cassandra & Black, Holly' in opf,
          'author sort carried across, not "Unknown"')
    check('metadata', 'Unknown' not in re.findall(r'property="file-as">([^<]*)<', opf),
          'no file-as reads "Unknown": %s' % re.findall(r'property="file-as">([^<]*)<', opf))
    check('metadata', mi.uuid in opf, 'the library uuid survives (%s)' % mi.uuid)
    check('metadata', 'B00TEST123' in opf, 'the mobi-asin identifier survives')


def test_cover_overrides(workdir):
    """The cover has to end up immune to the book's own stylesheet."""
    print('\n=== cover page overrides ===')
    from calibre_plugins.epub_layout_fix import fixer

    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    book = os.path.join(workdir, 'cover.epub')
    shutil.copy(os.path.join(HERE, 'fixtures', 'svgnone.epub'), book)
    shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)

    settings = dict(fixer.DEFAULT_SETTINGS)
    res = fixer.fix_epub(book, settings)
    check('cover', not res.error and not res.problems,
          'fixed: %s' % (res.error or res.problems or 'ok'))

    z = zipfile.ZipFile(book)
    pages = [n for n in z.namelist() if n.lower().endswith(('.xhtml', '.html'))]
    marked = [n for n in pages if fixer.COVER_MARKER in z.read(n).decode('utf-8', 'replace')]
    if not marked:
        print('        (no cover page in this fixture - nothing to check)')
        z.close()
        return
    text = z.read(marked[0]).decode('utf-8', 'replace')
    z.close()
    for want in ('width: auto !important', 'height: 100% !important', 'margin: 0 !important'):
        check('cover', want in text, 'cover carries %r' % want)
    check('cover', text.count(fixer.COVER_MARKER) == 2,
          'the block is delimited at both ends so a re-run replaces it whole')

    # and a second run must be a no-op
    again = fixer.fix_epub(book, settings)
    check('cover', not again.changed, 'a second run changes nothing (idempotent)')


def test_beautify(workdir):
    """Beautify must tidy the markup without changing what the reader shows.

    calibre's pretty_all only re-indents an element when every child is a block tag with a
    whitespace-only tail, so inline content must come through untouched - injecting whitespace
    inside a run of inline elements would add visible spaces.
    """
    print('\n=== beautify all files ===')
    from calibre_plugins.epub_layout_fix import jobs
    from calibre_plugins.epub_layout_fix.config import current_settings

    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    book = os.path.join(workdir, 'pretty.epub')
    shutil.copy(os.path.join(HERE, 'fixtures', 'dangling.epub'), book)
    shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)

    z = zipfile.ZipFile(book)
    before = {n: z.read(n).decode('utf-8', 'replace')
              for n in z.namelist() if n.endswith('.xhtml')}
    z.close()

    res = jobs.process_book(book, current_settings(), polish_ops=None, target_version='3',
                            beautify=True)
    check('beautify', not res['error'], 'pipeline ok: %s' % (res['error'] or 'yes'))
    step = dict((s, ok) for s, ok, _m in res['steps'])
    check('beautify', step.get('beautify') is True, 'the beautify stage ran and succeeded')

    z = zipfile.ZipFile(book)
    after = {n: z.read(n).decode('utf-8', 'replace')
             for n in z.namelist() if n.endswith('.xhtml')}

    grew = [n for n in before if n in after
            and after[n].count('\n') > before[n].count('\n')]
    check('beautify', grew, 'markup was re-indented (%d file(s))' % len(grew))

    # the inline anchors in the nav must stay on their own line, not be exploded
    nav = after.get('nav.xhtml', '')
    check('beautify', '<li><a href="p1.xhtml">Chapter One</a></li>' in nav.replace('\n  ', ''),
          'inline content is not broken apart')

    for n, t in after.items():
        try:
            ET.fromstring(t.encode('utf-8'))
        except ET.ParseError as e:
            check('beautify', False, '%s not well-formed after beautify: %s' % (n, e))

    i0 = z.infolist()[0]
    check('beautify', i0.filename == 'mimetype' and i0.compress_type == 0 and z.testzip() is None,
          'archive still sound')
    z.close()

    # and the repairs still applied on top
    check('beautify', res['dead_links'] >= 1,
          'the dead reference was still removed (%d)' % res['dead_links'])
    check('beautify', res['image_pages'] >= 1,
          'the full-page image was still rewritten (%d)' % res['image_pages'])


def main():
    sources = [a for a in sys.argv[1:] if os.path.isfile(a)]
    workdir = tempfile.mkdtemp(prefix='eplf-pipeline-')
    try:
        test_upgrade(workdir)
        test_metadata(workdir)
        test_cover_overrides(workdir)
        test_beautify(workdir)
        test_polish_twice(workdir)
        test_fonts_embedded_once(workdir)
        test_unpacked_copies(workdir)
        test_nothing_to_do(workdir)
        test_metadata_for_jacket(workdir)
        test_failed_packing(workdir)
        if sources:
            test_convert(workdir, sources)
        else:
            print('\n=== conversion test SKIPPED (pass source books as arguments) ===')
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    print('\n%d failure(s)' % len(FAILURES))
    for f in FAILURES:
        print('   !!', f)
    return 1 if FAILURES else 0


if __name__ == '__main__':
    sys.exit(main())
