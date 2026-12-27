#!/usr/bin/env python3
"""The stage that corrects what calibre's *Check book* finds, judged by Check book itself.

    calibre-debug tests/test_check_book.py

Every book here is built with the faults first. That Check book finds them in the book as it was is
part of each test, or finding none of them afterwards would prove nothing.
"""

import contextlib
import io
import os
import posixpath
import re
import shutil
import sys
import tempfile
import zipfile
from collections import Counter
from urllib.parse import unquote
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES = []


def check(name, cond, msg):
    print(('  PASS  ' if cond else '  FAIL  ') + '%-14s %s' % (name, msg))
    if not cond:
        FAILURES.append('%s: %s' % (name, msg))


def findings(path):
    """What Check book finds in a book, and how often."""
    from calibre.ebooks.oeb.polish.check.main import run_checks
    from calibre.ebooks.oeb.polish.container import get_container
    from calibre.utils.logging import Log
    return Counter(type(error).__name__
                   for error in run_checks(get_container(path, Log(), tweak_mode=True)))


def content(path):
    """The files of a book, without the time at which calibre has packed it."""
    with zipfile.ZipFile(path) as z:
        return {name: re.sub(rb'(property="dcterms:modified"[^>]*>)[^<]*', rb'\1', z.read(name))
                for name in z.namelist()}


def links(path):
    """What the links of a book say, each with what there is to read where it leads."""
    trees = {name: ET.fromstring(data) for name, data in content(path).items()
             if name.endswith(('.xhtml', '.html', '.xml', '.ncx'))}
    found = []
    for name, root in trees.items():
        for el in root.iter():
            href = el.get('href') or el.get('src')
            if el.tag.rpartition('}')[2] not in ('a', 'content') or not href:
                continue
            target, _hash, place = unquote(href).partition('#')
            page = trees.get(posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
                             if target else name)
            if page is not None and place:
                page = next((e for e in page.iter() if e.get('id') == place), None)
            found.append((''.join(el.itertext()),
                          None if page is None else ' '.join(''.join(page.itertext()).split())))
    return sorted(found)


def process(book, **options):
    from calibre_plugins.epub_layout_fix import jobs
    from calibre_plugins.epub_layout_fix.config import current_settings
    return jobs.process_book(book, current_settings(), **dict({'check_book': True}, **options))


def faults(tmp):
    """A book with the faults that calibre can correct by itself."""
    from make_fixtures import CSS, build, epub_page, opf, page, png
    ncx = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><navMap>\n'
           '  <navPoint id="one" playOrder="1"><navLabel><text>One</text></navLabel>'
           '<content src="p1.xhtml"/></navPoint>\n</navMap></ncx>\n')
    built = build('faults.epub', {
        'style.css': CSS,
        'a.png': png(300, 200),
        'b.jpg': png(300, 200),
        'toc.ncx': ncx,
        'nav.xhtml': epub_page('<nav epub:type="toc"><ol>\n'
                               '  <li><a href="p1.xhtml">One</a></li>\n</ol></nav>'),
        'p1.xhtml': page('<h1>One</h1>\n<p aria-describedby="nobody">Two pictures: '
                         '<img src="A.png" alt="a"/> <img src="b.jpg" alt="b"/></p>'),
        'content.opf': opf('3.0', [('nav', 'nav.xhtml', 'application/xhtml+xml', 'nav'),
                                   ('p1', 'p1.xhtml', 'application/xhtml+xml'),
                                   ('css', 'style.css', 'text/css'),
                                   ('ncx', 'toc.ncx', 'application/x-dtbncx+xml'),
                                   ('img', 'a.png', 'image/x-png'),
                                   ('jpg', 'b.jpg', 'image/png')], ['p1', 'jpg']).replace(
            '</metadata>', '  <meta content="img" name="cover"/>\n  </metadata>')})
    return shutil.move(built, os.path.join(tmp, 'faults.epub'))


def made_of(tmp, name, files):
    """An EPUB 3 of some files. Its contents lead to every page."""
    from make_fixtures import CSS, build, epub_page, opf
    types = {'.css': 'text/css', '.jpg': 'image/jpeg', '.ncx': 'application/x-dtbncx+xml',
             '.png': 'image/png', '.svg': 'image/svg+xml', '.xhtml': 'application/xhtml+xml'}
    pages = [n for n in files if n.endswith('.xhtml')]
    files = dict(files, **{'style.css': CSS, 'nav.xhtml': epub_page(
        '<nav epub:type="toc"><ol>\n%s</ol></nav>'
        % ''.join('  <li><a href="%s">%s</a></li>\n' % (n, n) for n in pages))})
    items = [(n, n, types[posixpath.splitext(n)[1]]) + (('nav',) if n == 'nav.xhtml' else ())
             for n in files]
    return shutil.move(build(name, dict(files, **{'content.opf': opf('3.0', items, pages)})),
                       os.path.join(tmp, name))


def dead_links(tmp):
    """A book with links to files and places that it does not have, in all files that hold links."""
    from make_fixtures import CSS, build, epub_page, opf, page

    def point(label, src, inside=''):
        return ('<navPoint id="%s" playOrder="0"><navLabel><text>%s</text></navLabel>'
                '<content src="%s"/>%s</navPoint>' % (label.lower(), label, src, inside))
    ncx = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><navMap>\n'
           + point('Cover', 'gone.xhtml') + point('One', 'p1.xhtml#gone')
           + point('Part', 'gone.xhtml', point('Two', 'p2.xhtml#two') + point('None', 'gone.xhtml'))
           + '\n</navMap><pageList><navLabel><text>Pages</text></navLabel>'
           '<pageTarget id="i" value="1" playOrder="0" type="normal"><navLabel><text>1</text>'
           '</navLabel><content src="gone.xhtml#i"/></pageTarget></pageList></ncx>\n')
    built = build('deadlinks.epub', {
        'style.css': CSS + '.map { background: #ffffff url(gone.png) no-repeat }\n',
        'toc.ncx': ncx,
        'nav.xhtml': epub_page('<nav epub:type="toc"><ol>\n'
                               '  <li><a href="p1.xhtml#gone">One</a></li>\n'
                               '  <li><a href="p2.xhtml#two">Two</a></li>\n</ol></nav>'),
        'p1.xhtml': page('<p>To <a href="p2.xhtml#gone">chapter two</a>, or <a href="#gone">down'
                         '</a>. <img src="gone.png" alt=""/>A map.</p>\n'
                         '<p>See <a href="p2.xhtml#t%77o">below</a>.</p>\n'
                         '<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"><image '
                         'xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="gone.jpg" '
                         'width="9" height="9"/></svg>'),
        'p2.xhtml': page('<p style="color: red; background: url(gone.png)">Chapter two.</p>\n'
                         '<p id="two" style="background: url(gone.png)">The end.</p>',
                         '<style>p { background: url(gone.png) }</style>'),
        'content.opf': opf('3.0', [('nav', 'nav.xhtml', 'application/xhtml+xml', 'nav'),
                                   ('p1', 'p1.xhtml', 'application/xhtml+xml'),
                                   ('p2', 'p2.xhtml', 'application/xhtml+xml'),
                                   ('css', 'style.css', 'text/css'),
                                   ('ncx', 'toc.ncx', 'application/x-dtbncx+xml')],
                           ['p1', 'p2']).replace('<spine>', '<spine toc="ncx">').replace(
            '</package>', '  <guide><reference type="toc" href="gone.xhtml" title="Contents"/>'
            '<reference type="text" href="p2.xhtml#gone" title="Start"/></guide>\n</package>')})
    return shutil.move(built, os.path.join(tmp, 'deadlinks.epub'))


