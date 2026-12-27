#!/usr/bin/env python3
"""The layout-fixing engine.

Deliberately free of calibre and Qt imports so it can be exercised headlessly with a plain
Python interpreter. Everything the GUI needs is reachable through :func:`analyze_epub` and
:func:`fix_epub`.

Two defects are repaired:

1. Full-page images that the reader clips or pushes off the page. A page qualifies when its
   ``<body>`` holds a single image and no text, and the image resolves to at least
   ``min_width_percent`` of the column. Such pages are rewritten as a self-contained SVG page
   object so the SVG renderer fits the image in both dimensions instead of the CSS cascade.

2. Covers and other SVG pages carrying ``preserveAspectRatio="none"``, which stretches the image.
   These are repaired in place; the cover additionally gets a dark letterbox background.

Detection is structural and never keys off class names: the real CSS cascade is resolved (linked
stylesheets, ``<style>`` blocks and inline attributes, with specificity) to determine how wide an
image is actually displayed. This is what makes the engine work across books from any producer.
"""

from __future__ import annotations

import codecs
import copy
import html
import io
import os
import posixpath
import re
import struct
import time
import unicodedata
import zipfile
from functools import lru_cache
from html.entities import name2codepoint
from urllib.parse import unquote
from xml.etree import ElementTree as ET

XHTML_NS = 'http://www.w3.org/1999/xhtml'
SVG_NS = 'http://www.w3.org/2000/svg'
XLINK_NS = 'http://www.w3.org/1999/xlink'
XH = '{%s}' % XHTML_NS
SVG = '{%s}' % SVG_NS
XLINK = '{%s}' % XLINK_NS
XML_NS = 'http://www.w3.org/XML/1998/namespace'
XML_LANG = '{%s}lang' % XML_NS

#: The namespaces whose attributes a generated page can hold, and the prefixes it knows them by.
ATTRIBUTE_PREFIXES = {XML_NS: 'xml', 'http://www.idpf.org/2007/ops': 'epub'}

COVER_MARKER = 'epub-layout-fix:cover-bg'

#: Skip categories that may hide a genuine miss. Everything else is expected and stays quiet.
NOTABLE_SKIPS = frozenset({
    'captioned-candidate', 'multi-image', 'too-narrow', 'unreadable-image',
    'missing-image', 'no-src', 'svg-no-viewbox', 'unparsable', 'fixed-layout', 'interactive',
    'unreadable-css',
})

TRACKED_PROPS = frozenset({
    'width', 'max-width', 'height', 'max-height',
    'margin-left', 'margin-right', 'padding-left', 'padding-right',
    'box-sizing', 'display',
})

DEFAULT_SETTINGS = {
    'fix_images': True,
    'min_width_percent': 80.0,
    'fix_covers': True,
    'dark_cover': True,
    'cover_color': '#000000',
    'preserve_anchors': True,
    'fix_captioned': False,
    'fix_multi_image': False,
}


# --------------------------------------------------------------------------------------
# Image dimensions - parsed from file headers, no imaging library required
# --------------------------------------------------------------------------------------

