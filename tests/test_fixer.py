#!/usr/bin/env python3
"""Headless tests for the engine.

Run with a plain interpreter - the engine imports nothing from calibre or Qt:

    python tests/test_fixer.py

Three groups:
  * fixtures   - synthetic EPUBs covering cases the real library does not contain
  * reference  - a folder of real books, if there is one: every page has to be judged the way it
                 was when --record was given. A page judged differently is a bug, or a change to
                 look at and record.
  * idempotency- a second run must change nothing
"""

import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'calibre_plugins', 'epub_layout_fix'))

import fixer  # noqa: E402

XH = '{http://www.w3.org/1999/xhtml}'
SVG = '{http://www.w3.org/2000/svg}'
XLINK = '{http://www.w3.org/1999/xlink}'

FAILURES = []
CHECKS = [0]


def check(name, cond, msg):
    CHECKS[0] += 1
    print(('  PASS  ' if cond else '  FAIL  ') + '%-22s %s' % (name, msg))
    if not cond:
        FAILURES.append('%s: %s' % (name, msg))


def page(z, n):
    return z.read(n).decode('utf-8')


def parsed(data):
    """The root element of a file. XHTML may use the names HTML has for characters, like
    ``&nbsp;``, which ElementTree does not know."""
    def spelled_out(m):
        return html.unescape(m.group().decode()).encode('ascii', 'xmlcharrefreplace')
    return ET.fromstring(re.sub(rb'&(?!(?:amp|lt|gt|quot|apos);)[a-z]\w*;', spelled_out, data,
                                flags=re.I))


# ----------------------------------------------------------------------------------
def test_fixtures(workdir):
    print('\n=== fixtures ===')
    out = os.path.join(workdir, 'fixtures')
    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    shutil.move(os.path.join(HERE, 'fixtures'), out)

    for f in sorted(os.listdir(out)):
        if f.endswith('.epub'):
            fixer.fix_epub(os.path.join(out, f))

    z = zipfile.ZipFile(os.path.join(out, 'epub2.epub'))
    opf = page(z, 'content.opf')
    check('epub2', '<svg' in page(z, 'p1.xhtml'), 'page rewritten as SVG page object')
    check('epub2', 'properties="svg"' not in opf, 'properties=svg NOT added to an EPUB 2 OPF')

    z = zipfile.ZipFile(os.path.join(out, 'pcthref.epub'))
    check('pcthref', 'properties="svg"' in page(z, 'content.opf'),
          'properties=svg added via resolved href match')

    z = zipfile.ZipFile(os.path.join(out, 'webpsvg.epub'))
    vb1 = ET.fromstring(page(z, 'p1.xhtml')).find('.//' + SVG + 'svg').get('viewBox')
    vb2 = ET.fromstring(page(z, 'p2.xhtml')).find('.//' + SVG + 'svg').get('viewBox')
    p3 = page(z, 'p3.xhtml')
    check('webpsvg', vb1 == '0 0 1000 1500', 'WebP dimensions read -> %r' % vb1)
    check('webpsvg', vb2 == '0 0 900 1400', 'SVG image dimensions read -> %r' % vb2)
    check('webpsvg', 'viewBox="0 0 800 1300"' in p3, 'JPEG dimensions read after a fill byte')

    z = zipfile.ZipFile(os.path.join(out, 'badimg.epub'))
    check('badimg', '<svg' not in page(z, 'p1.xhtml'), 'unreadable image left untouched')
    check('badimg', '<svg' not in page(z, 'p2.xhtml'), 'SVG that names no size left untouched')

    z = zipfile.ZipFile(os.path.join(out, 'svgnone.epub'))
    t = page(z, 'p1.xhtml')
    sv = ET.fromstring(t).find('.//' + SVG + 'svg')
    check('svgnone', sv.get('preserveAspectRatio') == 'xMidYMid meet', 'stretched SVG repaired')
    check('svgnone', sv.get('viewBox') == '0 0 1200 1800', 'viewBox preserved')
    check('svgnone', 'div.fullpage' not in t, 'repaired in place, not rewritten')

    for name in ('twoimg', 'caption', 'smallimg'):
        z = zipfile.ZipFile(os.path.join(out, name + '.epub'))
        check(name, '<svg' not in page(z, 'p1.xhtml'), 'left untouched by default')

    # ---- the two shapes that are only rewritten when asked for ----
    src = os.path.join(workdir, 'fixtures-src')
    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    shutil.move(os.path.join(HERE, 'fixtures'), src)

    work = os.path.join(workdir, 'cap.epub')
    shutil.copy(os.path.join(src, 'caption.epub'), work)
    res = fixer.fix_epub(work, dict(fixer.DEFAULT_SETTINGS, fix_captioned=True))
    check('captioned', res.changed and not res.problems,
          'rewritten when allowed: %s' % (res.problems or 'ok'))
    z = zipfile.ZipFile(work)
    t = page(z, 'p1.xhtml')
    z.close()
    check('captioned', '<svg' in t, 'the image became an SVG page object')
    check('captioned', '<h1>READ THE FIRST CHAPTER OF</h1>' in t,
          'the caption keeps its own markup, not just its text')
    check('captioned', 'html:h1' not in t and 'ns0:' not in t,
          'no namespace prefix leaks into the caption')
    check('captioned', 'height: 85.0%' in t,
          'the image gives up %d%% of the page to the caption' % fixer.CAPTION_SHARE)

    work = os.path.join(workdir, 'multi.epub')
    shutil.copy(os.path.join(src, 'twoimg.epub'), work)
    res = fixer.fix_epub(work, dict(fixer.DEFAULT_SETTINGS, fix_multi_image=True))
    check('multi', res.changed and not res.problems,
          'rewritten when allowed: %s' % (res.problems or 'ok'))
    z = zipfile.ZipFile(work)
    t = page(z, 'p1.xhtml')
    z.close()
    check('multi', t.count('<svg') == 2, 'both images kept (%d svg blocks)' % t.count('<svg'))
    check('multi', 'viewBox="0 0 1200 1800"' in t and 'viewBox="0 0 600 900"' in t,
          'each image keeps its own dimensions')
    check('multi', 'height: 50.0%' in t, 'they share the page height')

    # one full-width image beside a narrow one: stacking would blow the small one up, so the
    # whole page has to be left alone
    work = os.path.join(workdir, 'multi-narrow.epub')
    shutil.copy(os.path.join(src, 'mixedwidth.epub'), work)
    res = fixer.fix_epub(work, dict(fixer.DEFAULT_SETTINGS, fix_multi_image=True))
    narrow = [e for e in res.ledger if e['category'] == 'too-narrow']
    check('multi', not res.image_pages and narrow,
          'a page is skipped whole if any image fails the threshold: %s' % res.ledger)
    check('multi', '1 of 2 images below the threshold' in (narrow[0]['reason'] if narrow else ''),
          'and the reason says which: %s' % (narrow[0]['reason'] if narrow else '-'))

    z = zipfile.ZipFile(os.path.join(out, 'anchors.epub'))
    t = page(z, 'p1.xhtml')
    for a in ('wrap', 'page_42', 'theimg'):
        check('anchors', 'id="%s"' % a in t, 'anchor id %r preserved' % a)
    check('anchors', '<svg' in t, 'page rewritten')

    # ---- the cover has to survive the book's own stylesheet ----
    z = zipfile.ZipFile(os.path.join(out, 'cover.epub'))
    t = page(z, 'c0.xhtml')
    sv = ET.fromstring(t).find('.//' + SVG + 'svg')
    check('cover', sv.get('preserveAspectRatio') == 'xMidYMid meet',
          'stretched cover repaired')
    for want in ('width: auto !important', 'height: 100% !important', 'margin: 0 !important'):
        check('cover', want in t, 'overrides .calibre2 with %r' % want)
    check('cover', 'max-width: 100% !important' in t,
          'the width that follows from the height ends at the edge of a narrow screen')
    check('cover', '@page { margin: 0' in t, 'the 5pt page margin is cancelled')
    check('cover', t.count(fixer.COVER_MARKER) == 2, 'the injected block is delimited at both ends')

    # ---- alt text becomes the SVG's accessible name ----
    t = page(z, 'p1.xhtml')
    check('alt', 'role="img"' in t, 'rewritten page is exposed as an image')
    check('alt', '<title id="%s">A map of the world</title>' % fixer.SVG_TITLE_ID in t,
          'alt text carried across as the accessible name')

    # ---- navigation links to pages that are not there ----
    z = zipfile.ZipFile(os.path.join(out, 'dangling.epub'))
    t = page(z, 'nav.xhtml')
    check('nav', 'c0.xhtml' not in t, 'the dangling link to the deleted cover page is gone')
    check('nav', '<span>Cover</span>' in t, 'the TOC entry survives as unlinked text')
    landmarks = t.split('epub:type="landmarks"')[1]
    check('nav', 'epub:type="cover"' not in landmarks and 'bodymatter' in landmarks,
          'the landmarks entry is dropped whole, the valid one is kept')
    check('nav', 'p1.xhtml' in t, 'links that do resolve are untouched')
    # calibre also leaves <link>s to stylesheets it trimmed from the book
    check('nav', 'page_styles1.css' not in t, 'the dead stylesheet link is removed')
    check('nav', 'href="style.css"' in t, 'the stylesheet that does exist is kept')

    for f in sorted(os.listdir(out)):
        if not f.endswith('.epub'):
            continue
        z = zipfile.ZipFile(os.path.join(out, f))
        i0 = z.infolist()[0]
        check('zip', i0.filename == 'mimetype' and i0.compress_type == 0 and z.testzip() is None,
              '%s: mimetype first + STORED, CRCs valid' % f)
        for n in z.namelist():
            if n.endswith(('.xhtml', '.opf')):
                try:
                    parsed(z.read(n))
                except ET.ParseError as e:
                    # a page may arrive broken, as long as it is not one this run wrote
                    check('xml', z.read(n) == original(workdir, f[:-len('.epub')], n),
                          '%s/%s not well-formed: %s' % (f, n, e))