def awkward(tmp):
    """A book with files and ids whose names are not as they should be. The page map names some of
    them, and calibre would not change it along with them."""
    from make_fixtures import CSS, build, epub_page, opf, page, png
    built = build('awkward.epub', {
        'style.css': CSS + '#\\31 a { color: red }\n#twice { color: green }\n'
                           '.map { background: url("Karte%20%C3%BC.png") }\n',
        'Karte \xfc.png': png(300, 200),
        'Karte_u.png': png(200, 300),
        'map.xml': '<page-map xmlns="http://www.idpf.org/2007/opf">'
                   '<page name="1" href="part%20three.xhtml#3c"/></page-map>',
        'nav.xhtml': epub_page('<nav epub:type="toc"><ol>\n'
                               '  <li><a href="part%20one.xhtml#1a">One</a></li>\n'
                               '  <li><a href="two.xml#2%C3%BC">Two</a></li>\n'
                               '  <li><a href="part%20three.xhtml#3c">Three</a></li>\n'
                               '  <li><a href="four.html">Four</a></li>\n</ol></nav>'),
        'part one.xhtml': page('<h1 id="1a">One</h1>\n<p class="map">Two maps: '
                               '<img src="Karte%20%C3%BC.png" alt="a"/> '
                               '<img src="Karte_u.png" alt="b"/></p>\n'
                               '<p id="twice">Both are</p>\n<p id="twice">green.</p>'),
        'two.xml': page('<p>As in <a href="part%20one.xhtml#1a">one</a>.</p>\n'
                        '<p id="same">Alike,</p>\n<p id="same">but not in green.</p>\n'
                        '<p id="2\xfc">See <a href="#same">above</a>.</p>'),
        'part three.xhtml': page('<p id="3c">Three.</p>'),
        'four.html': page('<p>Four.</p>'),
        'The book.opf': opf('3.0', [('nav', 'nav.xhtml', 'application/xhtml+xml', 'nav'),
                                   ('p1', 'part%20one.xhtml', 'application/xhtml+xml'),
                                   ('p2', 'two.xml', 'application/xhtml+xml'),
                                   ('p3', 'part%20three.xhtml', 'application/xhtml+xml'),
                                   ('p4', 'four.html', 'text/html'),
                                   ('css', 'style.css', 'text/css'),
                                   ('map', 'map.xml', 'application/oebps-page-map+xml'),
                                   ('a', 'Karte%20%C3%BC.png', 'image/png'),
                                   ('a', 'Karte_u.png', 'image/png')], ['p1', 'p2', 'p3', 'p4'])})
    return shutil.move(built, os.path.join(tmp, 'awkward.epub'))


def check_names(tmp):
    print('\n=== names of files and ids ===')
    from make_fixtures import png
    book = awkward(tmp)
    before, led_to = findings(book), links(book)
    check('before', before == {'EscapedName': 4, 'MimetypeMismatch': 2, 'BadSpineMime': 1,
                               'InvalidId': 3, 'DuplicateId': 3, 'BadDestinationFragment': 1,
                               'Unmanifested': 1},
          'names that are not as they should be: %s' % dict(before))
    res = process(book)
    after, files = findings(book), content(book)
    check('names', not res['error'] and after == {'EscapedName': 1, 'InvalidId': 1, 'DuplicateId': 1},
          'one of each is left: %s, %s' % (dict(after), res['error'] or res['steps']))
    check('names', b'part%20three.xhtml#3c' in files['map.xml'] and 'part three.xhtml' in files
          and b'id="3c"' in files['part three.xhtml'], 'what the page map names keeps its name')
    check('names', files['part_one.xhtml'].count(b'id="twice"') == 2,
          'and so do two elements that look as they do because of their id')
    check('names', links(book) == led_to, 'every link leads where it did: %s' % links(book))
    check('names', 'two.xhtml' in files and 'four.html' in files
          and b'href="four.html" media-type="application/xhtml+xml"' in files['The_book.opf'],
          'a page is named like one, or its entry says that it is one: %s' % sorted(files))

    page, css = files['part_one.xhtml'].decode(), files['style.css'].decode()
    shown = [files.get(src) for src in re.findall(r'<img src="([^"]*)"', page)]
    check('names', shown == [png(300, 200), png(200, 300)], 'the page shows the pictures it did')
    url = re.search(r'url\("?([^")]*)', css).group(1)
    check('names', files.get(url) == png(300, 200), 'and so does the stylesheet: %s' % url)
    red = re.search(r'#(\S+) *\{\s*color: red', css).group(1)
    check('names', '<h1 id="%s">' % red in page, 'which means the same heading: %s' % red)