def image_size(data):
    """Return ``(width, height)`` or ``None`` if the format is not understood."""
    if not data or len(data) < 24:
        return None

    # SVG is text; its width and height are what a browser goes by, and the viewBox has to do for
    # files that have none or only a share of the page
    head = data[:2048].decode('utf-8', 'replace')
    if re.search(r'<svg\b', head, re.I | re.S):
        text = data[:10000].decode('utf-8', 'replace')         # up to the end of the tag at least
        svg = next((el.attributes for el in find_elements(text) if el.tag == 'svg'), {})
        box = re.split(r'[\s,]+', svg.get('viewbox', '').strip())
        for size in ([svg.get('width', '').strip(), svg.get('height', '').strip()], box[2:]):
            dims = tuple(round(_pixels(v) or _pixels(v + 'px') or 0) for v in size)
            if len(dims) == 2 and min(dims) > 0:
                return dims
        return None

    if data[:8] == b'\x89PNG\r\n\x1a\n':
        w, h = struct.unpack('>II', data[16:24])
        return (w, h) if w and h else None

    if data[:3] == b'GIF':
        w, h = struct.unpack('<HH', data[6:10])
        return (w, h) if w and h else None

    # WebP - RIFF container with three sub-formats, each storing the size differently
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        fourcc = data[12:16]
        if fourcc == b'VP8 ' and len(data) >= 30:
            w = struct.unpack('<H', data[26:28])[0] & 0x3FFF
            h = struct.unpack('<H', data[28:30])[0] & 0x3FFF
            return (w, h) if w and h else None
        if fourcc == b'VP8L' and len(data) >= 25:
            b = struct.unpack('<I', data[21:25])[0]
            return ((b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1)
        if fourcc == b'VP8X' and len(data) >= 30:
            w = (data[24] | (data[25] << 8) | (data[26] << 16)) + 1
            h = (data[27] | (data[28] << 8) | (data[29] << 16)) + 1
            return w, h
        return None

    # BMP - signed 32-bit little-endian; height may be negative for top-down bitmaps
    if data[:2] == b'BM' and len(data) >= 26:
        w, h = struct.unpack('<ii', data[18:26])
        h = abs(h)
        return (w, h) if w > 0 and h > 0 else None

    # JPEG - walk the segment chain to a start-of-frame marker
    if data[:2] == b'\xff\xd8':
        i = 2
        n = len(data)
        while i < n - 9:
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker == 0xFF:                                 # a fill byte in front of the marker
                i += 1
                continue
            if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack('>HH', data[i + 5:i + 9])
                return (w, h) if w and h else None
            seg = struct.unpack('>H', data[i + 2:i + 4])[0]
            if seg < 2:
                return None
            i += 2 + seg
    return None


# --------------------------------------------------------------------------------------
# A small CSS cascade - just enough to answer "how wide is this image displayed?"
# --------------------------------------------------------------------------------------

#: The page everything is worked out for, in CSS pixels. Its shape is that of most readers.
PAGE_WIDTH, PAGE_HEIGHT = 1000, 1333

#: From how many pixels on an image counts as full-page if its size does not depend on the page
FULL_PAGE_PIXELS = 800

#: Pixels per unit, for the units that do not depend on the page. Text is 16 pixels high.
UNITS = {'px': 1, 'pt': 96 / 72, 'pc': 16, 'in': 96, 'cm': 96 / 2.54, 'mm': 9.6 / 2.54,
         'em': 16, 'rem': 16, 'ex': 8, 'ch': 8}

#: The same for those that do
PAGE_UNITS = {'vw': PAGE_WIDTH / 100, 'vh': PAGE_HEIGHT / 100,
              'vmin': PAGE_WIDTH / 100, 'vmax': PAGE_HEIGHT / 100}

_LENGTH_RE = re.compile(r'([+-]?(?:\d+(?:\.\d+)?|\.\d+))(%|[a-z]*)$')

#: Takes the place of what cannot be told here: a size like ``calc(50% - 1em)``, and what a selector
#: asks for besides tag, class and id
UNREADABLE = '?'
_CALCULATED_RE = re.compile(r'[\w-]*\([^()]*\)')
_CONDITION_RE = re.compile(r'\[[^\]]*\]|:[\w-]+(?:\([^()]*\))?')

#: Conditions that no element meets by itself on a page that was just opened
NEVER_MET = frozenset({':before', ':after', ':first-letter', ':first-line',
                       ':hover', ':active', ':focus', ':visited'})

#: The properties that take sizes, and the words that can stand for one
SIZE_PROPS = TRACKED_PROPS - {'box-sizing', 'display'} | {'margin', 'padding'}
SIZE_WORDS = frozenset({'auto', 'none', 'inherit', 'initial', 'unset', 'revert',
                        'min-content', 'max-content', 'fit-content', UNREADABLE})
_RULE_RE = re.compile(r'([^{}]+)\{([^{}]*)\}')
_COMMENT_RE = re.compile(r'/\*.*?\*/', re.S)
#: @charset, @import and @namespace: they end with a semicolon, not with a block
_STATEMENT_RE = re.compile(r'@[\w-]+[^;{}]*;')
_ATRULE_RE = re.compile(r'@(media|supports)\b([^{]*)\{', re.I)
_COMPOUND_RE = re.compile(r'^([a-zA-Z][\w-]*|\*)?((?:[.#][\w-]+|\?)*)$')
_ZERO_RE = re.compile(r'^0(\.0+)?[a-z%]*$')


def _pixels(value):
    """A length in pixels, or ``None`` if it is not one or depends on the page."""
    m = _LENGTH_RE.match(value)
    if not m:
        return None
    number, unit = float(m.group(1)), m.group(2)
    if not number and not unit:                                # only a zero can do without a unit
        return 0.0
    return number * UNITS[unit] if unit in UNITS else None


def _media_applies(queries):
    """Whether an @media block counts on the screen of a reader with our page.

    What is meant for print, for phones or for Kindle does not. Neither does a block asking for
    something not known here: the rules for the usual case are outside of such blocks.
    """
    def met(feature):
        name, _colon, value = [part.strip() for part in feature.partition(':')]
        if name == 'orientation':
            return value == 'portrait'
        limit, length = re.match(r'(min|max)-(?:device-)?(width|height)$', name), _pixels(value)
        if not limit or length is None:
            return False
        size = PAGE_WIDTH if limit.group(2) == 'width' else PAGE_HEIGHT
        return size >= length if limit.group(1) == 'min' else size <= length

    def applies(query):
        negated, medium = re.match(r'(?:(not)\s+|only\s+)?([\w-]*)', query).groups()
        return bool(negated) != (medium in ('', 'all', 'screen')
                                 and all(met(f) for f in re.findall(r'\(([^()]*)\)', query)))

    return any(applies(query.strip()) for query in queries.lower().split(','))


def _flatten_at_rules(css):
    """Unwrap the @media/@supports blocks that count, so the rules inside are still seen, and drop
    the other ones along with the statements that would be taken for a part of the next rule."""
    css = _STATEMENT_RE.sub('', _COMMENT_RE.sub('', css))
    out = []
    i = 0
    while True:
        m = _ATRULE_RE.search(css, i)
        if not m:
            out.append(css[i:])
            break
        out.append(css[i:m.start()])
        depth, j = 1, m.end()
        while j < len(css) and depth:
            if css[j] == '{':
                depth += 1
            elif css[j] == '}':
                depth -= 1
            j += 1
        kind, condition = m.group(1).lower(), m.group(2).strip()
        if (_media_applies(condition) if kind == 'media'
                else not re.match(r'not\b', condition, re.I)):
            out.append(_flatten_at_rules(css[m.end():j - 1]))
        i = j
    return ''.join(out)


def _length(value, whole):
    """A size as ``(pixels, fixed)``, or ``None`` if there is none, as with ``auto``.

    ``whole`` is what a percentage is a share of, in the same form. A size is ``fixed`` if it stays
    the same however large the page is.
    """
    m = _LENGTH_RE.match(value or '')
    if not m:
        return None
    number, unit = float(m.group(1)), m.group(2)
    if unit == '%':
        return whole[0] * number / 100, whole[1]
    if unit in PAGE_UNITS:
        return number * PAGE_UNITS[unit], False
    pixels = _pixels(value)
    return None if pixels is None else (pixels, True)


def _is_size(value):
    """Whether a browser accepts this as a size: it skips what it cannot read, like ``1..5%``."""
    return value in SIZE_WORDS or _length(value, (0, True)) is not None


def _declarations(text):
    """The inside of a rule or of a ``style`` attribute as ``{prop: (value, important)}``."""
    decls = {}
    for part in text.split(';'):
        c = part.find(':')
        if c < 1:
            continue
        prop = part[:c].strip().lower()
        val = part[c + 1:].strip()
        if not prop or not val:
            continue
        important = bool(re.search(r'!\s*important', val, re.I))
        val = re.sub(r'!\s*important', '', val, flags=re.I).strip().lower()
        if prop in SIZE_PROPS:
            calculated = '(' in val
            while calculated:                                  # from the innermost brackets out
                val, calculated = _CALCULATED_RE.subn(UNREADABLE, val)
            if not all(map(_is_size, val.split())):
                continue
        if val and (important or not decls.get(prop, ('', False))[1]):
            decls.pop(prop, None)                              # to the end, for the shorthands
            decls[prop] = (val, important)
    return decls


@lru_cache(maxsize=16)                                         # most pages share their stylesheets
def parse_css(css):
    """-> list of ``(selector, {prop: (value, important)})`` in source order."""
    rules = []
    if not css:
        return rules
    for m in _RULE_RE.finditer(_flatten_at_rules(css)):
        selector_text, body = m.group(1).strip(), m.group(2)
        if not selector_text or selector_text.startswith('@'):
            continue
        decls = _declarations(body)
        if not decls:
            continue
        for sel in re.split(r',(?![^(]*\))', selector_text):   # not the comma in ':is(a, b)'
            sel = sel.strip()
            if sel:
                rules.append((sel, decls))
    return rules


def expand_box_shorthand(decls):
    """The declarations of a rule in their order, with ``margin``/``padding`` shorthands expanded
    into their left/right longhands."""
    for prop, (value, important) in decls.items():
        if prop not in ('margin', 'padding'):
            yield prop, (value, important)
            continue
        tok = value.split()
        if len(tok) == 1:
            left = right = tok[0]
        elif len(tok) in (2, 3):
            left = right = tok[1]
        else:
            right, left = tok[1], tok[3]
        yield prop + '-left', (left, important)
        yield prop + '-right', (right, important)


def specificity(selector):
    plain, conditions = _CONDITION_RE.subn('', selector)
    a = len(re.findall(r'#[\w-]+', plain))
    b = len(re.findall(r'\.[\w-]+', plain)) + conditions
    c = len(re.findall(r'(?:^|[\s>+~])([a-zA-Z][\w-]*)', plain))
    return a, b, c


def _compound_matches(compound, node):
    m = _COMPOUND_RE.match(compound)
    tag = (m.group(1) or '').lower()
    if tag and tag != '*' and tag != node['tag']:
        return False
    for bit in re.findall(r'[.#][\w-]+', m.group(2) or ''):
        name = bit[1:]
        if bit[0] == '.':
            if name not in node['classes']:
                return False
        elif node['id'] != name:
            return False
    return True


def selector_matches(selector, chain):
    """Match ``selector`` against ``chain`` (root-first; the target is ``chain[-1]``).

    Tags, classes and ids are understood, and what they are inside of. ``None`` means that all of
    that is right but the selector asks for more, as ``p:first-child`` and ``h1 + p`` do: the rule
    may apply or not.
    """
    if NEVER_MET.intersection(_CONDITION_RE.findall(selector)):
        return False
    known = re.split(r'[+~]', _CONDITION_RE.sub(UNREADABLE, selector))[-1]
    steps = re.findall(r'(>?)\s*([^\s>]+)', known)            # 'a > b c': ('', a), ('>', b), ('', c)
    if not steps or not all(_COMPOUND_RE.match(compound) for _child, compound in steps):
        return False

    def fits(step, i):
        """Whether ``chain[i]`` matches this step, and what is above it the steps before."""
        child, compound = steps[step]
        if i < 0 or not _compound_matches(compound, chain[i]):
            return False
        above = [i - 1] if child else range(i - 1, -1, -1)
        return not step or any(fits(step - 1, up) for up in above)

    return fits(len(steps) - 1, len(chain) - 1) and (known == selector or None)


def computed_styles(chain, rules, doubtful=False):
    """Resolve :data:`TRACKED_PROPS` for every node in ``chain``.

    Some CSS leaves two possibilities, and ``doubtful`` selects the other one: that a rule applies
    which only may, and that a calculated size is nothing instead of everything.
    """
    result = []
    for idx in range(len(chain)):
        sub = chain[:idx + 1]
        matching = []
        for order, (sel, decls) in enumerate(rules):
            matches = selector_matches(sel, sub)
            if matches or matches is None and doubtful:
                matching.append((specificity(sel), order, decls))
        matching.sort(key=lambda t: (t[0], t[1]))

        # an inline style attribute comes last, but what a stylesheet calls important stands
        acc = {}
        for decls in [t[2] for t in matching] + [chain[idx]['inline']]:
            for prop, (val, important) in expand_box_shorthand(decls):
                if prop not in TRACKED_PROPS:
                    continue
                if prop in acc and acc[prop][1] and not important:
                    continue
                if val == UNREADABLE:
                    val = '0' if doubtful else '100%'
                acc[prop] = (val, important)
        result.append({p: v for p, (v, _imp) in acc.items()})
    return result


def is_nonzero(value):
    if not value or value in ('0', 'auto', 'inherit', 'initial', 'none'):
        return False
    return not _ZERO_RE.match(value)


# --------------------------------------------------------------------------------------
# Markup - found in the text itself, so that an edit leaves the rest of the page as it was
# --------------------------------------------------------------------------------------

#: One tag. Comments, CDATA sections and processing instructions are matched whole, so nothing
#: inside them is taken for one.
_MARKUP_RE = re.compile(
    r'<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>'
    r'|<(/?)([a-z_][\w:.-]*)((?:[^<>"\']|"[^"]*"|\'[^\']*\')*)>', re.I | re.S)
_ATTRIBUTE_RE = re.compile(r'([\w:.-]+)\s*=\s*("[^"]*"|\'[^\']*\')')


class Element(object):
    """One element, and where it sits in the text it was found in.

    ``text[start:inner]`` is the start tag, ``text[inner:close]`` what it holds and
    ``text[close:end]`` the end tag. An element that is never closed holds nothing.
    """

    def __init__(self, tag, attributes, start, inner, parent):
        self.tag = tag
        self.attributes = attributes
        self.start, self.inner = start, inner
        self.close = self.end = inner
        self.parent = parent

    def around(self, tag):
        """The nearest element of that name with this one inside it, or ``None``."""
        el = self.parent
        while el is not None and el.tag != tag:
            el = el.parent
        return el


def find_elements(text):
    """Every element of a page in document order, names without their prefix, values decoded."""
    found, unclosed = [], []
    for m in _MARKUP_RE.finditer(text):
        if m.group(2) is None:                                 # a comment, not a tag
            continue
        tag = m.group(2).split(':')[-1].lower()
        if m.group(1):
            for i in reversed(range(len(unclosed))):
                if unclosed[i].tag == tag:
                    unclosed[i].close, unclosed[i].end = m.span()
                    del unclosed[i:]
                    break
            continue
        attributes = {name.lower(): html.unescape(value[1:-1])
                      for name, value in _ATTRIBUTE_RE.findall(m.group(3))}
        el = Element(tag, attributes, m.start(), m.end(), unclosed[-1] if unclosed else None)
        found.append(el)
        if not m.group(3).endswith('/'):
            unclosed.append(el)
    return found


# --------------------------------------------------------------------------------------
# Archive helpers
# --------------------------------------------------------------------------------------

def open_epub(path):
    """The book as an open zip file, with its file names read as UTF-8.

    That is what names in an EPUB are written in, but not every tool sets the zip flag that says
    so. ``zipfile`` takes the names for the code page of an old PC then: they match nothing in the
    book, and writing them back would rename the files for good.
    """
    zf = zipfile.ZipFile(path)
    for info in zf.infolist():
        if info.flag_bits & 0x800:                             # says that it is UTF-8
            continue
        try:
            info.filename = info.filename.encode('cp437').decode('utf-8')
        except UnicodeError:                                   # not UTF-8 after all
            continue
        zf.NameToInfo[info.filename] = info
    return zf


def resolve_path(base_entry, relative):
    """Resolve ``relative`` against ``base_entry``'s folder, returning a zip entry name.

    As in a browser, spaces around the link do not count and the root is as far up as it goes.
    """
    if not relative:
        return None
    rel = relative.strip().split('#')[0].split('?')[0]
    if not rel or rel.startswith(('http:', 'https:', 'data:', 'mailto:')):
        return None
    try:
        rel = unquote(rel)
    except Exception:
        pass
    if rel.startswith('/'):
        return rel.lstrip('/')
    path = posixpath.join('/', posixpath.dirname(base_entry), rel)
    return posixpath.normpath(path).replace('\\', '/').lstrip('/')


def _same_name(name):
    """A file name with everything taken out that a reader may overlook: case, and whether an
    accent is part of its letter or a character of its own."""
    return unicodedata.normalize('NFC', name).casefold()


def is_missing(base_entry, href, names):
    """Whether a link in ``base_entry`` points at a file the book does not contain.

    A file whose name only differs in case or Unicode form counts as present: many readers open
    it, and a link that may work is not ours to remove.
    """
    if re.match(r'\s*[a-z][a-z0-9+.-]*:', href, re.I):          # http:, mailto: and so on
        return False
    target = resolve_path(base_entry, href)
    if not target or target in names:
        return False
    return _same_name(target) not in {_same_name(n) for n in names}


_XML_DECLARATION_RE = re.compile(
    r'\s*<\?xml\b[^>]*?\bencoding\s*=\s*["\']([\w.:-]+)["\']', re.I)


def _declared_encoding(text):
    m = _XML_DECLARATION_RE.match(text)
    return m.group(1) if m else 'utf-8'


def _decode(data):
    """A file's bytes as text. -> ``(text, intact)``

    By the rules of XML the byte order mark says what a file is written in, then its declaration,
    and it is UTF-8 if there is neither. Where that turns out wrong, the text is good enough to
    look things up in but no longer ``intact``: writing it back would destroy every character that
    could not be read.
    """
    if data[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        encoding = 'utf-16'
    elif data.startswith(codecs.BOM_UTF8):
        encoding = 'utf-8'
    else:
        encoding = _declared_encoding(data[:200].decode('latin-1'))
    try:
        text = data.decode(encoding).lstrip('\ufeff')
        codecs.lookup(_declared_encoding(text))                # what it would be written back in
        return text, True
    except (UnicodeDecodeError, LookupError):
        return data.decode('utf-8', 'replace').lstrip('\ufeff'), False


def _encode(text):
    """A changed file in the encoding it declares, so that the declaration stays true."""
    return text.encode(_declared_encoding(text), 'xmlcharrefreplace')


#: What Windows writes the letters of a language in. For every other language that is cp1252.
_CODE_PAGES = {
    'cp1250': 'bs bos cs ces cze hr hrv hu hun pl pol ro ron rum sk slk slo sl slv sq sqi alb',
    'cp1251': 'be bel bg bul mk mkd mac ru rus sr srp uk ukr',
    'cp1253': 'el ell gre',
    'cp1254': 'az aze tr tur',
    'cp1255': 'he heb yi yid',
    'cp1256': 'ar ara fa fas per ur urd',
    'cp1257': 'et est lt lit lv lav',
    'cp1258': 'vi vie',
    'cp874': 'th tha',
    'cp932': 'ja jpn',
    'cp949': 'ko kor',
    'gb18030': 'zh zho chi',
}

#: Where a page says what it is written in
_SAID_RE = re.compile(r'(<\?xml\b[^>]*?\bencoding\s*=\s*["\']|<meta\b[^>]*?\bcharset\s*=\s*["\']?\s*)'
                      r'([\w.:-]+)', re.I | re.A)

#: A byte that could not be read, the way that ``surrogateescape`` leaves it in a text
_STRAY_RE = re.compile('[\udc80-\udcff]+')


def _likely_encoding(data, language):
    """What a file is written in if it is not what it says first: the next that it says, or what is
    usual for the language of the book. Most pages say UTF-8 or Latin-1 whatever they are."""
    for _where, name in _SAID_RE.findall(data.decode('latin-1')):
        try:
            name = codecs.lookup(name).name
        except LookupError:
            continue
        if name not in ('ascii', 'iso8859-1') and not name.startswith('utf'):
            return name
    return next((page for page, languages in _CODE_PAGES.items() if language in languages.split()),
                'cp1252')


def _read_as(encoding, data):
    """Bytes as text, with the character of the same number for each that is none in the encoding."""
    return _STRAY_RE.sub(lambda m: m.group().encode('ascii', 'surrogateescape').decode('latin-1'),
                         data.decode(encoding, 'surrogateescape'))


def _reread(data, encoding):
    """The text of a file that is not in the encoding it declares, without losing a byte of it.

    If it is UTF-8 for the most part, only the rest is in the likely encoding. Otherwise all of it is,
    also two characters that happen to be one in UTF-8, such as an ``\u00c4`` before a quote.
    """
    text = data.decode('utf-8', 'surrogateescape')
    strays = sum(map(len, _STRAY_RE.findall(text)))
    if 2 * strays >= sum(c > '\x7f' for c in text):
        text = _read_as(encoding, data)
    else:
        text = _STRAY_RE.sub(
            lambda m: _read_as(encoding, m.group().encode('ascii', 'surrogateescape')), text)
    return _SAID_RE.sub(r'\1utf-8', text)


def _text(zf, name):
    try:
        return _decode(zf.read(name))[0]
    except KeyError:
        return None


def _is_intact(zf, name):
    """Whether every character of a file could be read, so that it may be written back."""
    return _decode(zf.read(name))[1]


def find_opf(zf, names):
    for el in find_elements(_text(zf, 'META-INF/container.xml') or ''):
        if el.tag == 'rootfile' and el.attributes.get('full-path') in names:
            return el.attributes['full-path']
    for n in names:
        if n.lower().endswith('.opf'):
            return n
    return None


def opf_version(opf_text):
    package = next((el for el in find_elements(opf_text or '') if el.tag == 'package'), None)
    return package.attributes.get('version', '2.0') if package else '2.0'


def epub_version(path):
    """The EPUB version of a book on disk, e.g. ``'3.0'``. ``None`` if it cannot be read.

    Used to decide whether the book needs upgrading before the fixes are applied - the
    ``properties="svg"`` manifest attribute only exists in EPUB 3.
    """
    try:
        with open_epub(path) as zf:
            names = [i.filename for i in zf.infolist() if not i.filename.endswith('/')]
            opf_name = find_opf(zf, names)
            if not opf_name:
                return None
            return opf_version(_text(zf, opf_name))
    except Exception:                                         # noqa: BLE001 - caller decides
        return None


def is_epub3(path):
    v = epub_version(path)
    return bool(v and v.startswith('3'))


def _manifest(zf, opf_name):
    """The ``<item>`` elements of the package file."""
    opf = _text(zf, opf_name) if opf_name else None
    return [el for el in find_elements(opf or '') if el.tag == 'item']


def content_documents(zf, names, opf_name):
    """Content documents, driven by the OPF manifest with an extension scan as backstop.

    The manifest is authoritative (it finds documents with unusual extensions), but a page that
    is missing from the manifest should still be seen, hence the union.
    """
    found = []
    for item in _manifest(zf, opf_name):
        if re.search(r'xhtml\+xml|text/html', item.attributes.get('media-type', ''), re.I):
            entry = resolve_path(opf_name, item.attributes.get('href'))
            if entry and entry in names and entry not in found:
                found.append(entry)
    for n in names:
        if re.search(r'\.(x?html?|xhtm)$', n.lower()) and n not in found:
            found.append(n)
    return found


#: A character written by its name. CDATA sections are matched whole, since in there it is just text.
_ENTITY_RE = re.compile(r'<!\[CDATA\[.*?\]\]>|&(\w+);', re.S)


def parse_xhtml(text):
    """The root element of a page, or ``None`` if the page is not well-formed.

    Names like ``&nbsp;`` are HTML's. XML only knows them from a DOCTYPE, which books often leave
    out and ElementTree does not look into, so they are replaced by their numbers here.
    """
    def by_number(m):
        code = name2codepoint.get(m.group(1))
        return '&#%d;' % code if code else m.group()

    try:
        return ET.fromstring(_ENTITY_RE.sub(by_number, text))
    except ET.ParseError:
        return None


#: What XML takes for markup although it is text, after everything that may look like it
_LOOSE_RE = re.compile(r'<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|&(?:#\d+|#x[\da-f]+|(\w+));'
                       r'|&|<(?![^\W\d]|[:/!?])', re.S | re.I)


def _as_xml(text):
    """The text of a file with every ``&`` and ``<`` that is no markup written as XML wants them. So
    are names that only HTML has. A file with names of its own stays as it is."""
    def written(m):
        if m.group() in ('&', '<'):
            return html.escape(m.group())
        if m.group(1) is None or m.group(1) in ('amp', 'apos', 'gt', 'lt', 'quot'):
            return m.group()
        code = name2codepoint.get(m.group(1))
        return chr(code) if code else '&amp;' + m.group()[1:]

    return text if '<!ENTITY' in text else _LOOSE_RE.sub(written, text)


def _body_of(root):
    body = root.find(XH + 'body')
    return root.find('body') if body is None else body


def has_unreadable_page(path):
    """Whether a book has a page that the fixes leave alone because it is not well-formed."""
    try:
        with open_epub(path) as zf:
            names = [i.filename for i in zf.infolist() if not i.filename.endswith('/')]
            pages = (parse_xhtml(_text(zf, name))
                     for name in content_documents(zf, names, find_opf(zf, names)))
            return any(root is None or _body_of(root) is None for root in pages)
    except Exception:                                         # noqa: BLE001 - the fixes report it
        return False


def _title_of(root):
    """The page's title on one line, or ``''``."""
    title = next((el for el in root.iter() if el.tag in (XH + 'title', 'title')), None)
    return ' '.join((title.text or '').split()) if title is not None else ''


def _is_landmark(link):
    """Whether a link is an entry of the EPUB 3 landmarks list."""
    nav = link.around('nav')
    return nav is not None and 'landmarks' in nav.attributes.get('epub:type', '').split()


def _declared_cover(zf, names, opf_name):
    """The page the book itself calls its cover. Order matters - KFX-converted books leave only
    the manifest property."""
    for n in names:
        if not re.search(r'\.x?html?$', n.lower()):
            continue
        t = _text(zf, n)
        if t and re.search(r'name\s*=\s*"calibre:cover"', t, re.I):
            return n

    if opf_name:
        elements = find_elements(_text(zf, opf_name) or '')
        # manifest item flagged as the title page (the only marker KFX output leaves)
        covers = [el for el in elements if el.tag == 'item'
                  and 'calibre:title-page' in el.attributes.get('properties', '')]
        covers += [el for el in elements if el.tag == 'reference'
                   and el.attributes.get('type', '').lower() == 'cover']
        for el in covers:
            e = resolve_path(opf_name, el.attributes.get('href'))
            if e and e in names:
                return e

    # EPUB 3 has no guide; there the landmarks say which page is the cover
    for nav in nav_documents(zf, names, opf_name):
        for el in find_elements(_text(zf, nav)):
            if 'cover' in el.attributes.get('epub:type', '').split() and _is_landmark(el):
                e = resolve_path(nav, el.attributes.get('href'))
                if e and e in names:
                    return e
    return None


def find_cover_page(zf, names, opf_name):
    """Locate the cover page, unless there is anything to read on it.

    The cover gets a dark background and loses its margins, which would leave black text on black.
    A cover page with text on it is therefore treated like every other page. Without a declared
    cover, calibre's name for it is all there is to go by, but any title page may be called that.
    """
    cover = _declared_cover(zf, names, opf_name)
    if cover:
        return None if shows_text(zf, cover, names) else cover
    for n in names:
        if (n.lower().endswith('titlepage.xhtml')
                and re.search(r'<(?:\w+:)?(?:img|image)\b', _text(zf, n))
                and not shows_text(zf, n, names)):
            return n
    return None


# --------------------------------------------------------------------------------------
# Page classification
# --------------------------------------------------------------------------------------

class PageInfo(dict):
    """A classification result. ``action`` is one of rewrite / svg-repair / skip."""


def _skip(page, category, reason, dims=None):
    return PageInfo(page=page, action='skip', category=category, reason=reason, dims=dims)


#: Category and reason for a file whose bytes do not match the encoding it declares.
GARBLED = ('unparsable', 'the text is not in the encoding the file declares')


def _excerpt(text, limit=48):
    t = re.sub(r'\s+', ' ', text).strip()
    return t if len(t) <= limit else t[:limit] + '...'


#: A caption longer than this is prose with a picture in it, not a captioned plate.
CAPTION_LIMIT = 120

#: Share of the page height a caption is given when one is kept.
CAPTION_SHARE = 15


def _stylesheet_rules(zf, entry, names, root):
    """Every CSS rule that applies to this document, linked sheets and <style> blocks."""
    rules = []
    for link in root.iter(XH + 'link'):
        rel = (link.get('rel') or '').lower()
        if rel and 'stylesheet' not in rel:
            continue
        href = link.get('href')
        if not href:
            continue
        css_entry = resolve_path(entry, href)
        if css_entry and css_entry in names:
            rules.extend(parse_css(_text(zf, css_entry)))
    for style in root.iter(XH + 'style'):
        rules.extend(parse_css(''.join(style.itertext())))
    return rules


def _style_chain(el, parents):
    """``el`` with everything around it, outermost first, described the way
    :func:`computed_styles` expects."""
    chain_els = [el]
    while el in parents:
        el = parents[el]
        chain_els.append(el)
    chain_els.reverse()

    chain = []
    for el in chain_els:
        chain.append({
            'tag': el.tag.split('}')[-1].lower(),
            'classes': set((el.get('class') or '').split()),
            'id': el.get('id'),
            'inline': _declarations(el.get('style') or ''),
        })
    return chain


#: Elements whose text is about the page, not on it.
UNSEEN_TAGS = frozenset({'title', 'desc', 'metadata', 'script', 'style'})


def _texts_seen(body, rules, parents):
    """For every element with text of its own, whether that can be seen."""
    for el in body.iter():
        if not ((el.text or '') + ''.join(child.tail or '' for child in el)).strip():
            continue
        chain = _style_chain(el, parents)
        yield (not any(node['tag'] in UNSEEN_TAGS for node in chain)
               and not any(style.get('display') == 'none'
                           for style in computed_styles(chain, rules)))


def shows_text(zf, entry, names):
    """Whether there is anything to read on a page.

    Text the stylesheet hides does not count: covers often carry a heading that is only there for
    the table of contents. A page that cannot be parsed might hold anything, so it counts as text.
    """
    root = parse_xhtml(_text(zf, entry) or '')
    if root is None:
        return True
    body = _body_of(root)
    if body is None:
        return False
    rules = _stylesheet_rules(zf, entry, names, root)
    return any(_texts_seen(body, rules, {c: p for p in root.iter() for c in p}))


#: Elements that are part of a line of text: a width has no effect on them
INLINE_TAGS = frozenset({'a', 'abbr', 'b', 'big', 'cite', 'code', 'del', 'dfn', 'em', 'font', 'i',
                         'ins', 'kbd', 'q', 's', 'samp', 'small', 'span', 'strike', 'strong',
                         'sub', 'sup', 'tt', 'u', 'var'})


def _size_attribute(img, name):
    """What ``width="200"`` or ``height="50%"`` on an image would be as CSS."""
    m = re.match(r'\s*(\d+(?:\.\d+)?)(%?)', img.get(name) or '')
    return m and m.group(1) + (m.group(2) or 'px')


def _least(*sizes):
    return min(size for size in sizes if size)


def _inside_box(node, style, room, tall):
    """The width and the height a box has for what is in it, both as :func:`_length` has them."""
    if style.get('display', 'inline' if node['tag'] in INLINE_TAGS else 'block') == 'inline':
        return room, tall
    margin, padding = [sum((_length(style.get('%s-%s' % (kind, side)), room) or (0,))[0]
                           for side in ('left', 'right')) for kind in ('margin', 'padding')]
    width, most = [_length(style.get(prop), room) for prop in ('width', 'max-width')]
    if style.get('box-sizing') == 'border-box':                # the padding is part of both
        width, most = [size and (size[0] - padding, size[1]) for size in (width, most)]
    if not width:
        # widths are relative to the column, and the margins of the page are what makes it one
        width = room[0] - (0 if node['tag'] in ('html', 'body') else margin + padding), room[1]
    width, fixed = _least(width, most)
    height = _length(style.get('height'), tall) or tall
    return (max(width, 0), fixed), _least(height, _length(style.get('max-height'), tall))


def _image_width(style, img, dims, room, tall):
    """How wide an image is in the room it has, and what decides that: its ``width``, its
    ``height`` or the ``file``."""
    width = _length(style.get('width', _size_attribute(img, 'width')), room)
    height = _length(style.get('height', _size_attribute(img, 'height')), tall)
    highest = _length(style.get('max-height'), tall)
    if width:
        decides = 'width'
    elif height or highest and highest[0] < dims[1]:
        decides = 'height'
        height, fixed = _least(height or highest, highest)
        width = height * dims[0] / dims[1], fixed
    else:
        decides = 'file'
        width = dims[0], True
    shown = _least(width, _length(style.get('max-width'), room), room)
    if decides == 'height' and shown != width:                 # it would be higher if there was room
        decides = 'width'
    return shown, decides


def _step(node, size, room):
    """What a box or the image makes of the room it has, for the report: ``div=30%``."""
    if size[1] and not room[1]:
        return '%s=%gpx' % (node['tag'], round(size[0], 2))
    return '%s=%g%%' % (node['tag'], round(100 * size[0] / (room[0] or 1), 2))


def _measure_image(zf, entry, names, parents, rules, img, min_width_percent):
    """Resolve the cascade for one image and decide whether it is displayed full-page.

    -> a dict with ``src``, ``dims`` and ``full_page``, or one carrying ``skip`` when the image or
    what sizes it cannot be read. Split out of :func:`classify_page` so a page holding several
    images can have each of them measured the same way.
    """
    src = img.get('src')
    if not src:
        return {'skip': ('no-src', '<img> has no src attribute', None)}
    img_entry = resolve_path(entry, src)
    if not img_entry or img_entry not in names:
        return {'skip': ('missing-image', "src '%s' not in archive" % src, None)}

    dims = image_size(zf.read(img_entry))
    if not dims:
        ext = posixpath.splitext(img_entry)[1]
        return {'skip': ('unreadable-image',
                         "could not read dimensions of '%s' (%s)"
                         % (img_entry.split('/')[-1], ext), None)}

    chain = _style_chain(img, parents)
    comp = computed_styles(chain, rules)
    full_page, reason = _shows_full_page(chain, comp, img, dims, min_width_percent)
    other = computed_styles(chain, rules, doubtful=True)
    if full_page != _shows_full_page(chain, other, img, dims, min_width_percent)[0]:
        return {'skip': ('unreadable-css',
                         'CSS that cannot be followed decides how large the image is', dims)}

    overflow = []
    for node, style in zip(chain, comp):
        w = style.get('width')
        if not w or not re.match(r'^[\d.]+%$', w) or float(w[:-1]) < 100:
            continue
        ml, mr = style.get('margin-left', ''), style.get('margin-right', '')
        if (is_nonzero(ml) and ml != 'auto') or (is_nonzero(mr) and mr != 'auto'):
            overflow.append('%s width=%s margin=%s/%s' % (node['tag'], w, ml, mr))

    return {'src': src, 'img_entry': img_entry, 'dims': dims, 'full_page': full_page,
            'reason': reason, 'overflow': overflow, 'alt': img.get('alt')}


def _shows_full_page(chain, comp, img, dims, min_width_percent):
    """Whether an image is displayed full-page in these styles, and what that comes down to."""
    if any(style.get('display') == 'none' for style in comp):
        return False, 'the image is not displayed'

    # Every box takes its share of the one around it: a body at 39.961% holding an img at 100%
    # displays the image at ~40% of the column, not 100%. Testing only the img's own width
    # would misread deliberate ornaments as full-page images.
    room, tall, steps = (PAGE_WIDTH, False), (PAGE_HEIGHT, False), []
    for node, style in zip(chain[:-1], comp):
        inside, tall = _inside_box(node, style, room, tall)
        if inside != room:
            steps.append(_step(node, inside, room))
        room = inside
    shown, decides = _image_width(comp[-1], img, dims, room, tall)
    if steps and shown != room:
        steps.append(_step(chain[-1], shown, room))

    width, fixed = shown
    share = round(100 * width / PAGE_WIDTH, 2)
    if fixed:
        # from 0% on, as for the cover, it does not matter how small the page shows it
        full_page = max(width, 0 if min_width_percent else dims[0]) >= FULL_PAGE_PIXELS
        reason = 'effective width %gpx' % round(width, 2)
    else:
        full_page = share >= min_width_percent
        reason = 'effective width %s%%' % share
    if decides == 'height' and not fixed:
        high = round(100 * width * dims[1] / dims[0] / PAGE_HEIGHT, 2)
        full_page = full_page or high >= min_width_percent
        reason = 'effective height %s%%, width %s%%' % (high, share)
    elif decides == 'file':
        reason = 'width auto, intrinsic %dpx%s' % (dims[0], '' if width == dims[0] else ', ' + reason)
    if steps:
        reason += ' [%s]' % ' x '.join(steps)
    return full_page, reason


def _caption_markup(body, img):
    """Everything on the page but the image, serialised, so a caption keeps its own markup.

    -> ``(markup, ids)`` with the ids that are part of the markup, or ``('', [])`` if the caption
    holds something that cannot be moved to another page as it is, like a formula.

    Namespaces are stripped from the copy before serialising: ElementTree would otherwise emit
    ``<html:h1>`` with the prefix declared on an ancestor that is not being copied, and the page
    would not be well-formed. The template's root declares XHTML as the default namespace, so
    bare tags inherit it, and ``epub:``, so that prefix can stay on the attributes.
    """
    rest = copy.deepcopy(body)
    parents = {c: p for p in rest.iter() for c in p}
    # the image, and then every box that was only there to hold it
    el = list(rest.iter())[list(body.iter()).index(img)]
    while el is not rest:
        box, at = parents[el], list(parents[el]).index(el)
        if at:
            box[at - 1].tail = (box[at - 1].tail or '') + (el.tail or '')
        else:
            box.text = (box.text or '') + (el.tail or '')
        box.remove(el)
        if len(box) or (box.text or '').strip():
            break
        el = box

    ids = []
    for node in rest.iter():
        if node.tag.startswith('{') and not node.tag.startswith(XH):
            return '', []
        node.tag = node.tag.split('}')[-1]
        for key in [k for k in node.attrib if k.startswith('{')]:
            namespace, name = key[1:].split('}')
            value = node.attrib.pop(key)
            if namespace in ATTRIBUTE_PREFIXES:
                node.set('%s:%s' % (ATTRIBUTE_PREFIXES[namespace], name), value)
        ids += [i for i in (node.get('id'), node.get('name') if node.tag == 'a' else None) if i]
    return (_xml_escape(rest.text or '')
            + ''.join(ET.tostring(child, encoding='unicode') for child in rest)).strip(), ids


#: Category and reason for a page whose size is set by the publisher.
FIXED_LAYOUT = ('fixed-layout', 'the page has a fixed size of its own')


def _is_fixed_layout(root):
    """Whether a page states its own size in pixels, as the pages of fixed-layout books do."""
    for el in root.iter():
        if el.tag.split('}')[-1] == 'meta' and (el.get('name') or '').lower() == 'viewport':
            size = el.get('content') or ''
            return bool(re.search(r'\bwidth\s*=\s*\d', size, re.I)
                        and re.search(r'\bheight\s*=\s*\d', size, re.I))
    return False


#: Elements that play or show something of their own, which a rebuilt page has no place for.
MEDIA_TAGS = frozenset({'video', 'audio', 'object', 'embed', 'iframe', 'canvas'})


def _lost_by_rebuilding(entry, names, root, body, imgs, parents):
    """What a rebuilt page would no longer have, as ``(category, reason)``, or ``None``.

    A rebuilt page holds its pictures, their descriptions and the places other pages link to.
    """
    if _is_fixed_layout(root):
        return FIXED_LAYOUT
    for el in body.iter():
        tag = el.tag.split('}')[-1].lower()
        if tag in MEDIA_TAGS:
            return 'interactive', 'there is a <%s> on the page' % tag
    for img in imgs:
        if img.get('usemap'):
            return 'interactive', 'parts of the image are links'
        el = img
        while el in parents:
            el = parents[el]
            href = el.get('href') if el.tag.split('}')[-1].lower() == 'a' else None
            if href and not is_missing(entry, href, names):
                return 'interactive', 'the image is a link to %s' % href
    return None


def classify_page(zf, entry, names, min_width_percent, allow_captioned=False, allow_multi=False):
    """Classify one content document.

    Returns ``None`` only when the page holds no image at all; every image-bearing page yields a
    result, so nothing is ever dropped without a recorded reason.

    ``allow_captioned`` and ``allow_multi`` opt into rewriting the two shapes that are otherwise
    only reported: one image with a short caption, and several images with no text at all.
    """
    text = _text(zf, entry)
    if text is None:
        return None
    has_img = re.search(r'<img\b', text, re.I) is not None
    has_svg = re.search(r'<svg\b', text, re.I) is not None
    if not has_img and not has_svg:
        return None
    if not _is_intact(zf, entry):
        return _skip(entry, *GARBLED)

    root = parse_xhtml(text)
    if root is None:
        return _skip(entry, 'unparsable', 'XHTML did not parse as XML')

    body = _body_of(root)
    if body is None:
        return None

    # ---- already an SVG page object: repair the attribute, never rewrite ----
    svgs = body.findall('.//' + SVG + 'svg')
    if svgs:
        needy = []
        for sv in svgs:
            if sv.find('.//' + SVG + 'image') is None:
                continue  # drawn, not a picture: a rule is meant to be stretched
            par = sv.get('preserveAspectRatio')
            vb = sv.get('viewBox')
            if vb and par and par.strip().lower() != 'none':
                continue
            if vb and not par:
                continue  # unset defaults to xMidYMid meet, which is already correct
            needy.append(sv)
        if not needy:
            return _skip(entry, 'already-svg-ok', 'SVG page object already correct')
        if all(not sv.get('viewBox') for sv in needy):
            return _skip(entry, 'svg-no-viewbox', 'SVG has no viewBox; cannot set meet safely')
        if _is_fixed_layout(root):
            return _skip(entry, *FIXED_LAYOUT)
        return PageInfo(page=entry, action='svg-repair', category='svg-stretched',
                        reason='preserveAspectRatio=none on %d svg element(s)' % len(needy),
                        dims=None)

    imgs = body.findall('.//' + XH + 'img') or body.findall('.//img')
    if not imgs:
        return None

    rules = _stylesheet_rules(zf, entry, names, root)
    parents = {c: p for p in root.iter() for c in p}

    def measure(img):
        return _measure_image(zf, entry, names, parents, rules, img, min_width_percent)

    # Preserve every id: the TOC or page-list can link to "page.xhtml#anchor", and replacing
    # the markup wholesale would break those destinations. <a name> is an older way to say the
    # same, so it counts as one.
    body_id = body.get('id')
    anchor_ids = []
    for el in body.iter():
        for a in (el.get('id'), el.get('name') if el.tag in (XH + 'a', 'a') else None):
            if a and a != body_id and a not in anchor_ids:
                anchor_ids.append(a)
    title = _title_of(root) or posixpath.splitext(posixpath.basename(entry))[0]
    lang = next((el.get(name) for el in (body, root) for name in (XML_LANG, 'lang')
                 if el.get(name)), None)

    def rewrite(category, measured, reason, caption=None, caption_ids=()):
        first = measured[0]
        lost = _lost_by_rebuilding(entry, names, root, body, imgs, parents)
        if lost:
            return _skip(entry, lost[0], lost[1], first['dims'])
        return PageInfo(page=entry, action='rewrite', category=category, reason=reason,
                        images=measured, caption=caption,
                        src=first['src'], img_entry=first['img_entry'], dims=first['dims'],
                        overflow=[o for m in measured for o in m['overflow']],
                        body_id=body_id, anchor_ids=[a for a in anchor_ids if a not in caption_ids],
                        alt=first['alt'], title=title, lang=lang,
                        direction=body.get('dir') or root.get('dir'))

    body_text = ''.join(body.itertext()).strip()
    if body_text:
        captioned = len(imgs) == 1 and len(body_text) <= CAPTION_LIMIT
        detail = ('%d image(s) + %d chars: "%s"'
                  % (len(imgs), len(body_text), _excerpt(body_text)))
        if not captioned:
            return _skip(entry, 'has-text', detail)
        if not allow_captioned:
            return _skip(entry, 'captioned-candidate', detail)
        m = measure(imgs[0])
        if 'skip' in m:
            return _skip(entry, m['skip'][0], m['skip'][1], m['skip'][2])
        if not m['full_page']:
            return _skip(entry, 'too-narrow', m['reason'], m['dims'])
        if not all(_texts_seen(body, rules, parents)):
            return _skip(entry, 'captioned-candidate', 'text that the book hides would show')
        caption, caption_ids = _caption_markup(body, imgs[0])
        if not caption:
            return _skip(entry, 'captioned-candidate', 'caption could not be preserved')
        return rewrite('captioned-image', [m],
                       '%s, caption kept (%d chars)' % (m['reason'], len(body_text)), caption,
                       caption_ids)

    if len(imgs) != 1:
        if not allow_multi:
            return _skip(entry, 'multi-image',
                         '%d images on one page; rewriting would drop all but one' % len(imgs))
        measured = []
        for img in imgs:
            m = measure(img)
            if 'skip' in m:
                return _skip(entry, m['skip'][0], m['skip'][1], m['skip'][2])
            measured.append(m)
        thin = [m for m in measured if not m['full_page']]
        if thin:
            return _skip(entry, 'too-narrow',
                         '%d of %d images below the threshold: %s'
                         % (len(thin), len(measured), thin[0]['reason']), thin[0]['dims'])
        return rewrite('multi-image', measured,
                       '%d images stacked, each %s of the page height'
                       % (len(measured), '%d%%' % (100 // len(measured))))

    m = measure(imgs[0])
    if 'skip' in m:
        return _skip(entry, m['skip'][0], m['skip'][1], m['skip'][2])
    if not m['full_page']:
        return _skip(entry, 'too-narrow', m['reason'], m['dims'])
    return rewrite('full-page-image', [m], m['reason'])


# --------------------------------------------------------------------------------------
# Rewriting
# --------------------------------------------------------------------------------------

def _xml_escape(s):
    return (s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
             .replace('"', '&quot;'))


#: A rebuilt page, written as calibre itself would write it: the ``<meta>`` ends the head, and no line
#: break ends the file. Or else a polish that writes every page anew would change it in the next run.
SVG_PAGE_TEMPLATE = """<?xml version='1.0' encoding='utf-8'?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"%(lang)s>
  <head>
    <title>%(title)s</title>
    <style type="text/css">
      @page { margin: 0; padding: 0; }
      html { margin: 0; padding: 0; height: 100%%; }
      body { margin: 0; padding: 0; height: 100%%; text-align: center; }
      div.fullpage { margin: 0; padding: 0; height: %(block)s;
                     text-align: center; page-break-inside: avoid; }
      svg { display: block; margin: 0 auto; padding: 0; height: 100%%; }%(caption_css)s
    </style>
    <meta http-equiv="Content-Type" content="text/html; charset=utf-8"/>
  </head>
  <body%(body_id)s>
%(blocks)s%(caption)s
</body>
</html>"""

CAPTION_CSS = """
      div.eplf-caption { margin: 0; padding: 0 5%%; height: %d%%;
                         text-align: center; overflow: hidden; }""" % CAPTION_SHARE

SVG_BLOCK_TEMPLATE = ('<div class="fullpage">%(anchors)s<svg xmlns="http://www.w3.org/2000/svg" '
                      'xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" '
                      'width="100%%" height="100%%" viewBox="0 0 %(w)d %(h)d" '
                      'preserveAspectRatio="xMidYMid meet"%(a11y)s>%(svg_title)s'
                      '<image width="%(w)d" height="%(h)d" xlink:href="%(src)s"/></svg></div>')

#: id of the <title> the accessible name points at
SVG_TITLE_ID = 'eplf-img-title'


def build_svg_page(title, images, body_id=None, anchor_ids=(), preserve_anchors=True,
                   caption=None, lang=None, direction=None):
    """A self-contained image document.

    ``images`` is a list of ``{src, dims, alt}``. One of them fills the page; several are stacked
    and share the height equally. A ``caption`` is kept below the image, which costs it
    ``CAPTION_SHARE`` percent of the page.

    No ``width:100%`` anywhere - these are block boxes, so auto width already fills the column;
    forcing 100% adds the reader's injected side margins on top and pushes the image right.
    No ``vh`` units either: Adobe RMSDK (Kobo, Tolino, PocketBook) ignores them silently.

    Each image's ``alt`` becomes the SVG's accessible name; without it a rewritten page would
    lose its only accessible description. An empty one says that the image is decoration, and
    screen readers have to pass over the SVG as they did over the image.
    """
    anchors = ''
    body_attr = ''
    if preserve_anchors:
        if body_id:
            body_attr = ' id="%s"' % _xml_escape(body_id)
        anchors = ''.join('<span id="%s"></span>' % _xml_escape(a) for a in anchor_ids if a)

    caption = (caption or '').strip()
    available = (100 - CAPTION_SHARE) if caption else 100
    block_height = '%s%%' % round(available / float(len(images)), 4)

    blocks = []
    for i, image in enumerate(images):
        alt = (image.get('alt') or '').strip()
        # one id per page, so only the first image can own the aria reference
        title_id = SVG_TITLE_ID if i == 0 else '%s-%d' % (SVG_TITLE_ID, i)
        a11y = ' role="img" aria-labelledby="%s"' % title_id if alt else ' role="img"'
        if image.get('alt') == '':
            a11y = ' aria-hidden="true"'
        svg_title = ('<title id="%s">%s</title>' % (title_id, _xml_escape(alt))) if alt else ''
        w, h = image['dims']
        blocks.append(SVG_BLOCK_TEMPLATE % {
            'anchors': anchors if i == 0 else '', 'w': w, 'h': h,
            'src': _xml_escape(image['src']), 'a11y': a11y, 'svg_title': svg_title,
        })

    return SVG_PAGE_TEMPLATE % {
        'title': _xml_escape(title), 'body_id': body_attr,
        'lang': ''.join(' %s="%s"' % (name, _xml_escape(value)) for name, value in
                        (('xml:lang', lang), ('dir', direction)) if value),
        'blocks': '\n'.join(blocks),
        'caption': ('\n<div class="eplf-caption">%s</div>' % caption) if caption else '',
        'block': block_height, 'caption_css': CAPTION_CSS if caption else '',
    }


def repair_stretched_svg(text):
    """``preserveAspectRatio="none"`` -> ``"xMidYMid meet"``, leaving the rest of the page alone.

    Only elements carrying a ``viewBox`` are touched; without one there is nothing for ``meet``
    to fit against. An SVG without an ``<image>`` is left alone too: it is a rule or an ornament,
    and stretching those to the width of the column is what ``none`` is for.
    """
    elements = find_elements(text)
    images = [el.start for el in elements if el.tag == 'image']
    out, pos = [], 0
    for el in elements:
        if (el.tag != 'svg' or 'viewbox' not in el.attributes
                or not any(el.start < start < el.end for start in images)):
            continue
        out.append(text[pos:el.start])
        out.append(re.sub(r'preserveAspectRatio\s*=\s*(["\'])\s*none\s*\1',
                          'preserveAspectRatio="xMidYMid meet"', text[el.start:el.inner],
                          flags=re.I))
        pos = el.inner
    out.append(text[pos:])
    out = ''.join(out)
    return out, out != text


#: the class of everything around the picture on a cover page
COVER_BOX = 'eplf-cover'


def _mark_cover_boxes(text):
    """Give what is around the picture the class :func:`cover_rules` knows it by.

    -> ``(text, boxed)``, the second one says whether there is anything around it.
    """
    elements = find_elements(text)
    images = [el.start for el in elements if el.tag == 'image']
    boxes = [el for el in elements
             if el.tag != 'svg' and not el.around('svg') and el.around('body')
             and any(el.start < start < el.end for start in images)]
    out, pos = [], 0
    for el in boxes:
        classes = el.attributes.get('class', '').split()
        if COVER_BOX in classes:
            continue
        tag = re.sub(r'\s+class\s*=\s*("[^"]*"|\'[^\']*\')', '', text[el.start:el.inner])
        out.append(text[pos:el.start])
        out.append(re.sub(r'\s*>$', ' class="%s">' % _xml_escape(' '.join(classes + [COVER_BOX])),
                          tag))
        pos = el.inner
    out.append(text[pos:])
    return ''.join(out), bool(boxes)


#: closes the block opened by COVER_MARKER, so a re-run replaces exactly what it wrote before
COVER_END_MARKER = '/' + COVER_MARKER

#: The block written by a previous run. Books fixed by 0.1.0 carry only the opening marker, so there
#: it is everything up to ``</style>``: a re-run must not leave two conflicting rule sets behind.
_COVER_BLOCK_RE = re.compile(
    r'\n?[ \t]*/\*\s*' + re.escape(COVER_MARKER) + r'\s*\*/'
    r'.*?(?:/\*\s*' + re.escape(COVER_END_MARKER) + r'\s*\*/|(?=\s*</style>))'
    r'[ \t]*\n?[ \t]*', re.S | re.I)


def cover_rules(color=None, boxed=False, drawn=True):
    """The rules a patched-in-place cover page needs.

    Three problems have to be solved, and only the last one is cosmetic:

    * the page's own stylesheet reaches the ``<svg>`` through a class selector - calibre writes
      ``.calibreN { height: auto; width: auto }`` - which outranks the ``height="100%"``
      presentation attribute and leaves the cover sized by the UA default. A class selector beats
      a bare type selector, so these overrides have to be ``!important``. The width then follows
      from the height, which on a phone is more than the screen has: hence the ``max-width``.
    * ``height: 100%`` only means something if what is around the ``<svg>`` has a height itself, and
      the ``<div>`` calibre puts it in has none. A browser engine makes the cover as wide as the
      page then, and on anything but a phone that is higher than the page.
    * ``@page { margin: 5pt }`` and ``body { margin: 0 5pt }`` survive from the book's stylesheet
      and put a gutter around what should be a full-bleed page.

    Only a ``boxed`` cover gets the selector for the box, and only one that is ``drawn``, as an SVG,
    the rule for that. A polish that removes unused CSS would take them out anywhere else, and the
    next run would put them back.

    ``color`` paints the letterbox bands. ``None`` means the setting is off, and that is stated as
    ``transparent`` rather than left unsaid: a cover page can already carry a background of its
    own - books put through the PowerShell script this was ported from carry
    ``svg { background-color: #000000 }`` - and saying nothing would leave those bands black with
    the setting switched off. The declaration is ``!important`` either way, so it also overrides a
    background the publisher chose deliberately.

    It is ``html body`` and ``body svg`` because the page may well have rules for ``html, body`` and
    ``svg``, and calibre's *Check book* calls it an error to have a selector twice.
    """
    bg = ' background-color: %s !important;' % (color or 'transparent')
    box = ', body .' + COVER_BOX if boxed else ''
    svg = ('            body svg { display: block; margin: 0 auto !important; padding: 0;\n'
           '                       width: auto !important; max-width: 100%% !important;\n'
           '                       height: 100%% !important;%s }\n' % bg) if drawn else ''
    return ('\n            /* %s */\n'
            '            @page { margin: 0; padding: 0; }\n'
            '            html, html body%s { margin: 0 !important; padding: 0 !important;\n'
            '                              height: 100%% !important;%s }\n'
            '%s            /* %s */\n        '
            % (COVER_MARKER, box, bg, svg, COVER_END_MARKER))


def _squeezed(css):
    """CSS without what calibre changes about it when it writes a page: the spaces, the semicolon
    at the end of a rule, and colours that can be shorter."""
    css = re.sub(r'\s+', '', css.lower()).replace(';}', '}')
    return re.sub(r'#([0-9a-f])\1([0-9a-f])\2([0-9a-f])\3(?![0-9a-f])', r'#\1\2\3', css)


def set_cover_background(text, color=None):
    """Make the cover page full-bleed, optionally with letterbox bands.

    Idempotent: a previous run's block is replaced whole rather than patched, so re-running with a
    different colour cannot leave two conflicting rule sets behind. It stays if it says the same,
    or a polish or beautify and this would take turns in changing the page.
    """
    came = text
    text, boxed = _mark_cover_boxes(text)
    rules = cover_rules(color, boxed, any(el.tag == 'svg' for el in find_elements(text)))

    block = _COVER_BLOCK_RE.search(text)
    if block:
        if _squeezed(block.group()) == _squeezed(rules):
            return text, text != came
        return text[:block.start()] + rules + text[block.end():], True

    m = re.search(r'</style>', text, re.I)
    if m:
        return text[:m.start()] + rules + text[m.start():], True
    # in front of the <meta> that calibre moves to the end of the head whenever it writes a page
    m = re.search(r'(?:\s*<meta\b[^>]*\bhttp-equiv[^>]*>)?\s*</head>', text, re.I)
    if m:
        block = '\n    <style type="text/css">%s</style>' % rules
        return text[:m.start()] + block + text[m.start():], True
    return came, False


def mark_svg_pages(opf_text, opf_name, pages):
    """The package file with ``properties="svg"`` on the manifest items of ``pages``.

    EPUB 3 only - the attribute is not part of the EPUB 2 schema. Matching is done on the
    *resolved* href so percent-encoded and ``./``-prefixed entries still match.
    """
    if not opf_version(opf_text).startswith('3'):
        return opf_text

    out, pos = [], 0
    for el in find_elements(opf_text):
        if el.tag != 'item' or resolve_path(opf_name, el.attributes.get('href')) not in pages:
            continue
        properties = el.attributes.get('properties', '').split()
        if 'svg' in properties:
            continue
        item = re.sub(r'\s+properties\s*=\s*("[^"]*"|\'[^\']*\')', '', opf_text[el.start:el.inner])
        out.append(opf_text[pos:el.start])
        out.append(re.sub(r'\s*(/?>)$', ' properties="%s"\\1' % ' '.join(properties + ['svg']), item))
        pos = el.inner
    out.append(opf_text[pos:])
    return ''.join(out)


# --------------------------------------------------------------------------------------
# Archive rebuild + verification
# --------------------------------------------------------------------------------------

def write_epub(src_path, dest_path, replacements):
    """Rebuild the archive with ``mimetype`` first and STORED, everything else as it was."""
    with open_epub(src_path) as zin:
        infos = [i for i in zin.infolist() if not i.filename.endswith('/')]
        ordered = ([i for i in infos if i.filename == 'mimetype']
                   + [i for i in infos if i.filename != 'mimetype'])
        with zipfile.ZipFile(dest_path, 'w') as zout:
            for info in ordered:
                if info.filename == 'mimetype':
                    ctype = zipfile.ZIP_STORED
                elif info.compress_type == zipfile.ZIP_STORED:
                    ctype = zipfile.ZIP_STORED
                else:
                    ctype = zipfile.ZIP_DEFLATED
                data = replacements.get(info.filename)
                data = _encode(data) if isinstance(data, str) else zin.read(info.filename)
                zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                zi.compress_type = ctype
                zi.external_attr = info.external_attr
                zi.internal_attr = info.internal_attr
                zi.create_system = info.create_system
                zout.writestr(zi, data)


def _put_in_place(new_path, path):
    """Let a finished file take the place of the old one.

    Windows refuses that as long as another program has one of them open, and a virus scanner does
    for a moment with every new file.
    """
    for _attempt in range(50):
        try:
            return os.replace(new_path, path)
        except PermissionError:
            time.sleep(0.1)
    os.replace(new_path, path)


def _broken_refs(text, entry, names):
    """The files the SVGs on a page refer to and the book does not contain."""
    refs = [el.attributes.get('xlink:href', '') for el in find_elements(text)]
    return {resolve_path(entry, ref) for ref in refs if is_missing(entry, ref, names)}


def verify_epub(original_path, new_path, changed):
    """Return a list of problems; empty means the rebuild is sound.

    Only what this run broke is a problem. A fault the book arrived with stays its own, and is no
    reason to throw the repairs away.
    """
    problems = []
    with open_epub(original_path) as zo, open_epub(new_path) as zn:
        old = {i.filename: i for i in zo.infolist() if not i.filename.endswith('/')}
        new = {i.filename: i for i in zn.infolist() if not i.filename.endswith('/')}

        missing = set(old) - set(new)
        if missing:
            problems.append('entries lost: %s' % ', '.join(sorted(missing)))
        added = set(new) - set(old)
        if added:
            problems.append('unexpected entries: %s' % ', '.join(sorted(added)))

        first = zn.infolist()[0]
        if first.filename != 'mimetype':
            if 'mimetype' in old:
                problems.append("first entry is '%s', not 'mimetype'" % first.filename)
        elif first.compress_type != zipfile.ZIP_STORED:
            problems.append('mimetype is not stored uncompressed')

        for name in changed:
            if not re.search(r'\.(x?html?|opf)$', name.lower()):
                continue
            was, now = _text(zo, name), _text(zn, name)
            if now is None:
                problems.append('changed entry missing: %s' % name)
                continue
            if parse_xhtml(now) is None and parse_xhtml(was) is not None:
                problems.append('not well-formed XML: %s' % name)
            for target in sorted(_broken_refs(now, name, set(new))
                                 - _broken_refs(was, name, set(old))):
                problems.append('broken image ref in %s: %s' % (name, target))

        for name, info in old.items():
            if name in changed or name not in new:
                continue
            if new[name].CRC != info.CRC:
                problems.append('unexpectedly modified: %s' % name)
    return problems


def _save(path, target, replacements):
    """Write a book with some of its files replaced, unless that breaks something. -> problems"""
    tmp = target + '.eplf-tmp'
    try:
        write_epub(path, tmp, replacements)
        problems = verify_epub(path, tmp, set(replacements))
        if not problems:
            _put_in_place(tmp, target)
        return problems
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# --------------------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------------------

class Result(object):
    """Outcome of analysing or fixing one book."""

    def __init__(self, path):
        self.path = path
        self.image_pages = 0
        self.svg_repaired = 0
        self.cover_fixed = False
        self.skipped = 0
        self.dead_links = 0
        self.ledger = []          # dicts: page, action, category, reason, width, height
        self.details = []         # human-readable lines
        self.problems = []
        self.changed = False
        self.error = None

    @property
    def notable_skips(self):
        return [e for e in self.ledger
                if e['action'] == 'skip' and e['category'] in NOTABLE_SKIPS]

    def summary(self):
        return ('%d image page(s), %d svg repair(s), cover %s, %d dead link(s), %d skipped'
                % (self.image_pages, self.svg_repaired,
                   'fixed' if self.cover_fixed else 'unchanged', self.dead_links, self.skipped))


def _record(result, info):
    """Put what :func:`classify_page` said about a page into the result."""
    width, height = info.get('dims') or (None, None)
    result.ledger.append({'page': info['page'], 'action': info['action'],
                          'category': info['category'], 'reason': info['reason'],
                          'width': width, 'height': height})
    if info['action'] == 'skip':
        result.skipped += 1
        if info['category'] in NOTABLE_SKIPS:
            result.details.append('skip %s [%s] %s%s'
                                  % (info['page'].split('/')[-1], info['category'], info['reason'],
                                     ' [%dx%d]' % info['dims'] if info.get('dims') else ''))


def _plan(zf, names, settings, result):
    """Work out every change without writing anything. -> ``{entry: new_text}``"""
    replacements = {}
    opf_name = find_opf(zf, names)
    opf_text = _text(zf, opf_name) if opf_name else None
    if opf_text and not _is_intact(zf, opf_name):
        _record(result, _skip(opf_name, *GARBLED))
        opf_text = None
    rebuilt = []

    # looked for even if covers are not to be repaired, since it is not a page like the others then
    cover_name = find_cover_page(zf, names, opf_name)

    if settings['fix_images']:
        for entry in content_documents(zf, names, opf_name):
            if cover_name and entry == cover_name:
                continue
            info = classify_page(zf, entry, names, settings['min_width_percent'],
                                 allow_captioned=settings.get('fix_captioned', False),
                                 allow_multi=settings.get('fix_multi_image', False))
            if info is None:
                continue

            _record(result, info)
            if info['action'] == 'skip':
                continue

            if info['action'] == 'svg-repair':
                new_text, changed = repair_stretched_svg(_text(zf, entry))
                if changed:
                    replacements[entry] = new_text
                    result.svg_repaired += 1
                    result.details.append('svg  %s preserveAspectRatio none -> xMidYMid meet'
                                          % entry.split('/')[-1])
                continue

            w, h = info['dims']
            replacements[entry] = build_svg_page(
                info['title'], info['images'],
                info.get('body_id'), info.get('anchor_ids') or (),
                settings['preserve_anchors'], caption=info.get('caption'), lang=info['lang'],
                direction=info['direction'])
            result.image_pages += 1
            kept = len(info.get('anchor_ids') or ()) + (1 if info.get('body_id') else 0)
            extra = ''
            if info['category'] == 'multi-image':
                extra = ' (%d images stacked)' % len(info['images'])
            elif info['category'] == 'captioned-image':
                extra = ' (caption kept)'
            result.details.append(
                'fix  %s [%dx%d] %s%s%s%s'
                % (entry.split('/')[-1], w, h, info['reason'], extra,
                   ('  OVERFLOW: ' + '; '.join(info['overflow'])) if info['overflow'] else '',
                   (' (kept %d anchor id(s))' % kept) if kept else ''))
            rebuilt.append(entry)

    # ---- cover ----
    if cover_name and settings['fix_covers']:
        if _fix_cover(zf, cover_name, names, settings, result, replacements):
            rebuilt.append(cover_name)

    # ---- navigation: drop links calibre left pointing at pages it deleted ----
    _repair_navigation(zf, names, opf_name, result, replacements)

    if opf_text and rebuilt:
        marked = mark_svg_pages(opf_text, opf_name, rebuilt)
        if marked != opf_text:
            replacements[opf_name] = marked

    return replacements


def nav_documents(zf, names, opf_name):
    """The EPUB 3 navigation documents, from the manifest ``properties="nav"`` flag."""
    found = []
    for item in _manifest(zf, opf_name):
        if 'nav' in item.attributes.get('properties', '').split():
            e = resolve_path(opf_name, item.attributes.get('href'))
            if e and e in names and e not in found:
                found.append(e)
    if not found:
        for n in names:
            if n.lower().endswith('nav.xhtml'):
                found.append(n)
    return found


def _landmark_entry(link, working):
    """What exists only for this dead landmark, or ``None`` for any other link.

    That is the ``<li>``, or the list and in the end the whole ``<nav>`` if no other entry is left
    in it, since a list may not be empty. ``working`` are the page's links that do lead somewhere;
    nothing that holds one of them goes.
    """
    if not _is_landmark(link):
        return None
    nav, item = link.around('nav'), link.around('li')
    if item is None or not nav.start < item.start < link.end <= item.end <= nav.end:
        return None

    def needed(el):
        return any(el.start < other.start < el.end for other in working)

    if needed(item):
        return None
    while item is not nav and not needed(item.parent):
        item = item.parent
    return item


#: What a dead link keeps as a ``<span>``: whatever is about its text and not about the link.
TEXT_ATTRIBUTES = frozenset({'id', 'class', 'style', 'title', 'dir', 'lang', 'xml:lang'})


def _unlinked(tag):
    """The ``<span>`` start tag for the ``<a>`` in ``tag``. A ``name`` is as good a place to link
    to as an ``id``, so it becomes one."""
    kept = [(name, value) for name, value in _ATTRIBUTE_RE.findall(tag)
            if name.lower() in TEXT_ATTRIBUTES]
    if 'id' not in [name.lower() for name, _value in kept]:
        kept += [('id', value) for name, value in _ATTRIBUTE_RE.findall(tag)
                 if name.lower() == 'name']
    return '<span%s>' % ''.join(' %s=%s' % pair for pair in kept)


def repair_nav_links(text, entry, names):
    """Neutralise references whose target is not in the archive.

    calibre's conversion replaces the publisher's cover page with a generated title page but
    leaves the navigation document pointing at the file it deleted, so "Cover" is a dead entry in
    the table of contents. A dangling link becomes a ``<span>``, which is what EPUB 3 expects for
    an unlinked heading, and keeps its ``id`` because other links may lead to it; in the landmarks
    list, where a bare ``<span>`` is not allowed, the whole entry goes.

    A ``<link rel="stylesheet">`` pointing at a stylesheet that was trimmed from the book is the
    same defect wearing different clothes - calibre leaves those behind too - and is simply
    removed, since a reader cannot load it either way.
    """
    dead, working = [], []
    for el in find_elements(text):
        if el.tag in ('a', 'link') and el.attributes.get('href'):
            (dead if is_missing(entry, el.attributes['href'], names) else working).append(el)

    edits = []
    for el in dead:
        gone = el if el.tag == 'link' else _landmark_entry(el, working)
        if gone is None:
            edits.append((el.start, el.inner, _unlinked(text[el.start:el.inner])))
            edits.append((el.close, el.end, '</span>'))
            continue
        start = gone.start
        while start > 0 and text[start - 1] in ' \t':           # take the indent with it
            start -= 1
        if start > 0 and text[start - 1] == '\n':
            start -= 1
        edits.append((start, gone.end, ''))

    out, pos = [], 0
    for start, end, new in sorted(edits):
        if start < pos:                                        # went with what it was inside of
            continue
        out.append(text[pos:start])
        out.append(new)
        pos = end
    out.append(text[pos:])
    return ''.join(out), [el.attributes['href'] for el in dead]


def _repair_navigation(zf, names, opf_name, result, replacements):
    """Every content document, not only the nav: a reference to a file calibre trimmed is the
    same defect wherever it appears."""
    seen = set()
    for nav in list(nav_documents(zf, names, opf_name)) + content_documents(zf, names, opf_name):
        if nav in seen:
            continue
        seen.add(nav)
        text = replacements.get(nav) or _text(zf, nav)
        if not text:
            continue
        fixed, dropped = repair_nav_links(text, nav, names)
        if not dropped:
            continue
        if nav not in replacements and not _is_intact(zf, nav):
            _record(result, _skip(nav, *GARBLED))
            continue
        replacements[nav] = fixed
        result.dead_links += len(dropped)
        result.details.append('link %s dropped %d reference(s) to missing file(s): %s'
                              % (nav.split('/')[-1], len(dropped), ', '.join(sorted(set(dropped)))))
        result.ledger.append({'page': nav, 'action': 'link-repair', 'category': 'dangling-link',
                              'reason': 'targets not in the archive: %s' % ', '.join(dropped),
                              'width': None, 'height': None})


def _fix_cover(zf, cover_name, names, settings, result, replacements):
    """Repair the cover page.

    A cover built from a plain ``<img>`` is rebuilt from the same template as any other full-page
    image, which is the stronger fix: the result carries no stylesheet links, so nothing from the
    book's own CSS can reach it. A cover that is already an SVG page object is patched in place
    instead - rewriting it would discard whatever the producer put there - and gets explicit
    overrides for the rules that otherwise defeat it. A rebuilt one gets the same block, since the
    next run finds an SVG page object there and would add it then.

    -> True when the page was rebuilt, so the caller can mark it ``properties="svg"``.
    """
    cover_text = _text(zf, cover_name)
    if not cover_text:
        return False
    colour = settings['cover_color'] if settings['dark_cover'] else None

    info = classify_page(zf, cover_name, names, 0.0)
    root = parse_xhtml(cover_text)
    if root is not None and _is_fixed_layout(root):
        info = _skip(cover_name, *FIXED_LAYOUT)
    if not _is_intact(zf, cover_name):
        info = _skip(cover_name, *GARBLED)
    if info is not None and info['category'] in ('fixed-layout', 'interactive', 'unparsable'):
        _record(result, info)
        return False
    if info is not None and info['action'] == 'rewrite':
        w, h = info['dims']
        page = build_svg_page(info['title'], info['images'],
                              info.get('body_id'), info.get('anchor_ids') or (),
                              settings['preserve_anchors'], lang=info['lang'])
        replacements[cover_name] = set_cover_background(page, colour)[0]
        result.image_pages += 1
        result.cover_fixed = True
        result.details.append('fix  %s (cover) [%dx%d] rebuilt as a full-page image'
                              % (cover_name.split('/')[-1], w, h))
        result.ledger.append({'page': cover_name, 'action': 'rewrite', 'category': 'cover-image',
                              'reason': 'cover rebuilt from the full-page template',
                              'width': w, 'height': h})
        return True

    dirty = False
    repaired, changed = repair_stretched_svg(cover_text)
    if changed:
        cover_text, dirty = repaired, True
        result.svg_repaired += 1
        result.details.append('svg  %s (cover) preserveAspectRatio none -> xMidYMid meet'
                              % cover_name.split('/')[-1])
        result.ledger.append({'page': cover_name, 'action': 'svg-repair',
                              'category': 'cover-stretched',
                              'reason': 'preserveAspectRatio=none on cover',
                              'width': None, 'height': None})

    # Always applied, colour or not: the sizing and margin overrides are the actual repair, and
    # without them the book's own .calibreN rule keeps the cover at its UA default size.
    styled, changed = set_cover_background(cover_text, colour)
    if changed:
        cover_text, dirty = styled, True
        result.details.append('css  %s (cover) full-bleed overrides%s'
                              % (cover_name.split('/')[-1],
                                 ' + letterbox %s' % colour if colour else ''))
    if dirty:
        replacements[cover_name] = cover_text
        result.cover_fixed = True
    return False


def make_readable(path):
    """Write the files again that calibre can only read in part. -> a line about each of them

    It takes a letter that is not in the encoding the file declares for ``\ufffd``, and drops an ``&``
    that is not written as XML wants it from any file but a page. If it saves the book then, for the
    upgrade to EPUB 3 for example, they are gone for good.
    """
    texts, done = {}, []
    try:
        with open_epub(path) as zf:
            names = [i.filename for i in zf.infolist() if not i.filename.endswith('/')]
            opf_name = find_opf(zf, names)
            opf_text = _text(zf, opf_name) if opf_name else ''
            language = next((opf_text[el.inner:el.close] for el in find_elements(opf_text)
                             if el.tag == 'language'), '')
            pages = content_documents(zf, names, opf_name)
            for name in names:
                if name not in pages and not re.search(r'\.(ncx|opf|svg|xml)$', name, re.I):
                    continue
                data, what = zf.read(name), []
                text, intact = _decode(data)
                if not intact:
                    if b'\0' in data:                          # that is no text
                        continue
                    encoding = _likely_encoding(data, re.split('[-_]', language.strip().lower())[0])
                    text = _reread(data, encoding)
                    what.append('is not in the encoding it declares, read as %s' % encoding)
                as_xml = text if name in pages else _as_xml(text)
                if as_xml != text:
                    what.append('has a bare & or <, written as XML wants them')
                if what:
                    texts[name] = as_xml
                    done.append('text %s %s' % (name.split('/')[-1], ', '.join(what)))
        return [] if not texts or _save(path, path, texts) else done
    except Exception:                                         # noqa: BLE001 - the fixes report it
        return []


def analyze_epub(path, settings=None):
    """Classify a book without writing anything."""
    settings = dict(DEFAULT_SETTINGS, **(settings or {}))
    result = Result(path)
    try:
        with open_epub(path) as zf:
            names = [i.filename for i in zf.infolist() if not i.filename.endswith('/')]
            replacements = _plan(zf, names, settings, result)
        result.changed = bool(replacements)
    except Exception as e:                                    # noqa: BLE001 - reported, not raised
        result.error = '%s: %s' % (type(e).__name__, e)
    return result


def fix_epub(path, settings=None, dest=None):
    """Apply the fixes. Writes in place unless ``dest`` is given.

    The rebuilt archive is verified before it replaces anything; on failure the original is left
    untouched and the problems are reported on the result.
    """
    settings = dict(DEFAULT_SETTINGS, **(settings or {}))
    result = Result(path)
    try:
        with open_epub(path) as zf:
            names = [i.filename for i in zf.infolist() if not i.filename.endswith('/')]
            replacements = _plan(zf, names, settings, result)

        if not replacements:
            return result

        result.problems = _save(path, dest or path, replacements)
        result.changed = not result.problems
    except Exception as e:                                    # noqa: BLE001 - reported, not raised
        result.error = '%s: %s' % (type(e).__name__, e)
    return result