# ----------------------------------------------------------------------------------
def altered(src, dest, changes=(), without=None):
    """Copy a book, exchanging bytes - ``changes`` are ``(entry, old, new)`` - or leaving out an
    entry, for books too broken to be among the fixtures."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dest, 'w') as zout:
        for info in zin.infolist():
            if info.filename == without:
                continue
            data = zin.read(info)
            for entry, old, new in changes:
                if entry == info.filename:
                    assert old in data, (entry, old)
                    data = data.replace(old, new)
            zout.writestr(info, data)


def fixed(workdir, name, changes=(), without=None, **overrides):
    """One fixture, freshly copied, altered if need be, and fixed. -> ``(result, zip)``"""
    src = os.path.join(workdir, 'fixtures-src')
    if not os.path.isdir(src):
        subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                       check=True, capture_output=True, cwd=HERE)
        shutil.move(os.path.join(HERE, 'fixtures'), src)
    work = os.path.join(workdir, 'one-%d.epub' % CHECKS[0])
    shutil.copy(os.path.join(src, name + '.epub'), work)
    if changes or without:
        altered(os.path.join(src, name + '.epub'), work, changes, without)
    res = fixer.fix_epub(work, dict(fixer.DEFAULT_SETTINGS, **overrides))
    check(name, not res.error and not res.problems,
          'fixed without a problem: %s' % (res.error or res.problems or 'ok'))
    return res, zipfile.ZipFile(work)


def original(workdir, name, entry):
    """One file of a fixture as it was built, for comparing against."""
    with zipfile.ZipFile(os.path.join(workdir, 'fixtures-src', name + '.epub')) as z:
        return z.read(entry)


def test_links(workdir):
    print('\n=== links ===')
    _res, z = fixed(workdir, 'linknames')
    t = page(z, 'p1.xhtml')
    check('linknames', '<a href="Q&amp;A.xhtml">' in t, 'a file name with & is found')
    check('linknames', '<a href="Chapter2.xhtml#s1">' in t, 'a name in other case is not dead')
    check('linknames', '<a href="U\u0308bersicht.xhtml">' in t,
          'an umlaut composed another way is not dead')
    check('linknames', '<a href=" tel:123 ">' in t and '<a href=" chapter2.xhtml ">' in t,
          'spaces around a link do not count')
    check('linknames', '<a href="../../chapter2.xhtml">' in t,
          'a link that climbs above the root ends up in the root')
    check('linknames', 'gone.xhtml' not in t and 'the rest' in t,
          'the link that goes nowhere is removed, its text stays')
    items = {i.get('href'): i.get('properties') for i in
             ET.fromstring(page(z, 'content.opf')).iter('{http://www.idpf.org/2007/opf}item')}
    check('linknames', items['Map%20&%20Key.xhtml'] == 'svg',
          'a rebuilt page with & in its name is marked in the manifest: %s' % items)

    # ---- a dead link takes nothing with it but the link ----
    _res, z = fixed(workdir, 'notes')
    t = page(z, 'p1.xhtml')
    for words in ('First list', 'Before the note', 'and after it.', 'Second list'):
        check('notes', words in t, 'text around a dead note link stays: %r' % words)
    check('notes', 'notes.xhtml' not in t, 'the dead note link is gone')
    refs = [dict(el.attrib) for el in ET.fromstring(t).iter(XH + 'span')]
    check('notes', refs == [{'id': 'r1', 'class': 'ref'}],
          'its id and class stay, the attributes of a link go: %s' % refs)
    t = page(z, 'p2.xhtml')
    for words in ('The note itself.', 'Another note.'):
        check('notes', words in t, 'the note survives its dead back link: %r' % words)
    check('notes', 'gone.xhtml' not in t, 'the dead back link is gone')

    t, _dropped = fixer.repair_nav_links(
        '<p><a name="top" xml:lang="fr" target="_blank" href=\'gone.xhtml\'>Haut</a></p>',
        'p1.xhtml', ['p1.xhtml'])
    check('notes', t == '<p><span xml:lang="fr" id="top">Haut</span></p>',
          'a named link stays a place to link to: %s' % t)

    t, dropped = fixer.repair_nav_links(
        '<nav epub:type="landmarks"><ol><li><a epub:type="cover" href="gone.xhtml">Cover</a>'
        '<ol><li><a epub:type="bodymatter" href="p1.xhtml">Start</a></li></ol></li></ol></nav>',
        'nav.xhtml', ['nav.xhtml', 'p1.xhtml'])
    check('landmarks', dropped == ['gone.xhtml'] and 'href="p1.xhtml">Start</a>' in t,
          'a dead landmark leaves the entries below it alone: %s' % t)

    # ---- a list that loses its last entry goes with it ----
    _res, z = fixed(workdir, 'onlylandmark')
    t = page(z, 'nav.xhtml')
    check('landmarks', 'landmarks' not in t and 'Guide' not in t,
          'the landmarks go with their only entry, heading and all')
    check('landmarks', '<nav epub:type="toc">' in t and 'href="p1.xhtml">Chapter One</a>' in t,
          'the table of contents is not touched')

    t, _dropped = fixer.repair_nav_links(
        '<nav epub:type="landmarks"><ol><li><a epub:type="bodymatter" href="p1.xhtml">Start</a>'
        '<ol><li><a epub:type="cover" href="gone.xhtml">Cover</a></li></ol></li></ol></nav>',
        'nav.xhtml', ['nav.xhtml', 'p1.xhtml'])
    check('landmarks', t == '<nav epub:type="landmarks"><ol><li>'
          '<a epub:type="bodymatter" href="p1.xhtml">Start</a></li></ol></nav>',
          'a nested list goes with its last entry as well: %s' % t)


# ----------------------------------------------------------------------------------
def test_svg(workdir):
    print('\n=== SVG pages ===')
    res, z = fixed(workdir, 'svgquotes')
    sv = ET.fromstring(page(z, 'p1.xhtml')).find('.//' + SVG + 'svg')
    check('svgquotes', sv.get('preserveAspectRatio') == 'xMidYMid meet',
          'single quotes do not hide a stretched SVG: %s' % sv.get('preserveAspectRatio'))
    check('svgquotes', res.changed and res.svg_repaired == 1,
          'the report says what happened: %s' % res.summary())

    res, z = fixed(workdir, 'ornament')
    for name, what in (('p1.xhtml', 'a line stretched across the column'),
                       ('p2.xhtml', 'a line without a viewBox')):
        check('ornament', z.read(name) == original(workdir, 'ornament', name),
              '%s is left as it is' % what)
    check('ornament', 'xMidYMid meet' in page(z, 'p3.xhtml'), 'a stretched picture is repaired')
    check('ornament', res.svg_repaired == 1 and not res.notable_skips,
          'only the picture is reported: %s' % res.ledger)


# ----------------------------------------------------------------------------------
def test_covers(workdir):
    print('\n=== covers ===')
    res, z = fixed(workdir, 'landmarkcover')
    t = page(z, 'cover.xhtml')
    check('landmarkcover', res.cover_fixed and fixer.COVER_MARKER in t and 'xMidYMid meet' in t,
          'a cover named only in the landmarks is repaired: %s' % res.summary())
    check('landmarkcover', z.read('titlepage.xhtml')
          == original(workdir, 'landmarkcover', 'titlepage.xhtml'),
          'the text title page next to it is left as it is')

    res, z = fixed(workdir, 'texttitle')
    check('texttitle', not res.changed and z.read('titlepage.xhtml')
          == original(workdir, 'texttitle', 'titlepage.xhtml'),
          'a text title page is not taken for the cover: %s' % res.details)

    res, z = fixed(workdir, 'guidecover')
    t = page(z, 'front.xhtml')
    check('guidecover', res.cover_fixed and 'background-color: #000000' in t,
          'a guide entry counts in any attribute order: %s' % res.summary())
    check('guidecover', '<h1 class="toc-only">Cover</h1>' in t,
          'a heading nobody sees neither prevents that nor gets lost')
    rules = t.split('/* %s */' % fixer.COVER_MARKER)[1].split('/* %s */' % fixer.COVER_END_MARKER)[0]
    check('guidecover', 'html body' in rules and 'svg' not in rules,
          'a cover that stays an <img> gets no rule for an <svg>, which is unused CSS: %s' % rules)

    res, z = fixed(workdir, 'imgcover')
    t = page(z, 'front.xhtml')
    check('imgcover', '<svg' in t,
          'a cover is rebuilt however small the page shows it: %s' % res.summary())
    own = b'<style type="text/css">html, body { margin: 0 } svg { padding: 0 }</style></head>'
    _res, styled = fixed(workdir, 'cover', [('c0.xhtml', b'</head>', own)])
    for name, text in (('imgcover', t), ('cover', page(styled, 'c0.xhtml'))):
        css = text.split('<style type="text/css">')[1].split('</style>')[0]
        selectors = [s.strip() for s in re.findall(r'([^{}]+)\{', re.sub(r'/\*.*?\*/', '', css))
                     if '@page' not in s]
        check(name, len(selectors) == len(set(selectors)),
              "no selector is there twice, an error to calibre's Check book: %s" % selectors)
    z.close()
    again = fixer.fix_epub(res.path)
    check('imgcover', not again.changed and not again.error and not again.problems,
          'a second run leaves it alone: %s' % (again.error or again.problems or again.details))
    again = fixer.fix_epub(res.path, dict(fixer.DEFAULT_SETTINGS, cover_color='#123456'))
    t = page(zipfile.ZipFile(res.path), 'front.xhtml')
    check('imgcover', '#123456' in t and '#000000' not in t,
          'another colour takes the place of the first: %s' % again.details)

    # ---- 100% of a box that has no height of its own is not a size ----
    res, z = fixed(workdir, 'wrappedcover')
    t = page(z, 'front.xhtml')
    root = ET.fromstring(t)
    chain = fixer._style_chain(root.find('.//' + SVG + 'svg'),
                               {child: el for el in root.iter() for child in el})
    styles = fixer.computed_styles(
        chain, fixer._stylesheet_rules(z, 'front.xhtml', z.namelist(), root))
    check('wrappedcover', len(chain) == 5 and {s.get('height') for s in styles} == {'100%'},
          'everything around the picture is as high as the page: %s'
          % [(node['tag'], s.get('height')) for node, s in zip(chain, styles)])
    check('wrappedcover', {s.get('margin-left') for s in styles[2:4]} == {'0'},
          'and nothing is added to that: %s' % styles[2:4])
    classes = [el.get('class') for el in root.iter() if el.get('class')]
    check('wrappedcover', classes == ['full', 'box a&b eplf-cover', 'eplf-cover', 'box'],
          'nothing inside the picture or next to it is marked: %s' % classes)
    z.close()
    again = fixer.fix_epub(res.path)
    check('wrappedcover', not again.changed, 'and all that only once: %s' % again.details)

    # ---- only the block of an earlier run is replaced ----
    own = 'body { background-color: white !important }'
    for what, end in (('', '/* %s */' % fixer.COVER_END_MARKER), (' of 0.1.0', '')):
        old = '<style>p { margin: 0 }\n  /* %s */ svg { width: 0 } %s' % (fixer.COVER_MARKER, end)
        t, _changed = fixer.set_cover_background(old + (own if end else '') + '</style>', '#123456')
        check('cover', 'width: 0' not in t and 'p { margin: 0 }' in t and '#123456' in t
              and (own in t or not end), 'the block%s is replaced, nothing around it: %r' % (what, t))
        check('cover', not fixer.set_cover_background(t, '#123456')[1], 'and only once')

    # the way calibre writes it after a polish or "Beautify all files"
    block = ('<style>/* %s */\n  @page {\n    margin: 0;\n    padding: 0\n  }\n  html, html body {\n'
             '    margin: 0 !important;\n    padding: 0 !important;\n    height: 100%% !important;\n'
             '    background-color: #000 !important\n  }\n  body svg {\n    display: block;\n'
             '    margin: 0 auto !important;\n    padding: 0;\n    width: auto !important;\n'
             '    max-width: 100%% !important;\n    height: 100%% !important;\n'
             '    background-color: #000 !important\n  }\n  /* %s */</style>'
             % (fixer.COVER_MARKER, fixer.COVER_END_MARKER)) + '<svg></svg>'
    for colour, changes in (('#000000', False), ('#000001', True), (None, True)):
        check('cover', fixer.set_cover_background(block, colour)[1] == changes,
              'rules calibre has only written in another way %s for the colour %s'
              % ('are replaced' if changes else 'stay', colour))
    boxed = '<body><div><svg><image/></svg></div></body>'
    t, _changed = fixer.set_cover_background('<style></style>' + boxed)
    check('cover', fixer.set_cover_background(t.replace(' class="eplf-cover"', '')) == (t, True),
          'a box that is not marked yet is a change, even if the rules are there: %r' % t[-60:])
    check('cover', fixer.set_cover_background(boxed) == (boxed, False),
          'a page with no place for the rules stays as it is')
    last = '<meta http-equiv="Content-Type" content="text/html; charset=utf-8"/>\n  </head>'
    t, _changed = fixer.set_cover_background('<head>\n    ' + last)
    check('cover', fixer.COVER_MARKER in t and t.endswith(last),
          'the rules go before the <meta> that calibre puts last in every page: %r' % t[-90:])
    for name in ('cover', 'imgcover'):
        res, _z = fixed(workdir, name, dark_cover=False)
        check(name, res.cover_fixed, 'a repaired cover counts without dark bands too: %s'
              % res.summary())

    # one stretched, one that would be rebuilt like any other image page
    for name, cover in (('cover', 'c0.xhtml'), ('entities', 'cover.xhtml')):
        res, z = fixed(workdir, name, fix_covers=False)
        check(name, z.read(cover) == original(workdir, name, cover),
              'with cover repair off the cover is left as it is: %s' % res.details)
        check(name, res.image_pages == 1 and not res.svg_repaired and not res.cover_fixed,
              'and only the other page is repaired: %s' % res.summary())

    res, z = fixed(workdir, 'textcover')
    check('textcover', not res.changed and z.read('front.xhtml')
          == original(workdir, 'textcover', 'front.xhtml'),
          'a cover page with text on it is never painted: %s' % res.details)
    check('textcover', [(e['page'], e['category']) for e in res.ledger]
          == [('front.xhtml', 'captioned-candidate')],
          'it is reported like any other page: %s' % res.ledger)


# ----------------------------------------------------------------------------------
def test_rebuilt_pages(workdir):
    print('\n=== what a rebuilt page would lose ===')
    res, z = fixed(workdir, 'interactive')
    found = {e['page']: e['category'] for e in res.notable_skips}
    for name, category in (('linked', 'interactive'), ('areas', 'interactive'),
                           ('film', 'interactive'), ('fixed', 'fixed-layout'),
                           ('fixedsvg', 'fixed-layout')):
        entry = name + '.xhtml'
        check('interactive', z.read(entry) == original(workdir, 'interactive', entry)
              and found.get(entry) == category,
              '%s: left as it is and reported (%s)' % (entry, found.get(entry)))
    for name in ('deadlink', 'device'):
        check('interactive', 'div class="fullpage"' in page(z, name + '.xhtml'),
              '%s.xhtml: still rebuilt' % name)
    check('interactive', len(found) == 5 and res.image_pages == 2,
          'and nothing else is reported: %s' % found)

    for name, category in (('linkedcover', 'interactive'), ('fixedcover', 'fixed-layout')):
        res, z = fixed(workdir, name)
        check(name, z.read('front.xhtml') == original(workdir, name, 'front.xhtml')
              and [e['category'] for e in res.notable_skips] == [category],
              'the cover is left as it is and reported: %s' % (res.ledger or res.details))

    # ---- language and title are the page's own ----
    _res, z = fixed(workdir, 'german')
    for entry, lang, title in (('karte.xhtml', 'de', 'Karte & Legende'),
                               ('plain.xhtml', None, 'plain')):
        root = ET.fromstring(page(z, entry))
        check('german', root.find('.//' + SVG + 'svg') is not None, '%s: rebuilt' % entry)
        got = root.get('{http://www.w3.org/XML/1998/namespace}lang')
        check('german', got == lang, '%s: language %r (expected %r)' % (entry, got, lang))
        got = root.findtext('%shead/%stitle' % (XH, XH))
        check('german', got == title, '%s: title %r (expected %r)' % (entry, got, title))

    # ---- an empty description says that a picture is decoration, a missing one says nothing ----
    _res, z = fixed(workdir, 'german', [('karte.xhtml', b'alt="Map"', b'alt=""'),
                                        ('plain.xhtml', b'alt="Map"', b'')])
    for entry, want, why in (
            ('karte.xhtml', {'aria-hidden': 'true'}, 'screen readers still pass over decoration'),
            ('plain.xhtml', {'role': 'img'}, 'a picture without a description is still announced')):
        svg = ET.fromstring(page(z, entry)).find('.//' + SVG + 'svg')
        got = {k: v for k, v in svg.attrib.items() if k == 'role' or k.startswith('aria-')}
        check('german', got == want, '%s: %s: %s' % (entry, why, got))

    # ---- places named the old way ----
    _res, z = fixed(workdir, 'namedanchor')
    t = page(z, 'p2.xhtml')
    ids = [el.get('id') for el in ET.fromstring(t).iter(XH + 'span')]
    check('namedanchor', '<svg' in t and ids == ['plate', 'map'],
          'every <a name> is still there to link to, once: %s' % ids)

    # ---- a caption is everything on the page but the image ----
    res, z = fixed(workdir, 'captionbox', fix_captioned=True)
    check('captionbox', res.image_pages == 2, 'both pages are rebuilt: %s' % res.details)
    root = ET.fromstring(page(z, 'p1.xhtml'))
    caption = root.find('.//%sdiv[@class="eplf-caption"]' % XH)
    words = ' '.join(''.join(caption.itertext()).split()) if caption is not None else None
    check('captionbox', words == 'Plate IV Terra nova',
          'words in the box of the image stay, next to those outside it: %r' % words)
    legend = root.find('.//%sp[@id="legend"]' % XH)
    check('captionbox', legend is not None and legend.find(XH + 'a') is not None and dict(
        legend.attrib) == {'id': 'legend', '{http://www.w3.org/XML/1998/namespace}lang': 'la',
                           '{http://www.idpf.org/2007/ops}type': 'caption'},
          'with their markup: %s' % (legend.attrib if legend is not None else None))
    ids = sorted(el.get('id') for el in root.iter() if el.get('id') and el.tag.startswith(XH))
    check('captionbox', ids == ['box', 'head', 'legend', 'map'], 'every id is there once: %s' % ids)
    words = ' '.join(''.join(ET.fromstring(page(z, 'p2.xhtml')).find(XH + 'body').itertext())
                     .replace('Map', '').split())
    check('captionbox', words == 'Fig. 1 The north.',
          'words around the image itself stay too: %r' % words)

    res, z = fixed(workdir, 'hiddencaption', fix_captioned=True)
    for entry, why in (('p1.xhtml', 'nothing but hidden text'), ('p2.xhtml', 'some hidden text')):
        said = [e['reason'] for e in res.notable_skips if e['page'] == entry]
        check('hiddencaption', z.read(entry) == original(workdir, 'hiddencaption', entry) and said,
              '%s: a page with %s is left as it is and reported: %s' % (entry, why, said))
    check('hiddencaption', '<p>Plate II</p>' in page(z, 'p3.xhtml') and res.image_pages == 1,
          'p3.xhtml: with a caption one can see it is rebuilt: %s' % res.summary())

    res, z = fixed(workdir, 'righttoleft', fix_captioned=True)
    root = ET.fromstring(page(z, 'p1.xhtml'))
    check('righttoleft', res.image_pages == 1 and root.get('dir') == 'rtl',
          'a caption in Hebrew is still written from right to left: %s' % root.attrib)


# ----------------------------------------------------------------------------------
def test_encodings(workdir):
    print('\n=== encodings ===')
    res, z = fixed(workdir, 'encodings')
    for entry, encoding in (('latin1.xhtml', 'iso-8859-1'), ('utf16.xhtml', 'utf-16')):
        want = original(workdir, 'encodings', entry).decode(encoding).replace(
            '<a href="gone.xhtml">', '<span>').replace('</a>', '</span>')
        got = z.read(entry).decode(encoding, 'replace')
        check('encodings', got == want and 'Gr\u00fc\u00dfe aus <span>\u00d6sterreich' in got,
              '%s: only the dead link changes' % entry)

    root = ET.fromstring(z.read('plate.xhtml'))
    said = [root.findtext('.//%stitle' % ns) for ns in (XH, SVG)]
    check('encodings', said == ['\u201eKarte\u201c', '\u00dcbersicht'],
          'a rebuilt page has the right title and description: %s' % ascii(said))

    check('encodings', z.read('wrong.xhtml') == original(workdir, 'encodings', 'wrong.xhtml')
          and [(e['page'], e['category']) for e in res.notable_skips]
          == [('wrong.xhtml', 'unparsable')],
          'a page that is not what it says is left as it is and reported: %s' % res.notable_skips)

    # ---- nor is anything else written back that could not be read ----
    res, z = fixed(workdir, 'dangling', [('nav.xhtml', b'Chapter One', b'F\xfcr dich'),
                                         ('content.opf', b'Fixture', b'Gr\xfc\xdfe')])
    check('encodings', b'<a href="c0.xhtml">' in z.read('nav.xhtml')
          and b'F\xfcr dich' in z.read('nav.xhtml'), 'not to remove a dead link')
    check('encodings', b'Gr\xfc\xdfe' in z.read('content.opf'), 'not to mark a page in the manifest')
    check('encodings', '<svg' in page(z, 'p1.xhtml'), 'the rest of the book is repaired')
    check('encodings', sorted(e['page'] for e in res.notable_skips) == ['content.opf', 'nav.xhtml'],
          'and both are reported: %s' % res.notable_skips)

    res, z = fixed(workdir, 'cover', [('c0.xhtml', b'<title>Cover', b'<title>F\xfcr dich')])
    check('encodings', b'F\xfcr dich' in z.read('c0.xhtml')
          and [e['page'] for e in res.notable_skips] == ['c0.xhtml'],
          'not to repair the cover: %s' % res.notable_skips)


# ----------------------------------------------------------------------------------
def test_make_readable(workdir):
    print('\n=== files that calibre can only read in part ===')
    sources = os.path.join(workdir, 'fixtures-src')

    def readable(*changes):
        """A book altered like this and made readable. -> ``(what was done, its files)``"""
        book = os.path.join(workdir, 'readable.epub')
        altered(os.path.join(sources, 'svgnone.epub'), book, changes)
        done = fixer.make_readable(book)
        with zipfile.ZipFile(book) as z:
            return done, {name: z.read(name) for name in z.namelist()}

    def titled(raw):
        return 'p1.xhtml', b'<title>p</title>', b'<title>' + raw + b'</title>'

    def title(files):
        return ET.fromstring(files['p1.xhtml']).findtext('.//%stitle' % XH)

    # the last two characters of the first one would be a letter of another language in UTF-8
    for language, encoding, text in (
            ('de', 'cp1252', '\u201e\u00c4\u201c'), ('fi', 'cp1252', '\u00e4iti'),
            ('pl', 'cp1250', '\u017b\u00d3\u0141\u0106'), ('cs-CZ', 'cp1250', 'k\u016f\u0148'),
            ('ru', 'cp1251', '\u0449\u0438'), ('el', 'cp1253', '\u03bf\u03c5\u03c3\u03af\u03b1'),
            ('tur', 'cp1254', '\u015fof\u00f6r'), ('he', 'cp1255', '\u05e9\u05dc\u05d5\u05dd'),
            ('ar', 'cp1256', '\u0633\u0644\u0627\u0645'), ('lt', 'cp1257', '\u0161paga'),
            ('vi', 'cp1258', '\u0111\u00f3'), ('th', 'cp874', '\u0e44\u0e17\u0e22'),
            ('ja', 'cp932', '\u732b\u3067\u3042\u308b'), ('ko', 'cp949', '\ub2e4\ub78c'),
            ('zh', 'gb18030', '\u73bb\u7483')):
        done, files = readable(titled(text.encode(encoding)),
                               ('content.opf', b'>en<', b'>%s<' % language.encode()))
        check('readable', title(files) == text and len(done) == 1 and encoding in done[0],
              'a page in the encoding of its language, %s, is in UTF-8 now: %s' % (language, done))
    done, files = readable(titled(bytes(range(128, 256))))
    check('readable', len(set(title(files))) == 128, 'none of the letters there can be gets lost')
    many = '\u201c\u00e9\u201d' * 3
    done, files = readable(titled(many.encode('utf-8') + b'\x93x\x94'))
    check('readable', title(files) == many + '\u201cx\u201d',
          'if most of a page is in UTF-8, only the other letters change: %s' % done)

    # ---- what the page itself says counts more than the language of the book ----
    declaration = 'p1.xhtml', b"<?xml version='1.0' encoding='utf-8'?>\n", b''
    for charset, text, raw in ((b'windows-1250', '\u0141\u00f3d\u017a', b'\xa3\xf3d\x9f'),
                               (b'iso-8859-1', '\u201cA\u201d', b'\x93A\x94'),
                               (b'utf-16', '\u00e9', b'\xe9'), (b'none', '\u00e9', b'\xe9')):
        said = b'<meta http-equiv="Content-Type" content="text/html; charset=%s"/>'
        done, files = readable(declaration, titled(raw + b'</title>' + said % charset + b'<title>'))
        check('readable', title(files) == text and said % b'utf-8' in files['p1.xhtml'],
              'a page that says %s: %s' % (charset.decode(), done))
    done, files = readable(('p1.xhtml', b"encoding='utf-8'", b"encoding='unicode'"),
                           titled('\u00e9'.encode('utf-8')))
    check('readable', title(files) == '\u00e9' and done, 'an encoding that there is not: %s' % done)

    # ---- in any other file, calibre drops what is not written as XML wants it ----
    done, files = readable((
        'content.opf', b'Fixture',
        b'Black & white, AT&T; 1 < 2 &lt;Caf&eacute;&gt; &#38;<!-- a & b --><![CDATA[ c & d]]>'))
    said = ET.fromstring(files['content.opf']).findtext('.//{http://purl.org/dc/elements/1.1/}title')
    check('readable', said == 'Black & white, AT&T; 1 < 2 <Caf\u00e9> & c & d' and len(done) == 1
          and b'<!-- a & b -->' in files['content.opf'],
          'the package file says it all: %s, %s' % (said, done))

    # ---- everything else stays as it is ----
    own = b'<!DOCTYPE package [<!ENTITY a "b">]><package'
    for what, changes in (
            ('a file with entities of its own', [('content.opf', b'<package', own),
                                                 ('content.opf', b'Fixture', b'&a; & b')]),
            ('what is no text', [titled(b'\0\xe9')])):
        done, files = readable(*changes)
        name, _was, now = changes[-1]
        check('readable', not done and now in files[name], '%s is left alone' % what)
    for name in sorted(os.listdir(sources)):
        book = os.path.join(workdir, 'readable.epub')
        shutil.copy(os.path.join(sources, name), book)
        done = fixer.make_readable(book)
        with open(book, 'rb') as now, open(os.path.join(sources, name), 'rb') as was:
            check('readable', (now.read() == was.read()) != bool(done)
                  and len(done) == (name == 'encodings.epub'), '%s: %s' % (name, done or 'as it was'))
    check('readable', fixer.make_readable(__file__) == [], 'nor is anything done to what is no book')


# ----------------------------------------------------------------------------------
def test_file_names(workdir):
    print('\n=== file names ===')
    res, z = fixed(workdir, 'unflagged')
    names = sorted(i.filename for i in z.infolist() if i.flag_bits & 0x800)
    check('unflagged', names == ['Einf\u00fchrung.xhtml', 'K\u00e4rnten.png'],
          'names in UTF-8 stay what they are, and say so now: %s' % ascii(names))
    check('unflagged', res.image_pages == 1 and 'xlink:href="K\u00e4rnten.png"'
          in page(z, 'Einf\u00fchrung.xhtml'), 'the page and its image are found: %s' % res.ledger)
    check('unflagged', '<a href="Einf%C3%BChrung.xhtml">' in page(z, 'p2.xhtml'),
          'a link to such a file is not dead')

    # two bytes for two letters this time, the way an old PC wrote them
    with open(os.path.join(workdir, 'fixtures-src', 'unflagged.epub'), 'rb') as f:
        old_style = f.read().replace(b'Einf\xc3\xbchrung', b'Einf\x81\x81hrung')
    with fixer.open_epub(io.BytesIO(old_style)) as z:
        check('unflagged', 'Einf\u00fc\u00fchrung.xhtml' in z.namelist()
              and b'<svg' not in z.read('Einf\u00fc\u00fchrung.xhtml'),
              'a name that is not UTF-8 is read as before')


# ----------------------------------------------------------------------------------
def test_package(workdir):
    """XML can be written in more than one way, and a package file in each of them says the same."""
    print('\n=== the package file ===')
    name = 'package/book.opf'
    usual = original(workdir, 'package', name)
    prefixed = re.sub(rb'<(/?)(?=package|metadata|manifest|item|spine)', rb'<\1opf:', usual)
    for what, now in (('as usual', usual), ('in single quotes', usual.replace(b'"', b"'")),
                      ('with a prefix', prefixed.replace(b' xmlns=', b' xmlns:opf='))):
        res, z = fixed(workdir, 'package', [(name, usual, now)])
        check('package', fixer.epub_version(res.path) == '3.0',
              '%s: EPUB %s' % (what, fixer.epub_version(res.path)))
        check('package', res.cover_fixed and res.image_pages == 1,
              '%s: the cover and the other page are found: %s' % (what, res.summary()))
        marked = [i.get('href') for i in ET.fromstring(z.read(name)).iter(
            '{http://www.idpf.org/2007/opf}item') if 'svg' in (i.get('properties') or '').split()]
        check('package', marked == ['../text/front.xhtml', '../text/map.xml'],
              '%s: the rebuilt page is marked: %s' % (what, marked))


# ----------------------------------------------------------------------------------
def test_entities(workdir):
    print('\n=== characters written by their HTML names ===')
    res, z = fixed(workdir, 'entities')
    want = original(workdir, 'entities', 'p1.xhtml').replace(
        b'<a href="gone.xhtml">three</a>', b'<span>three</span>')
    check('entities', z.read('p1.xhtml') == want, 'only the dead link changes in a page with text')
    root = parsed(z.read('p2.xhtml'))
    check('entities', root.findtext('.//%stitle' % SVG) == 'Caf\u00e9 & Bar',
          'an image page is rebuilt, its description intact: %s' % res.ledger)
    check('entities', res.cover_fixed, 'the cover is repaired: %s' % res.details)
    check('entities', not res.notable_skips, 'nothing is unparsable: %s' % res.notable_skips)

    text = '<p>&lt;b&gt; &amp;nbsp; <![CDATA[&nbsp;]]>&nbsp;&eacute;</p>'
    root = fixer.parse_xhtml(text)
    check('entities', root is not None and root.text == '<b> &nbsp; &nbsp;\u00a0\u00e9',
          'what is not such a name is read as before: %r' % (root.text if root is not None else None))
    check('entities', fixer.parse_xhtml('<p>&nothing;</p>') is None,
          'a name HTML does not have is an error')

    for what, changes, unreadable in (
            ('like these', (), False),
            ('that is cut off', [('p2.xhtml', b'</html>', b'')], True),
            ('in a language of its own', [('p2.xhtml', b'1999/xhtml', b'2002/06/xhtml2/')], True)):
        res, z = fixed(workdir, 'entities', changes)
        check('entities', fixer.has_unreadable_page(res.path) == unreadable
              and (b'<svg' in z.read('p2.xhtml')) != unreadable,
              'a page %s is %s' % (what, 'left alone' if unreadable else 'repaired'))
    check('entities', not fixer.has_unreadable_page(__file__), 'what is not a book has no pages')


# ----------------------------------------------------------------------------------
def test_verification(workdir):
    print('\n=== the check before a book is replaced ===')
    res, z = fixed(workdir, 'imagename')
    image = parsed(z.read('p1.xhtml')).find('.//%simage' % SVG)
    check('imagename', image is not None and image.get(XLINK + 'href') == "Tom%20&%20Jerry's.png",
          'an image with & and an apostrophe in its name is found again: %s' % res.problems)

    # ---- what was wrong with a book before is no reason to refuse it ----
    res, z = fixed(workdir, 'svgnone', [('p1.xhtml', b'"map.png"', b'"gone.png"')])
    check('verify', res.svg_repaired == 1 and b'xMidYMid meet' in z.read('p1.xhtml'),
          'a page is repaired although its image is missing: %s' % res.problems)
    res, z = fixed(workdir, 'linknames', [('p1.xhtml', b'</p>', b'')])
    check('verify', res.dead_links == 1 and b'gone.xhtml' not in z.read('p1.xhtml'),
          'a page is repaired although it is not well-formed: %s' % res.problems)
    res, z = fixed(workdir, 'svgnone', without='mimetype')
    check('verify', res.changed and 'mimetype' not in z.namelist(),
          'a book without a mimetype entry is repaired: %s' % res.problems)

    # ---- what the run did is ----
    def problems(changes=(), without=None):
        """What the check says if a run did this to a sound book."""
        now = os.path.join(workdir, 'damaged.epub')
        altered(os.path.join(workdir, 'fixtures-src', 'svgnone.epub'), now, changes, without)
        return fixer.verify_epub(os.path.join(workdir, 'fixtures-src', 'svgnone.epub'), now,
                                 {'p1.xhtml'})

    check('verify', problems([('p1.xhtml', b'"none"', b'"xMidYMid meet"')]) == [],
          'a page that is only repaired passes')
    for what, damage, said in (
            ('a page that no longer parses', dict(changes=[('p1.xhtml', b'</div>', b'')]),
             'not well-formed XML: p1.xhtml'),
            ('a link to an image that is not there',
             dict(changes=[('p1.xhtml', b'"map.png"', b"'gone.png'")]),
             'broken image ref in p1.xhtml: gone.png'),
            ('a lost file', dict(without='map.png'), 'entries lost: map.png'),
            ('a file it had no business with',
             dict(changes=[('content.opf', b'Fixture', b'Changed')]),
             'unexpectedly modified: content.opf'),
            ('a lost mimetype', dict(without='mimetype'), 'entries lost: mimetype')):
        found = problems(**damage)
        check('verify', said in found, '%s is refused: %s' % (what, found))

    # ---- and whatever happens then, there is a book ----
    # Windows refuses to replace a file that another program has open, such as a virus scanner.
    real, sleep = os.replace, time.sleep
    for what, refusals in (('a moment', 2), ('good', 10 ** 6)):
        work = os.path.join(workdir, 'in-use.epub')
        shutil.copy(os.path.join(workdir, 'fixtures-src', 'svgnone.epub'), work)
        tries = []

        def in_use(source, target):
            tries.append(target)
            if len(tries) <= refusals:
                raise PermissionError('in use')
            real(source, target)

        os.replace, time.sleep = in_use, lambda _seconds: None
        try:
            res = fixer.fix_epub(work)
        finally:
            os.replace, time.sleep = real, sleep
        left = [f for f in os.listdir(workdir) if f.startswith('in-use')]
        with zipfile.ZipFile(work) as z:
            same = z.read('p1.xhtml') == original(workdir, 'svgnone', 'p1.xhtml')
        check('verify', left == ['in-use.epub'] and bool(res.error) == same == (what == 'good'),
              'a book that is in use for %s is %s: %s' % (
                  what, 'still there' if same else 'repaired', res.error or 'no error'))

    # no run breaks anything, so the check has to say so by itself
    altered(os.path.join(workdir, 'fixtures-src', 'svgnone.epub'), work,
            [('content.opf', b'Fixture', b'Black & white')])
    with open(work, 'rb') as f:
        untouched = f.read()
    real, fixer.verify_epub = fixer.verify_epub, lambda *_args: ['broken']
    try:
        res, done = fixer.fix_epub(work), fixer.make_readable(work)
    finally:
        fixer.verify_epub = real
    with open(work, 'rb') as f:
        check('verify', f.read() == untouched and res.problems == ['broken'] and not res.changed
              and not done, 'a copy that does not pass the check never takes the place of the book')


def test_sizes(workdir):
    """Only an image that is shown large is a full-page image. Every page is named after how large
    a browser shows the one on it, or ``unclear-`` if the engine has no way to tell."""
    print('\n=== how large an image is shown ===')
    res, z = fixed(workdir, 'sizes')
    why = {e['page']: '%(category)s, %(reason)s' % e for e in res.ledger}
    pages = [n for n in z.namelist() if n.endswith('.xhtml')]
    for name in pages:
        if name.startswith('full-'):
            check('sizes', 'viewBox="0 0 1200 1800"' in page(z, name),
                  '%s is rebuilt: %s' % (name, why[name]))
        else:
            category = 'too-narrow' if name.startswith('small-') else 'unreadable-css'
            check('sizes', z.read(name) == original(workdir, 'sizes', name)
                  and why[name].startswith(category),
                  '%s is left as it is: %s' % (name, why[name]))

    res, z = fixed(workdir, 'sizes', min_width_percent=0.0)
    left = [n for n in pages if '<svg' not in page(z, n)]
    check('sizes', left == ['small-svg-icon.xhtml', 'small-hidden.xhtml'],
          'from 0%% on only a hidden image stays, and one that is small by itself: %s' % left)


# ----------------------------------------------------------------------------------
#: Every page the engine can rebuild is rebuilt, so more of it is at work than by default.
REFERENCE_SETTINGS = {'fix_captioned': True, 'fix_multi_image': True}


def test_reference(workdir, reference, record):
    print('\n=== reference books ===')
    lib = os.path.join(workdir, 'lib')
    shutil.copytree(reference, lib)

    books = []
    for dp, _dn, fn in os.walk(lib):
        for f in fn:
            if f.lower().endswith(('.epub', '.kepub')):
                books.append(os.path.join(dp, f))
    books.sort()
    check('reference', books, 'found %d books' % len(books))

    decisions = {}
    for b in books:
        name = os.path.relpath(b, lib).replace(os.sep, '/')
        r = fixer.fix_epub(b, REFERENCE_SETTINGS)
        if r.error:
            check('reference', False, '%s errored: %s' % (name, r.error))
        if r.problems:
            check('reference', False, '%s failed verification: %s' % (name, r.problems[0]))
        decisions[name] = [r.summary()] + sorted('%(page)s: %(action)s, %(category)s' % e
                                                 for e in r.ledger)

    # beside the books, which are not in the repository either
    path = os.path.join(reference, 'decisions.json')
    if record:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(decisions, f, ensure_ascii=False, indent=1)
        print('  recorded in %s' % path)
    elif not os.path.exists(path):
        check('reference', False, 'nothing to compare with, --record writes %s' % path)
    else:
        with open(path, encoding='utf-8') as f:
            recorded = json.load(f)
        for name in sorted(set(recorded) | set(decisions)):
            was, now = recorded.get(name, []), decisions.get(name, [])
            check('reference', was == now, '%s: %s' % (name, now[0] if now else 'book is missing'))
            for word, lines, others in (('was', was, now), ('now', now, was)):
                for line in lines:
                    if line not in others:
                        print('          %s  %s' % (word, line))

    print('\n=== idempotency ===')
    second = {'image_pages': 0, 'svg_repaired': 0, 'covers': 0, 'changed': 0}
    for b in books:
        r = fixer.fix_epub(b, REFERENCE_SETTINGS)
        second['image_pages'] += r.image_pages
        second['svg_repaired'] += r.svg_repaired
        second['covers'] += 1 if r.cover_fixed else 0
        second['changed'] += 1 if r.changed else 0
    check('idempotent', second['image_pages'] == 0, 'no image pages rewritten on second run')
    check('idempotent', second['svg_repaired'] == 0, 'no svg repairs on second run')
    check('idempotent', second['covers'] == 0, 'no covers touched on second run')
    check('idempotent', second['changed'] == 0, 'no book reported as changed on second run')


# ----------------------------------------------------------------------------------
def main():
    args = [a for a in sys.argv[1:] if a != '--record']
    reference = None
    if args:
        reference = args[0]
    elif os.path.isdir(os.environ.get('EPLF_REFERENCE_LIB', '')):
        reference = os.environ['EPLF_REFERENCE_LIB']

    workdir = tempfile.mkdtemp(prefix='eplf-tests-')
    try:
        test_fixtures(workdir)
        test_links(workdir)
        test_svg(workdir)
        test_covers(workdir)
        test_rebuilt_pages(workdir)
        test_encodings(workdir)
        test_make_readable(workdir)
        test_file_names(workdir)
        test_package(workdir)
        test_entities(workdir)
        test_verification(workdir)
        test_sizes(workdir)
        if reference and os.path.isdir(reference):
            test_reference(workdir, reference, '--record' in sys.argv)
        else:
            print('\n=== reference books SKIPPED ===')
            print('  pass a folder of books as argv[1] or set EPLF_REFERENCE_LIB')
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    print('\n%d checks, %d failures' % (CHECKS[0], len(FAILURES)))
    for f in FAILURES:
        print('   !!', f)
    return 1 if FAILURES else 0


if __name__ == '__main__':
    sys.exit(main())