def leftovers(tmp, cover=''):
    """A book with files that nothing refers to, and some for which it only looks that way."""
    from make_fixtures import CSS, build, epub_page, opf, page, png, svg_img
    xhtml = 'application/xhtml+xml'
    files = {
        'style.css': CSS + '.nobody { background: url("pattern.png") }\n',
        'old.css': CSS,
        'nav.xhtml': epub_page('<nav epub:type="toc"><ol>\n'
                               '  <li><a href="p1.xhtml">One</a></li>\n</ol></nav>'),
        'p1.xhtml': page('<p>One, from <a href="http://example.com/">example.com</a>. There is <a '
                         'href="hidden.xhtml">more</a>. <img src="shown.png" alt="a"/></p>'),
        'drawing.svg': svg_img(9, 9).replace(b'</svg>', b'<image xmlns:xlink="http://www.w3.org/1999/'
                                             b'xlink" xlink:href="drawn.png"/></svg>'),
        'hidden.xhtml': page('<p>More.</p>'),
        # two pages that nothing else has a link to
        'oldcover.xhtml': page('<p>The best book. <img src="best.png" alt="b"/> <a href="toc.xhtml">'
                               'Contents</a></p>').replace('style.css', 'old.css'),
        'toc.xhtml': page('<p>Contents: <a href="oldcover.xhtml">Cover</a> <a href="p1.xhtml">%s</a>'
                          '</p>' % ('A long title. ' * 30)),
        'letter.xhtml': page('<p>%s</p>\n<p><img src="letter.png" alt="c"/></p>' % ('To you. ' * 40)),
        'regions.xhtml': epub_page('<nav epub:type="region-based"><ol><li><a href="p1.xhtml">1</a>'
                                   '</li></ol></nav>'),
        'first.xhtml': page('<p>First.</p>'), 'second.xhtml': page('<p>Second.</p>'),
        'data.bin': b'data', 'example.com': b'example.com'}
    pictures = ['best', 'cover', 'drawn', 'instead', 'letter', 'logo', 'pattern']
    files.update({'%s.png' % name: png(9, 9) for name in pictures + ['shown']})
    items = [('nav', 'nav.xhtml', xhtml, 'nav'), ('css', 'style.css', 'text/css'),
             ('old', 'old.css', 'text/css'), ('svg', 'drawing.svg', 'image/svg+xml'),
             ('data', 'data.bin', 'application/octet-stream'),
             ('regions', 'regions.xhtml', xhtml, 'data-nav'),
             ('two', 'first.xhtml', xhtml), ('two', 'second.xhtml', xhtml)]
    items += [(name, name + '.xhtml', xhtml)
              for name in ('p1', 'hidden', 'oldcover', 'toc', 'letter')]
    items += [(name + '-png', name + '.png', 'image/png') for name in pictures]
    files['content.opf'] = opf('3.0', items, ['p1', 'two', 'svg', 'data']).replace(
        'application/octet-stream"', 'application/octet-stream" fallback="instead-png"').replace(
        '</metadata>', cover + '</metadata>')
    return shutil.move(build('leftovers.epub', files), os.path.join(tmp, 'leftovers.epub'))


def check_leftovers(tmp):
    print('\n=== files that nothing refers to ===')
    book = leftovers(tmp)
    before, files, led_to = findings(book), set(content(book)), links(book)
    check('before', before == {'UnreferencedResource': 8, 'UnreferencedDoc': 6, 'Unmanifested': 3,
                               'BadSpineMime': 2, 'DuplicateId': 1},
          'files that calibre finds superfluous or not listed: %s' % dict(before))
    res = process(book)
    after, gone = findings(book), files - set(content(book))
    check('leftovers', gone == {'old.css', 'logo.png', 'oldcover.xhtml', 'best.png', 'toc.xhtml',
                                'example.com'},
          'nobody ever sees these, so they are gone: %s, %s' % (sorted(gone),
                                                               res['error'] or res['steps']))
    # A drawing that is a page of the book, the picture in it, one that a reader may show instead of
    # something else, a page with a link to it, one that tells readers of comics about the panels, one
    # that has the id of another page, and one with a text that no reader shows, but that somebody has
    # written, with its picture. And what is called a cover may be the one of a book that does not say
    # which it is.
    check('leftovers', after == {'UnreferencedResource': 5, 'UnreferencedDoc': 4, 'BadSpineMime': 2,
                                 'DuplicateId': 1, 'Unmanifested': 1},
          'the others are only said to be: %s' % dict(after))
    check('leftovers', b'href="shown.png"' in content(book)['content.opf'],
          'a picture that is shown but not listed is listed now')
    check('leftovers', [link for link in links(book) if link in led_to] == links(book),
          'every link leads where it did: %s' % links(book))
    check('leftovers', not process(book)['rewritten_by'], 'another run has nothing to do')

    book = leftovers(tmp, '<meta name="cover" content="logo-png"/>')
    ops = {'remove_unused_css': True}
    process(book, polish_ops=ops)
    left = set(content(book))
    check('leftovers', 'logo.png' in left and 'cover.png' not in left, 'the cover of a book stays')
    check('leftovers', 'pattern.png' not in left,
          'a picture goes together with the rule that used it')
    check('leftovers', not process(book, polish_ops=ops)['rewritten_by'],
          'and another run has nothing to do either')


def broken_package(tmp, identifier=''):
    """A book with a package file in which almost everything is wrong that can be."""
    from make_fixtures import CSS, build, epub_page, page, png
    point = ('<navPoint id="same"><navLabel><text>%s</text></navLabel><content src="%s.xhtml"/>'
             '</navPoint>')
    return shutil.move(build('package.epub', {
        'style.css': CSS, 'front.png': png(9, 12), 'a.png': png(9, 9), 'b.png': png(9, 9),
        'data.bin': b'data',
        'toc.ncx': '<?xml version="1.0" encoding="utf-8"?>\n<ncx xmlns="http://www.daisy.org/z3986/'
                   '2005/ncx/" version="2005-1"><navMap>%s%s</navMap></ncx>\n'
                   % (point % ('One', 'p1'), point % ('Two', 'p2')),
        'nav.xhtml': epub_page('<nav epub:type="toc"><ol>\n'
                               '  <li><a href="p1.xhtml">One</a></li>\n</ol></nav>'),
        'cover.xhtml': page('<p><img src="front.png" alt="Cover"/></p>'),
        'p1.xhtml': page('<p>One. <img src="a.png" alt="a"/> <img src="b.png" alt="b"/></p>'),
        'p2.xhtml': page('<p>Two, and see the <a href="notes.xhtml">notes</a>.</p>'),
        'notes.xhtml': page('<p>Notes.</p>'),
        'content.opf': '''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title id="1 title">Fixture</dc:title>
    <dc:language>en</dc:language>
    <dc:identifier id=""/>%s
    <meta refines="#1 title" property="title-type">main</meta>
    <meta name="cover" content="front.png"/>
    <meta name="cover" content="nobody"/>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>
    <item id="p1" href="p1.xhtml" media-type="application/xhtml+xml"/>
    <item id="p1 again" href="p1.xhtml" media-type="application/xhtml+xml"/>
    <item id="2nd" href="p2.xhtml" media-type="application/xhtml+xml"/>
    <item id="notes" href="notes.xhtml" media-type="application/xhtml+xml"/>
    <item id="gone" href="gone.xhtml" media-type="application/xhtml+xml"/>
    <item id="nothing" media-type="application/xhtml+xml"/>
    <item id="" href="style.css" media-type="text/css"/>
    <item id="1.png" href="front.png" media-type="image/png"/>
    <item id="a" href="a.png" media-type="image/png"/>
    <item id="a" href="b.png" media-type="image/png"/>
    <item id="data" href="data.bin" media-type="application/octet-stream" fallback="1.png"/>
    <item id="web" href="http://example.com/a.mp3" media-type="audio/mpeg"/>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
  </manifest>
  <spine toc="nobody">
    <itemref idref="cover" linear="no"/>
    <itemref idref="p1 again"/>
    <itemref idref="nobody"/>
    <itemref idref="gone"/>
    <itemref idref="nothing"/>
    <itemref idref="2nd"/>
    <itemref idref="2nd"/>
    <itemref idref="notes" linear="no"/>
  </spine>
</package>
''' % identifier}), os.path.join(tmp, 'package.epub'))


def check_package(tmp):
    print('\n=== the package file ===')
    isbn = 'urn:isbn:9780000000002'
    book = broken_package(tmp, '<dc:identifier>%s</dc:identifier>' % isbn)
    before, led_to = findings(book), links(book)
    check('before', set(before) == {
        'DanglingLink', 'DuplicateHref', 'DuplicateId', 'EmptyID', 'EmptyIdentifier',
        'IncorrectCover', 'IncorrectIdref', 'IncorrectToc', 'InvalidId', 'MissingHref',
        'MultipleCovers', 'NoHref', 'NoUID', 'NonLinearItems', 'Unmanifested'},
        'all sorts of errors: %s' % dict(before))
    res = process(book)
    after, files = findings(book), content(book)
    check('package', after == {'MissingHref': 1, 'NonLinearItems': 1},
          'a file on the web and a page that is off the path on purpose are left: %s, %s'
          % (dict(after), res['error'] or res['steps']))
    root = ET.fromstring(files['content.opf'])

    def every(tag):
        return [el for el in root.iter() if el.tag.rpartition('}')[2] == tag]
    files_by_id = {el.get('id'): el.get('href') for el in every('item')}
    check('package', len(files_by_id) == len(every('item')) == 12
          and all(re.match(r'[a-zA-Z][\w.-]*$', i or '') for i in files_by_id),
          'every file has an entry with an id of its own: %s' % files_by_id)
    spine = [(files_by_id.get(el.get('idref')), el.get('linear')) for el in every('itemref')]
    check('package', spine == [('cover.xhtml', None), ('p1.xhtml', None), ('p2.xhtml', None),
                               ('notes.xhtml', 'no')], 'the book begins with its cover: %s' % spine)
    check('package', files_by_id.get(every('spine')[0].get('toc')) == 'toc.ncx',
          'the spine names the toc.ncx')
    covers = [files_by_id.get(el.get('content')) for el in every('meta') if el.get('name') == 'cover']
    check('package', covers == ['front.png'], 'one cover, and it is there: %s' % covers)
    fallback = [files_by_id.get(el.get('fallback')) for el in every('item') if el.get('fallback')]
    check('package', fallback == ['front.png'], 'a file has the fallback it had: %s' % fallback)
    check('package', ['#' + el.get('id') for el in every('title')]
          == [el.get('refines') for el in every('meta') if el.get('refines')],
          'and the title what is said about it')
    check('package', [(el.get('id'), el.text) for el in every('identifier')]
          == [(root.get('unique-identifier'), isbn)], 'the ISBN is what identifies the book')
    points = re.findall(rb'navPoint id="([^"]*)"', files['toc.ncx'])
    check('package', len(set(points)) == 2,
          'the entries of the toc.ncx have different ids: %s' % points)
    check('package', links(book) == led_to, 'every link leads where it did')
    check('package', not process(book)['rewritten_by'], 'another run has nothing to do')

    book = broken_package(tmp)
    process(book)
    uid = re.findall(rb'<dc:identifier id="[^"]+">(urn:uuid:[0-9a-f-]{36})<',
                     content(book)['content.opf'])
    check('package', len(uid) == 1 and 'NoUID' not in findings(book),
          'a book that nothing identifies gets a number: %s' % uid)


def two_covers(tmp, body, name='cover.xhtml', place=' linear="no"', front='art.png', more=''):
    """A book that begins with its cover and has another page for it, which its contents lead to."""
    from make_fixtures import CSS, build, epub_page, opf, page, png
    xhtml, old, art = 'application/xhtml+xml', posixpath.splitext(name)[0], png(600, 900)
    files = {
        'style.css': CSS, 'art.png': art, 'other.png': png(601, 900), 'again.png': art,
        'titlepage.xhtml': page('<div><img src="%s" alt="Cover"/></div>' % front).replace(
            '<title>p<', '<title>Front<'),
        'p1.xhtml': page('<p>One. Here is the <a href="%s#top">cover</a>.%s</p>' % (name, more)),
        name: page(body),
        'nav.xhtml': epub_page('<nav epub:type="toc"><ol>\n  <li><a href="%s">Cover</a></li>\n'
                               '  <li><a href="p1.xhtml">One</a></li>\n</ol></nav>\n'
                               '<nav epub:type="landmarks"><ol>\n  <li><a epub:type="cover" '
                               'href="titlepage.xhtml">The cover</a></li>\n</ol></nav>' % name)}
    for picture in 'other.png', 'again.png':
        if picture not in body + front:
            del files[picture]
    items = [('nav', 'nav.xhtml', xhtml, 'nav'), ('css', 'style.css', 'text/css'),
             ('front', 'titlepage.xhtml', xhtml), ('p1', 'p1.xhtml', xhtml), ('old', name, xhtml)]
    items += [(n[:-4], n, 'image/png') for n in files if n.endswith('.png')]
    entry = '    <itemref idref="old"%s/>\n'
    files['content.opf'] = opf('3.0', items, ['front', 'p1', 'old']).replace(
        entry % '', entry % place if place else '').replace(
        '</metadata>', '  <meta name="cover" content="art"/>\n  </metadata>').replace(
        '</package>', '  <guide>\n    <reference type="cover" title="Cover" href="titlepage.xhtml"/>'
                      '\n  </guide>\n</package>')
    return shutil.move(build('covers.epub', files), os.path.join(tmp, old + 's.epub'))


def check_two_covers(tmp):
    print('\n=== a second page for the cover ===')
    from calibre_plugins.epub_layout_fix import jobs
    same = '<div><img src="art.png" alt="Cover"/></div>'
    gone = '<p id="top"><img src="gone.png" alt="Cover"/></p>'
    copy = ('<div><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            'viewBox="0 0 600 900"><title>Cover</title><image width="600" height="900" '
            'xlink:href="again.png"/></svg></div>')
    for what, body, options in (
            ('with the same picture', same, {}), ('with a copy of it', copy, {}),
            ('without its picture', gone, {}), ('not in the reading order', same, {'place': ''}),
            ('without its picture and not in the reading order', gone, {'place': ''})):
        book = two_covers(tmp, body, **options)
        res = process(book)
        files, found = content(book), links(book)
        check('covers', 'cover.xhtml' not in files and 'again.png' not in files and not res['left'],
              'a page %s is gone: %s, %s' % (what, res['left'], res['error'] or res['steps']))
        to_cover = [place for text, place in found if text.lower().endswith('cover')]
        check('covers', len(to_cover) == 3 and all((p or '').startswith('Front') for p in to_cover),
              'what led there leads to the cover at the start: %s' % found)
        check('covers', not jobs.worth_saving(process(book)), 'another run has nothing to do')
    for what, body, options in (
            ('has another picture', '<div><img src="other.png" alt=""/></div>', {}),
            ('has one more picture', same + '<div><img src="other.png" alt=""/></div>', {}),
            ('has one on the web', '<p><img src="http://example.com/art.png" alt=""/></p>', {}),
            ('has something to read', same + '<p>By Anna.</p>', {}),
            ('is a link', '<div><a href="p1.xhtml"><img src="art.png" alt="Cover"/></a></div>', {}),
            ('has a table', same + '<table><tr><td></td></tr></table>', {}),
            ('is empty and not called cover', '<p></p>', {'name': 'blank.xhtml'}),
            ('is in the reading order', same, {'place': ' linear="yes"'}),
            ('is in a book that begins with another picture', same, {'front': 'other.png'}),
            ('is in a script', same, {'more': '<script>open("cover.xhtml")</script>'})):
        book, name = two_covers(tmp, body, **options), options.get('name', 'cover.xhtml')
        res = process(book)
        files = content(book)
        check('covers', name in files
              and b'href="%s">Cover</a>' % name.encode() in files['nav.xhtml']
              and not jobs.failed_stages(res),
              'a page that %s stays: %s' % (what, jobs.failed_stages(res) or res['left']))


def font(name):
    """One of the fonts that come with calibre."""
    return P('fonts/liberation/Liberation%s.ttf' % name, data=True)            # noqa: F821


def misnamed_fonts(tmp):
    """A book whose stylesheets have names of their own for the fonts, two of them for the same file.
    One of the files is no font, and one is missing."""
    from make_fixtures import CSS, build, epub_page, opf, page
    face = '@font-face { font-family: %s; src: url("%s.ttf") }\n'
    files = {name + '.ttf': font(source) for name, source in (
        ('serif', 'Serif-Regular'), ('bold', 'Serif-Bold'), ('sans', 'Sans-Regular'),
        ('mono', 'Mono-Regular'))}
    files['broken.ttf'] = b'none'
    return shutil.move(build('fonts.epub', dict(files, **{
        'style.css': CSS + face % ('"Der B\xfccher-Text"', 'serif') + face.replace(
            'src', 'font-weight: bold; src') % ('"Der B\xfccher-Text"', 'bold')
        + face % ('One', 'sans') + face % ('Two', 'sans')
        + 'p { font-family: "Der B\xfccher-Text", serif }\n.one { font-family: One, sans-serif }\n'
          '.two { font-family: Two, sans-serif }\n',
        'nav.xhtml': epub_page('<nav epub:type="toc"><ol>\n'
                               '  <li><a href="p1.xhtml">One</a></li>\n</ol></nav>'),
        'p1.xhtml': page('<p>This is <b>set</b> in <code>four</code> '
                         '<span class="one">different</span> <span class="two">fonts</span>.</p>',
                         '<style>%scode { font-family: Code, monospace }</style>' % (
                             ''.join(face % ('Code', name) for name in ('mono', 'broken', 'gone')))),
        'content.opf': opf('3.0', [('nav', 'nav.xhtml', 'application/xhtml+xml', 'nav'),
                                   ('p1', 'p1.xhtml', 'application/xhtml+xml'),
                                   ('css', 'style.css', 'text/css')]
                           + [(name[:-4], name, 'application/vnd.ms-opentype') for name in files],
                           ['p1'])})), os.path.join(tmp, 'fonts.epub'))


def check_font_names(tmp):
    print('\n=== names of fonts ===')
    from calibre.utils.fonts.sfnt.container import Sfnt
    from calibre.utils.fonts.utils import get_all_font_names
    book = misnamed_fonts(tmp)
    before, files = findings(book), content(book)
    check('before', before == {'FontAliasing': 5, 'InvalidFont': 1, 'DanglingLink': 1},
          'every font has another name: %s' % dict(before))
    res = process(book)
    after, now = findings(book), content(book)
    check('fonts', after == {'FontAliasing': 2} and 'broken.ttf' not in now,
          'only the file with two names is left, and the one that is no font is gone: %s, %s'
          % (dict(after), res['error'] or res['steps']))
    check('fonts', now['sans.ttf'] == files['sans.ttf'] and now['style.css'] == files['style.css'],
          'which is as it was, and so is the stylesheet')
    names = {name: get_all_font_names(now[name + '.ttf']) for name in ('serif', 'bold', 'mono')}
    check('fonts', [(n['family_name'], n['subfamily_name']) for n in names.values()]
          == [('Der B\xfccher-Text', 'Regular'), ('Der B\xfccher-Text', 'Bold'), ('Code', 'Regular')],
          'the others have the name from the stylesheet: %s' % names)
    for name in names:
        old, new = Sfnt(files[name + '.ttf']), Sfnt(now[name + '.ttf'])
        differ = [t for t in set(old) | set(new) if t not in old or t not in new
                  or t not in (b'name', b'head') and old[t].raw != new[t].raw]
        check('fonts', not differ, '%s: nothing else in the file has changed: %s' % (name, differ))
    check('fonts', not process(book)['rewritten_by'], 'another run has nothing to do')


def styled(tmp):
    """A book whose stylesheets are not as Check book wants them."""
    from make_fixtures import CSS, build, epub_page, opf, page
    fonts = {name: font(name + '-Regular') for name in ('Serif', 'Sans', 'Mono')}
    return shutil.move(build('styled.epub', dict(
        {name + '.ttf': data for name, data in fonts.items()}, **{
            'style.css': CSS + ''.join(
                '@font-face { font-family: "Liberation %s"; src: url(%s.ttf) }\n' % (name, name)
                for name in fonts)
            + 'p { font-family: "Liberation Serif" }\nh1 { font: bold 2em Arial, Liberation Sans }\n'
              '.far { font-family: Georgia; colour: red }\nh1, h2 { adobe-hyphenate: none }\n'
              'code { adobe-hyphenate: none }\n.nothing { }\n.none { color: #ff }\n'
              '.twice { top: 0; color: red; top: 0 }\n.over { font-size: 2em; font: inherit }\n'
              '.same { top: 0 }\n.same { color: red }\n.deep em { top: 0 }\nem { left: 0 }\n',
            'idle.css': '.idle { }\n',
            'nav.xhtml': epub_page('<nav epub:type="toc"><ol>\n'
                                   '  <li><a href="p1.xhtml">One</a></li>\n</ol></nav>'),
            'p1.xhtml': page('<h1>One</h1>\n<p class="far">Far</p>\n<p style="font-family: '
                             '&quot;Liberation Sans&quot;; adobe-hyphenate: none">and <code>near'
                             '</code>.</p>\n<p style=" ">There <i style="">is</i> more.</p>',
                             '<style>code { font-family: "liberation mono" }</style>'
                             '<link rel="stylesheet" type="text/css" href="idle.css"/>'),
            'content.opf': opf('3.0', [('nav', 'nav.xhtml', 'application/xhtml+xml', 'nav'),
                                       ('p1', 'p1.xhtml', 'application/xhtml+xml'),
                                       ('css', 'style.css', 'text/css'),
                                       ('idle', 'idle.css', 'text/css')]
                               + [(name, name + '.ttf', 'application/vnd.ms-opentype')
                                  for name in fonts], ['p1'])})),
        os.path.join(tmp, 'styled.epub'))


def check_styles(tmp):
    print('\n=== the stylesheets ===')
    book = styled(tmp)
    before = findings(book)
    check('before', before == {'CSSError': 17}, 'errors in the stylesheets: %s' % dict(before))
    res = process(book)
    after, files = findings(book), content(book)
    css, page = files['style.css'].decode(), files['p1.xhtml'].decode()
    check('styles', after == {'CSSError': 2} and not res['error'],
          'two are left: %s, %s' % (dict(after), res['error'] or res['steps']))
    check('styles', 'p { font-family: "Liberation Serif", serif }' in css
          and 'h1 { font: bold 2em Arial, Liberation Sans, sans-serif }' in css
          and 'code { font-family: "liberation mono", monospace }' in page
          and 'style="font-family: &quot;Liberation Sans&quot;, sans-serif; ' in page,
          'a font of the book has a fallback that is like it: %s, %s' % (css, page))
    check('styles', '.far { font-family: Georgia; ' in css and sum(res['left'].values()) == 1,
          'the one that is not in the book is left: %s' % res['left'])
    check('styles', css.count('adobe-hyphenate: none') == 2 and css.count('/* stylelint') == 1
          and 'adobe-hyphenate: none' in page, 'what is there for certain readers stays, and works')
    check('styles', '.twice { color: red; top: 0 }\n.over { font: inherit }\n' in css
          and '<p>There <i style="">is' in page, 'what has no effect is gone: %s, %s' % (css, page))
    check('styles', 'idle.css' not in files and 'idle.css' not in page,
          'and so is a stylesheet with nothing else in it: %s' % sorted(files))
    check('styles', '.same { top: 0; color: red }\n' in css, 'two rules are one: %s' % css)
    check('styles', css.endswith('em { left: 0 }\n.deep em { top: 0 }\n'), 'or in order: %s' % css)
    check('styles', sum(res['corrected'].values()) == 15,
          'the rest is counted: %s' % res['corrected'])
    check('styles', not process(book)['rewritten_by'], 'another run has nothing to do')


def check_cover_rules(tmp):
    print('\n=== the rules that the plugin writes for a cover ===')
    from calibre_plugins.epub_layout_fix import jobs
    from make_fixtures import build, cover_page, opf, png
    book = shutil.move(build('coverrules.epub', {
        'cover.png': png(1284, 1920),
        'c0.xhtml': cover_page.replace('</head>', '<style>p { top: 0 }\np { left: 0 }\n'
                                       '.calibre1 svg { height: 50% }\nbody svg { top: 0 }\n'
                                       '</style></head>'),
        'content.opf': opf('2.0', [('c0', 'c0.xhtml', 'application/xhtml+xml'),
                                   ('img', 'cover.png', 'image/png')], ['c0'])}),
        os.path.join(tmp, 'coverrules.epub'))
    res = process(book)
    page = content(book)['c0.xhtml'].decode()
    check('cover', 'p { top: 0; left: 0 }' in page, 'a rule that is there twice is one: %s' % page)
    res = process(book)
    check('cover', content(book)['c0.xhtml'].decode() == page and not jobs.worth_saving(res),
          'but its own stay as they are, so another run has nothing to do: %s' % res['details'])


def check_dead_links(tmp):
    print('\n=== links to what is not there ===')
    book = dead_links(tmp)
    before = findings(book)
    check('before', before == {'DanglingLink': 11, 'BadDestinationFragment': 6},
          'links to files and to places that do not exist: %s' % dict(before))
    res = process(book)
    after = findings(book)
    check('links', not after and not res['error'] and not res['left'],
          'none is left: %s, %s' % (dict(after), res['error'] or res['steps']))

    one, two = 'p To chapter two, or down. A map. See below.', 'p Chapter two. The end.'
    check('links', links(book) == sorted([
        ('One', one), ('Two', 'The end.'), ('chapter two', two), ('below', 'The end.'),
        ('', one), ('', 'The end.'), ('', 'The end.')]),
          'a link leads to the top of its page if the place is not there: %s' % links(book))
    page = content(book)['p1.xhtml'].decode()
    check('links', 'href="p2.xhtml#two"' in page, 'one that works but is encoded is written plainly')
    check('links', '<a>down</a>' in page and '<img' not in page and '<image' not in page,
          'a link within the page is none any more, and the pictures are gone: %s' % page)

    css, page = content(book)['style.css'].decode(), content(book)['p2.xhtml'].decode()
    check('links', css.endswith('.map { background: #ffffff no-repeat }\n')
          and '<p style="color: red">Chapter two' in page and '<p id="two">' in page
          and '<style' not in page,
          'nor does a stylesheet load anything that is not there: %s' % page)

    ncx = ET.fromstring(content(book)['toc.ncx'])
    entries = [(el.get('id'), el.get('playOrder')) for el in ncx.iter() if el.get('playOrder')]
    check('links', entries == [('one', '1'), ('part', '2'), ('two', '2')],
          'an entry of toc.ncx goes, unless there is another one in it: %s' % entries)
    check('links', b'pageList' not in content(book)['toc.ncx'], 'and a list goes with its last one')
    guide = re.findall(rb'<reference[^>]*href="([^"]*)"', content(book)['content.opf'])
    check('links', guide == [b'p2.xhtml'], 'the guide has the entry that works: %s' % guide)


def check_corrections(tmp):
    print('\n=== what Check book finds is corrected ===')
    from calibre_plugins.epub_layout_fix import jobs
    book = faults(tmp)
    before, led_to = findings(book), links(book)
    for kind in ('CaseMismatch', 'DanglingIdReference', 'NookCover', 'MissingNCXRef'):
        check('before', before[kind] == 1, 'the book has a %s: %s' % (kind, dict(before)))
    check('before', before['MimetypeMismatch'] == 2, 'and two pictures of another type')
    check('before', before['BadSpineMime'] == 1, 'and one of them in place of a page')

    res = process(book)
    after = findings(book)
    check('correct', not res['error'] and ('check', True, '') in res['steps'],
          'the stage worked: %s' % (res['error'] or res['steps'],))
    # The picture that is called .jpg is a PNG, as its entry in the manifest says. calibre would
    # rather believe the name.
    check('correct', after == {'MimetypeMismatch': 1, 'BadSpineMime': 1},
          'only two are left: %s' % dict(after))
    check('correct', b'href="b.jpg" media-type="image/png"' in content(book)['content.opf'],
          'both of the picture that is right about its type')
    check('correct', links(book) == led_to, 'every link leads where it did: %s' % links(book))
    check('correct', res['rewritten_by'] == ['check'], 'the stage has rewritten the book')
    check('report', sum(res['corrected'].values()) == 5 and sum(res['left'].values()) == 2,
          'the result says how many: %s, %s' % (res['corrected'], res['left']))
    said = jobs.corrections(res)
    check('report', len(said) == 2 and said[0].startswith('Check book, corrected: ')
          and re.match(r'Check book, left as it is: \D+ \(1\), \D+ \(1\)$', said[1]),
          'and so do the lines for the summary: %s' % said)

    first = content(book)
    res = process(book)
    check('twice', content(book) == first and not res['rewritten_by'] and not res['corrected'],
          'another run has nothing to do: %s' % res['rewritten_by'])


def check_readable(tmp):
    print('\n=== files that calibre can only read in part ===')
    from calibre_plugins.epub_layout_fix import jobs
    from calibre_plugins.epub_layout_fix.config import current_settings
    from make_fixtures import CSS, build, opf, page, png
    picture = '<div><img src="map.png" style="width: 100%" alt="\xdcbersicht"/></div>'
    built = build('unreadable.epub', {
        'style.css': CSS,
        'toc.ncx': '<?xml version="1.0" encoding="utf-8"?>\n<ncx version="2005-1" '
                   'xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>\n'
                   '<navPoint id="one" playOrder="1"><navLabel><text>Black & white</text></navLabel>'
                   '<content src="p1.xhtml"/></navPoint></navMap></ncx>',
        'map.png': png(1200, 1800),
        'p1.xhtml': page('<p>\xdcber uns</p>').encode('latin-1'),
        'p2.xhtml': page(picture).encode('latin-1'),
        'content.opf': opf('2.0', [('ncx', 'toc.ncx', 'application/x-dtbncx+xml'),
                                   ('css', 'style.css', 'text/css'), ('map', 'map.png', 'image/png'),
                                   ('p1', 'p1.xhtml', 'application/xhtml+xml'),
                                   ('p2', 'p2.xhtml', 'application/xhtml+xml')],
                           ['p1', 'p2']).replace('<spine>', '<spine toc="ncx">')})
    book = os.path.join(tmp, 'unreadable.epub')
    for what, option in ('and corrected', True), ('and not corrected', False):
        shutil.copy(built, book)
        res = process(book, check_book=option)
        said, files = [text for text, _place in links(book)], content(book)
        check('readable', set(said) == {'Black & white'}
              and '\xdcber uns' in files['p1.xhtml'].decode()
              and '\xdcbersicht</title>' in files['p2.xhtml'].decode(),
              'upgraded to EPUB 3 %s, the book says what it did: %s' % (what, said))
        check('readable', len(res['details']) == 4 and res['corrected'] and jobs.worth_saving(res),
              'which is said, and saved: %s, %s' % (res['details'], res['corrected']))
        check('readable', not jobs.worth_saving(process(book, check_book=option)),
              'another run has nothing to do')
    shutil.copy(built, book)
    res = jobs.run_report({'path': book, 'settings': current_settings()})
    check('readable', [(e['page'], e['action']) for e in res['ledger']] == [('p2.xhtml', 'rewrite')],
          'a report says what a run would do: %s' % res['ledger'])


def check_markup(tmp):
    print('\n=== files that are not as they should be ===')
    from calibre_plugins.epub_layout_fix import jobs
    from make_fixtures import page, png, written_in
    picture = '<div><img src="map.png" class="imgfull" alt="A map of the world"%s></div>'
    book = made_of(tmp, 'markup.epub', {
        'open.xhtml': page('<p>One <i>two</p>\n<p>and three.</p>',
                           '<link rel="stylesheet" type="text/css" href="empty.css"/>'),
        'image.xhtml': page(picture % ''),
        'image2.xhtml': page(picture % '/').replace('1999/xhtml', '2002/06/xhtml2/'),
        'names.xhtml': page('<p>Caf&eacute;&nbsp;&amp;&nbsp;bar</p>'),
        'typo.xhtml': page('<p>Black &und; white</p>'),
        'own.xhtml': page('<p>By &who;</p>').replace(
            '<html', '<!DOCTYPE html [<!ENTITY who "Anna">]>\n<html'),
        'latin.xhtml': written_in('iso-8859-1', page('<p>\xdcber</p>')),
        'blank.xhtml': '', 'empty.css': '', 'toc.ncx': '', 'map.png': png(1200, 1800)})
    before = findings(book)
    # calibre does not look at anything else as long as there is one of these
    check('before', before == {'HTMLParseError': 2, 'BadNamespace': 1, 'NamedEntities': 1,
                               'BadEntity': 1, 'PrivateEntities': 1, 'EmptyFile': 2},
          'files that are not well-formed: %s' % dict(before))
    res = process(book)
    after, files = findings(book), content(book)
    check('markup', not after and not res['left'],
          'none is left: %s, %s' % (dict(after), res['steps']))
    pages = {name: data.decode('utf-8', 'replace') for name, data in files.items()
             if name.endswith('.xhtml')}
    for name, text in {'open': '<p>One <i>two</i></p>', 'names': '<p>Caf\xe9\xa0&amp;\xa0bar</p>',
                       'typo': '<p>Black &amp;und; white</p>', 'own': '<p>By Anna</p>',
                       'latin': '<p>\xdcber</p>'}.items():
        check('markup', text in pages.get(name + '.xhtml', ''),
              'there is the same to read as before: %s' % text)
    check('markup', 'and three.' in pages['open.xhtml'], 'to the end of the page')
    check('markup', not {'blank.xhtml', 'empty.css', 'toc.ncx'} & set(files)
          and 'empty.css' not in pages['open.xhtml'] and '<a>blank.xhtml</a>' in pages['nav.xhtml'],
          'files with nothing in them are gone, and so are the links to them')
    check('markup', res['image_pages'] == 2,
          'image pages are repaired in the same run: %s' % res['ledger'])
    check('markup', not jobs.worth_saving(process(book)), 'another run has nothing to do')

    from PIL import Image
    cmyk = io.BytesIO()
    Image.new('CMYK', (8, 8)).save(cmyk, 'JPEG')
    book = made_of(tmp, 'pictures.epub', {
        'p1.xhtml': page('<p id="a">One <img src="torn.png" alt=""/></p>\n'
                         '<p id="a">Two <img src="cmyk.jpg" alt=""/></p>'),
        'torn.png': b'no picture', 'cmyk.jpg': cmyk.getvalue()})
    res = process(book)
    check('pictures', sum(res['corrected'].values()) == 1 and sum(res['left'].values()) == 2
          and content(book)['cmyk.jpg'] == cmyk.getvalue(),
          'only a new picture would help: %s, %s' % (res['corrected'], res['left']))


def check_damaged(tmp):
    print('\n=== files that only someone who looks at them can repair ===')
    from calibre_plugins.epub_layout_fix import fixer, jobs
    from make_fixtures import page, written_in
    whole = made_of(tmp, 'whole.epub', {
        'toc.ncx': written_in('iso-8859-1', '<?xml version="1.0" encoding=\'utf-8\'?>\n<ncx '
                              'version="2005-1" xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>'
                              '<navPoint id="one"><navLabel><text>\xdcber uns</text></navLabel>'
                              '<content src="p1.xhtml"/></navPoint></navMap></ncx>'),
        'drawing.svg': '<svg xmlns="http://www.w3.org/2000/svg"><g></g></svg>',
        'p1.xhtml': page('<p id="a">One <i>two</p>\n<p id="a"><img src="drawing.svg" alt=""/></p>')})
    book, before = os.path.join(tmp, 'damaged.epub'), content(whole)
    for name, end, rest in (('toc.ncx', '</navPoint>', False), ('content.opf', '</spine>', False),
                            ('drawing.svg', '</g>', True)):
        fixer.write_epub(whole, book, {name: before[name].decode('latin-1').partition(end)[0]})
        cut = content(book)
        res = process(book)
        files = content(book)
        check('damaged', files[name] == cut[name] and sum(res['left'].values()) == (1 if rest else 3),
              '%s is cut off, and stays as it is: %s' % (name, res['left']))
        if rest:
            check('damaged', files['p1.xhtml'].count(b'id="a"') == 1
                  and '\xdcber uns' in files['toc.ncx'].decode('utf-8', 'replace'),
                  'but the rest is corrected: %s' % res['corrected'])
        else:
            check('damaged', files == cut and not res['corrected'],
                  'and nothing else is corrected, since that would change it: %s' % res['corrected'])
        check('damaged', not jobs.worth_saving(process(book)), 'another run has nothing to do')


def check_off(tmp):
    print('\n=== without the stage ===')
    book = faults(tmp)
    before = findings(book)
    res = process(book, check_book=False)
    check('off', findings(book) == before, 'everything is left as it was: %s' % dict(before))
    check('off', 'check' not in [s[0] for s in res['steps']] and not res['rewritten_by']
          and not res['corrected'], 'and the result does not mention it: %s' % res['steps'])


def check_failing(tmp):
    print('\n=== a book the stage cannot work on ===')
    from calibre_plugins.epub_layout_fix import checkbook, fixer, jobs

    def cut(container, errors):
        """No correction there is loses any text, so that takes one of its own."""
        body = container.parsed('p1.xhtml').xpath('//*[local-name()="p"]')[0]
        body.getparent().remove(body)
        container.dirty('p1.xhtml')

    whole, book = faults(tmp), os.path.join(tmp, 'failing.epub')
    page = content(whole)['p1.xhtml'].decode()
    for kind, text in ('NookCover', page), ('HTMLParseError', page.replace('</h1>', '')):
        fixer.write_epub(whole, book, {'p1.xhtml': text})
        untouched = content(book)
        real = checkbook.CORRECTIONS[kind]
        checkbook.CORRECTIONS[kind] = cut
        try:
            res = process(book)
        finally:
            checkbook.CORRECTIONS[kind] = real
        check('failing', content(book) == untouched and not res['rewritten_by'],
              'a correction that would lose text costs the book nothing: %s' % kind)
        failed = jobs.failed_stages(res)
        check('failing', not res['error'] and len(failed) == 1 and 'Check book' in failed[0],
              'and it is said once: %s' % failed)


def main():
    from calibre.customize.ui import initialize_plugins
    initialize_plugins()
    sys.path.insert(0, HERE)
    with contextlib.redirect_stdout(io.StringIO()):
        import make_fixtures                                   # noqa: F401 - builds all of its books
    tmp = tempfile.mkdtemp(prefix='eplfcheck')
    try:
        check_corrections(tmp)
        check_names(tmp)
        check_leftovers(tmp)
        check_package(tmp)
        check_two_covers(tmp)
        check_font_names(tmp)
        check_styles(tmp)
        check_cover_rules(tmp)
        check_dead_links(tmp)
        check_readable(tmp)
        check_markup(tmp)
        check_damaged(tmp)
        check_off(tmp)
        check_failing(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)

    print('\n%d failure(s)' % len(FAILURES))
    for f in FAILURES:
        print('   !!', f)
    return 1 if FAILURES else 0


if __name__ == '__main__':
    sys.exit(main())
