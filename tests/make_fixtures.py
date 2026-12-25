"""Build synthetic EPUBs covering cases the real library does not contain."""
import functools
import os
import shutil
import struct
import zipfile
import zlib

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
if os.path.isdir(OUT):
    shutil.rmtree(OUT)
os.makedirs(OUT)

CSS = """
.full { display:block; width:100%; margin:0 5pt; }
.imgfull { width:100%; height:auto; }
.small { display:block; width:35%; margin:0 5pt; }
"""


@functools.lru_cache(maxsize=None)
def png(w, h):
    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def webp_vp8l(w, h):
    """Minimal VP8L WebP header - only the dimensions need to be readable."""
    bits = (w - 1) | ((h - 1) << 14)
    payload = b"VP8L" + struct.pack("<I", 5) + b"\x2f" + struct.pack("<I", bits)[:4]
    body = b"WEBP" + payload
    return b"RIFF" + struct.pack("<I", len(body)) + body


def jpeg_fill(w, h):
    """The start of a JPEG file, with a byte more than needed in front of the marker of the size."""
    return (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
            + b"\xff\xff\xc0\x00\x11\x08" + struct.pack(">HH", h, w)
            + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01\xff\xd9")


def svg_img(w, h):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d"><rect width="%d" '
            'height="%d"/></svg>' % (w, h, w, h)).encode()


def page(body, head_extra=""):
    return ("""<?xml version='1.0' encoding='utf-8'?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">
  <head><title>p</title>
    <link rel="stylesheet" type="text/css" href="style.css"/>%s
  </head>
  <body class="full">
%s
  </body>
</html>
""" % (head_extra, body))


def opf(version, items, spine):
    """items are (id, href, media-type) or (id, href, media-type, properties)."""
    man = "\n".join(
        '    <item id="%s" href="%s" media-type="%s"%s/>'
        % (i[0], i[1], i[2], ' properties="%s"' % i[3] if len(i) > 3 else '')
        for i in items)
    sp = "\n".join('    <itemref idref="%s"/>' % s for s in spine)
    return """<?xml version='1.0' encoding='utf-8'?>
<package xmlns="http://www.idpf.org/2007/opf" version="%s" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>Fixture</dc:title><dc:language>en</dc:language>
    <dc:identifier id="uid">urn:uuid:fixture</dc:identifier>
  </metadata>
  <manifest>
%s
  </manifest>
  <spine>
%s
  </spine>
</package>
""" % (version, man, sp)


def build(name, files, first_stored=True):
    p = os.path.join(OUT, name)
    with zipfile.ZipFile(p, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip",
                   compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0"?><container version="1.0" '
                   'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="%s" media-type="application/oebps-package+xml"/>'
                   "</rootfiles></container>" % next(n for n in files if n.endswith(".opf")))
        for n, data in files.items():
            z.writestr(n, data)
    return p


# ---- 1. EPUB 2: properties="svg" must NOT be added ----
build("epub2.epub", {
    "style.css": CSS,
    "map.png": png(1200, 1800),
    "p1.xhtml": page('<div><img src="map.png" class="imgfull" alt=""/></div>'),
    "content.opf": opf("2.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "map.png", "image/png")], ["p1"]),
})

# ---- 2. percent-encoded manifest href ----
build("pcthref.epub", {
    "style.css": CSS,
    "map.png": png(1200, 1800),
    "a b.xhtml": page('<div><img src="map.png" class="imgfull" alt=""/></div>'),
    "content.opf": opf("3.0", [("p1", "a%20b.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "map.png", "image/png")], ["p1"]),
})

# ---- 3. WebP, SVG and JPEG images ----
build("webpsvg.epub", {
    "style.css": CSS,
    "a.webp": webp_vp8l(1000, 1500),
    "b.svg": svg_img(900, 1400),
    "c.jpg": jpeg_fill(800, 1300),
    "p1.xhtml": page('<div><img src="a.webp" class="imgfull" alt=""/></div>'),
    "p2.xhtml": page('<div><img src="b.svg" class="imgfull" alt=""/></div>'),
    "p3.xhtml": page('<div><img src="c.jpg" class="imgfull" alt=""/></div>'),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("p2", "p2.xhtml", "application/xhtml+xml"),
                               ("p3", "p3.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("i1", "a.webp", "image/webp"),
                               ("i2", "b.svg", "image/svg+xml"),
                               ("i3", "c.jpg", "image/jpeg")], ["p1", "p2", "p3"]),
})

# ---- 4. unknown image format, or one without a size -> must be reported, not silently dropped ----
build("badimg.epub", {
    "style.css": CSS,
    "x.jxr": b"\x00\x01\x02\x03" * 64,
    "y.svg": '<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="100%"/>',
    "p1.xhtml": page('<div><img src="x.jxr" class="imgfull" alt=""/></div>'),
    "p2.xhtml": page('<div><img src="y.svg" class="imgfull" alt=""/></div>'),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("p2", "p2.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("i1", "x.jxr", "image/vnd.ms-photo"),
                               ("i2", "y.svg", "image/svg+xml")], ["p1", "p2"]),
})

# ---- 5. existing SVG page object with preserveAspectRatio="none" ----
stretched = """<?xml version='1.0' encoding='utf-8'?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">
  <head><title>p</title></head>
  <body><div><svg xmlns="http://www.w3.org/2000/svg"
    xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" width="100%" height="100%"
    viewBox="0 0 1200 1800" preserveAspectRatio="none">
    <image width="1200" height="1800" xlink:href="map.png"/></svg></div></body>
</html>
"""
build("svgnone.epub", {
    "map.png": png(1200, 1800),
    "p1.xhtml": stretched,
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("img", "map.png", "image/png")], ["p1"]),
})

# ---- 6. two images, no text ----
build("twoimg.epub", {
    "style.css": CSS,
    "a.png": png(1200, 1800), "b.png": png(600, 900),
    "p1.xhtml": page('<div><img src="a.png" class="imgfull" alt=""/></div>'
                     '<div><img src="b.png" class="imgfull" alt=""/></div>'),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("i1", "a.png", "image/png"), ("i2", "b.png", "image/png")], ["p1"]),
})

# ---- 6b. two images where only one is full width ----
# The whole page must be left alone: stacking them would blow up the small one to full width.
build("mixedwidth.epub", {
    "style.css": CSS,
    "a.png": png(1200, 1800), "b.png": png(600, 900),
    "p1.xhtml": page('<div><img src="a.png" class="imgfull" alt=""/></div>'
                     '<div class="small"><img src="b.png" class="imgfull" alt=""/></div>'),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("i1", "a.png", "image/png"),
                               ("i2", "b.png", "image/png")], ["p1"]),
})

# ---- 7. image + heading text ----
build("caption.epub", {
    "style.css": CSS,
    "a.png": png(1200, 1800),
    "p1.xhtml": page('<h1>READ THE FIRST CHAPTER OF</h1>'
                     '<div><img src="a.png" class="imgfull" alt=""/></div>'),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("i1", "a.png", "image/png")], ["p1"]),
})

# ---- 8. anchors that the TOC links to ----
# The links matter as much as the ids. Rewriting p1.xhtml as an SVG page object throws its markup
# away and rebuilds it, so a run that fails to carry the ids across leaves every one of these
# pointing at nothing - and a fixture with ids that nothing links to cannot show that.
anchor_nav = """<?xml version='1.0' encoding='utf-8'?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"
      xml:lang="en">
  <head><title>Contents</title></head>
  <body>
    <nav epub:type="toc"><ol>
      <li><a href="p1.xhtml#wrap">The plate</a></li>
      <li><a href="p1.xhtml#theimg">The image itself</a></li>
    </ol></nav>
    <nav epub:type="page-list" hidden="hidden"><ol>
      <li><a href="p1.xhtml#page_42">42</a></li>
    </ol></nav>
  </body>
</html>
"""
anchor_ncx = """<?xml version='1.0' encoding='utf-8'?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="urn:uuid:fixture"/></head>
  <docTitle><text>Fixture</text></docTitle>
  <navMap>
    <navPoint id="np1" playOrder="1"><navLabel><text>The plate</text></navLabel>
      <content src="p1.xhtml#wrap"/></navPoint>
  </navMap>
</ncx>
"""
build("anchors.epub", {
    "style.css": CSS,
    "a.png": png(1200, 1800),
    "p1.xhtml": page('<div id="wrap"><span id="page_42"></span>'
                     '<img src="a.png" class="imgfull" alt="" id="theimg"/></div>'),
    "nav.xhtml": anchor_nav,
    "toc.ncx": anchor_ncx,
    "content.opf": opf("3.0", [("nav", "nav.xhtml", "application/xhtml+xml", "nav"),
                               ("ncx", "toc.ncx", "application/x-dtbncx+xml"),
                               ("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("i1", "a.png", "image/png")], ["p1"]),
})

# ---- 9. deliberately small image (must be left alone) ----
small = page('<div><img src="a.png" class="imgfull" alt=""/></div>').replace(
    'class="full"', 'class="small"')
build("smallimg.epub", {
    "style.css": CSS,
    "a.png": png(700, 900),
    "p1.xhtml": small,
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("i1", "a.png", "image/png")], ["p1"]),
})

# ---- 10. cover page defeated by the book's own stylesheet ----
# Reproduces what calibre produces in practice: the cover is already an SVG page object, so it is
# patched rather than rewritten, and a class selector on that <svg> outranks its height="100%"
# presentation attribute. Without explicit overrides the cover is left at its UA default size.
COVER_CSS = """
@page { margin-top: 5pt; margin-bottom: 5pt; }
.calibre1 { display: block; margin-left: 5pt; margin-right: 5pt; }
.calibre2 { height: auto; width: auto; }
"""

cover_page = """<?xml version='1.0' encoding='utf-8'?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">
  <head><title>Cover</title>
    <meta name="calibre:cover" content="true"/>
    <link rel="stylesheet" type="text/css" href="style.css"/>
  </head>
  <body class="calibre1"><svg xmlns="http://www.w3.org/2000/svg"
    xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" width="100%" height="100%"
    viewBox="0 0 1284 1920" preserveAspectRatio="none" class="calibre2">
    <image width="1284" height="1920" xlink:href="cover.png"/></svg></body>
</html>
"""
build("cover.epub", {
    "style.css": COVER_CSS,
    "cover.png": png(1284, 1920),
    "c0.xhtml": cover_page,
    "p1.xhtml": page('<div><img src="cover.png" class="imgfull" alt="A map of the world"/></div>'),
    "content.opf": opf("3.0", [("c0", "c0.xhtml", "application/xhtml+xml"),
                               ("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "cover.png", "image/png")], ["c0", "p1"]),
})

# ---- 11. navigation pointing at a page that is not in the archive ----
# calibre's conversion deletes the publisher's cover page in favour of a generated title page but
# leaves nav.xhtml linking to the file it just removed, so "Cover" is a dead entry in the TOC.
nav_doc = """<?xml version='1.0' encoding='utf-8'?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"
      xml:lang="en">
  <head><title>Contents</title>
    <link rel="stylesheet" type="text/css" href="style.css"/>
    <link rel="stylesheet" type="text/css" href="page_styles1.css"/>
  </head>
  <body>
    <nav epub:type="toc"><ol>
      <li><a href="c0.xhtml">Cover</a></li>
      <li><a href="p1.xhtml">Chapter One</a></li>
    </ol></nav>
    <nav epub:type="landmarks"><ol>
      <li><a epub:type="cover" href="c0.xhtml">Cover</a></li>
      <li><a epub:type="bodymatter" href="p1.xhtml">Start</a></li>
    </ol></nav>
  </body>
</html>
"""
build("dangling.epub", {
    "style.css": CSS,
    "a.png": png(1200, 1800),
    "p1.xhtml": page('<div><img src="a.png" class="imgfull" alt="Chapter opener"/></div>'),
    "nav.xhtml": nav_doc,
    "content.opf": opf("3.0", [("nav", "nav.xhtml", "application/xhtml+xml", "nav"),
                               ("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("i1", "a.png", "image/png")], ["p1"]),
})

# ---- 12. links to files whose names are spelled another way ----
# "&" has to be written "&amp;" in a link, so the raw text never equals the file name. The next two
# differ in case and in how the umlaut is composed, which many readers open regardless. Then one
# with spaces around it and one with a "../" too many, which count for nothing in a browser. Only
# the last one really goes nowhere.
build("linknames.epub", {
    "style.css": CSS,
    "p1.xhtml": page('<p>See <a href="Q&amp;A.xhtml">the questions</a>, '
                     '<a href="Chapter2.xhtml#s1">chapter two</a>, '
                     '<a href="U\u0308bersicht.xhtml">the overview</a>, '
                     '<a href=" tel:123 ">a call</a>, <a href=" chapter2.xhtml ">more</a>, '
                     '<a href="../../chapter2.xhtml">more still</a> '
                     'and <a href="gone.xhtml">the rest</a>.</p>'),
    "Q&A.xhtml": page('<p>Questions</p>'),
    "chapter2.xhtml": page('<p id="s1">Chapter two</p>'),
    "Map & Key.xhtml": page('<div><img src="map.png" class="imgfull" alt=""/></div>'),
    "map.png": png(1200, 1800),
    "\u00dcbersicht.xhtml": page('<p>Overview</p>'),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("p2", "Q&amp;A.xhtml", "application/xhtml+xml"),
                               ("p3", "chapter2.xhtml", "application/xhtml+xml"),
                               ("p4", "\u00dcbersicht.xhtml", "application/xhtml+xml"),
                               ("p5", "Map%20&amp;%20Key.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "map.png", "image/png")], ["p1", "p2", "p3", "p4", "p5"]),
})

# ---- 13. dead links that carry an epub:type without being landmarks ----
# A note reference between two lists, and the link back from a note. Both have epub:type, as the
# landmarks of the nav do, but what surrounds them is the book's text. The second note links back
# to the first reference, so that has to stay a place one can link to.
def epub_page(body):
    return page(body).replace('xml:lang="en"',
                              'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en"')


build("notes.epub", {
    "style.css": CSS,
    "p1.xhtml": epub_page('<ul><li>First list</li></ul>\n'
                          '<p>Before the note<a epub:type="noteref" class="ref" id="r1" '
                          'href="notes.xhtml#n1">1</a> '
                          'and after it.</p>\n'
                          '<ul><li>Second list</li></ul>'),
    "p2.xhtml": epub_page('<ol>\n<li id="n1"><p>The note itself. '
                          '<a epub:type="backlink" href="gone.xhtml#r1">Back</a></p></li>\n'
                          '<li id="n2"><p>Another note. <a href="p1.xhtml#r1">Back</a></p></li>\n</ol>'),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("p2", "p2.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css")], ["p1", "p2"]),
})

# ---- 14. a landmarks list that has nothing but the deleted cover in it ----
# An empty <ol> is not valid in a navigation document, so the list has to go with its last entry.
build("onlylandmark.epub", {
    "style.css": CSS,
    "p1.xhtml": page('<p>Chapter one.</p>'),
    "nav.xhtml": epub_page('<nav epub:type="toc"><ol>\n'
                           '  <li><a href="p1.xhtml">Chapter One</a></li>\n</ol></nav>\n'
                           '<nav epub:type="landmarks" hidden="hidden"><h2>Guide</h2><ol>\n'
                           '  <li><a epub:type="cover" href="c0.xhtml">Cover</a></li>\n'
                           '</ol></nav>'),
    "content.opf": opf("3.0", [("nav", "nav.xhtml", "application/xhtml+xml", "nav"),
                               ("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css")], ["p1"]),
})

# ---- 15. a stretched SVG page whose attributes are in single quotes ----
build("svgquotes.epub", {
    "map.png": png(1200, 1800),
    "p1.xhtml": stretched.replace('viewBox="0 0 1200 1800" preserveAspectRatio="none"',
                                  "viewBox='0 0 1200 1800' preserveAspectRatio='none'"),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("img", "map.png", "image/png")], ["p1"]),
})

# ---- 16. SVG that is drawn rather than a picture ----
# A rule across the column is stretched on purpose: "none" is what makes a two-unit line as wide as
# the page. The second page holds a real picture, behind a prefix and a group.
rule = ('<p>Before.</p>\n<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="2" '
        'viewBox="0 0 100 2" preserveAspectRatio="none"><line x1="0" y1="1" x2="100" y2="1" '
        'stroke="black"/></svg>\n<p>After.</p>')
build("ornament.epub", {
    "style.css": CSS,
    "map.png": png(1200, 1800),
    "p1.xhtml": page(rule),
    "p2.xhtml": page(rule.replace(' viewBox="0 0 100 2" preserveAspectRatio="none"', '')),
    "p3.xhtml": page('<svg:svg xmlns:svg="http://www.w3.org/2000/svg" '
                     'xmlns:xlink="http://www.w3.org/1999/xlink" width="100%" height="100%" '
                     'viewBox="0 0 1200 1800" preserveAspectRatio="none"><svg:g><svg:image '
                     'width="1200" height="1800" xlink:href="map.png"/></svg:g></svg:svg>'),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml", "svg"),
                               ("p2", "p2.xhtml", "application/xhtml+xml", "svg"),
                               ("p3", "p3.xhtml", "application/xhtml+xml", "svg"),
                               ("css", "style.css", "text/css"),
                               ("img", "map.png", "image/png")], ["p1", "p2", "p3"]),
})

# ---- 17. finding the cover, and not taking a page of text for it ----
# The cover gets a black background, so a page of black text must never be mistaken for it. A
# text title page called titlepage.xhtml is in two of these, next to a cover that is only named in
# the landmarks, and in a book that names none.
title_text = page('<h1>The Title</h1>\n<p>A Novel</p>\n<p>The Author</p>')
svg_cover = page('<svg xmlns="http://www.w3.org/2000/svg" '
                 'xmlns:xlink="http://www.w3.org/1999/xlink" width="100%" height="100%" '
                 'viewBox="0 0 1200 1800" preserveAspectRatio="none">'
                 '<title>Cover</title><image width="1200" height="1800" '
                 'xlink:href="cover.png"/></svg>')
build("landmarkcover.epub", {
    "style.css": CSS,
    "cover.png": png(1200, 1800),
    "cover.xhtml": svg_cover,
    "titlepage.xhtml": title_text,
    "nav.xhtml": epub_page('<nav epub:type="toc"><ol>\n'
                           '  <li><a href="titlepage.xhtml">Title</a></li>\n</ol></nav>\n'
                           '<nav epub:type="landmarks"><ol>\n'
                           '  <li><a epub:type="cover" href="cover.xhtml">Cover</a></li>\n'
                           '</ol></nav>'),
    "content.opf": opf("3.0", [("cover", "cover.xhtml", "application/xhtml+xml", "svg"),
                               ("title", "titlepage.xhtml", "application/xhtml+xml"),
                               ("nav", "nav.xhtml", "application/xhtml+xml", "nav"),
                               ("css", "style.css", "text/css"),
                               ("img", "cover.png", "image/png")], ["cover", "title"]),
})

build("texttitle.epub", {
    "style.css": CSS,
    "titlepage.xhtml": title_text,
    "p1.xhtml": page('<p>Chapter one.</p>'),
    "content.opf": opf("3.0", [("title", "titlepage.xhtml", "application/xhtml+xml"),
                               ("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css")], ["title", "p1"]),
})


def guide(cover):
    """An EPUB 2 package file that names its cover page, the href before the type."""
    return opf("2.0", [("cover", cover, "application/xhtml+xml"),
                       ("css", "style.css", "text/css"),
                       ("img", "cover.png", "image/png")], ["cover"]).replace(
        '</package>', '  <guide>\n    <reference href="%s" title="Cover" type="cover"/>\n'
        '  </guide>\n</package>' % cover)


# The heading is there for the table of contents only. Nobody sees it, so this is a plain cover.
build("guidecover.epub", {
    "style.css": CSS + 'html .toc-only { display: none }',
    "cover.png": png(1200, 1800),
    "front.xhtml": page('<h1 class="toc-only">Cover</h1>\n'
                        '<div><img src="cover.png" alt="Cover"/></div>'),
    "content.opf": guide("front.xhtml"),
})
build("imgcover.epub", {
    "style.css": CSS,
    "cover.png": png(1200, 1800),
    "front.xhtml": page('<div><img src="cover.png" width="200" height="300" alt="Cover"/></div>'),
    "content.opf": guide("front.xhtml"),
})
# calibre's own title page has the picture in a <div>, and other books in more than one. The last
# <div> is around nothing, and what is inside the drawing has no part in the layout of the page.
build("wrappedcover.epub", {
    "style.css": CSS + '.box { margin: 1em 5pt; height: auto }',
    "cover.png": png(1200, 1800),
    "front.xhtml": svg_cover.replace('<svg', '<div class="box a&amp;b"><div><svg').replace(
        '<image', '<g><image').replace(
        '</svg>', '</g></svg></div></div>\n<div class="box"></div>'),
    "content.opf": guide("front.xhtml"),
})
build("textcover.epub", {
    "style.css": CSS,
    "cover.png": png(1200, 1800),
    "front.xhtml": page('<div><img src="cover.png" alt="Cover"/></div>\n'
                        '<p>First published in 1998 by a small press.</p>'),
    "content.opf": guide("front.xhtml"),
})

# ---- 18. image pages that hold more than their image ----
# A rebuilt page has room for the picture and nothing else, so the first five have to stay as they
# are. The last two only look similar: a link to a page that is not there is no loss, and a
# viewport without a size in pixels says nothing about the page.
plate = '<img src="map.png" class="imgfull" alt="Map"/>'
fixed_size = '\n    <meta name="viewport" content="width=1200, height=1800"/>'
build("interactive.epub", {
    "style.css": CSS,
    "map.png": png(1200, 1800),
    "clip.mp4": b"not really a film",
    "linked.xhtml": page('<div><a href="text.xhtml">%s</a></div>' % plate),
    "areas.xhtml": page('<div>%s<map name="m"><area shape="rect" coords="0,0,99,99" '
                        'href="text.xhtml" alt="North"/></map></div>'
                        % plate.replace('<img', '<img usemap="#m"')),
    "film.xhtml": page('<div><video src="clip.mp4" controls="controls">%s</video></div>' % plate),
    "fixed.xhtml": page('<div>%s</div>' % plate, fixed_size),
    "fixedsvg.xhtml": stretched.replace('</title>', '</title>' + fixed_size),
    "deadlink.xhtml": page('<div><a href="gone.xhtml" id="m1">%s</a></div>' % plate),
    "device.xhtml": page('<div>%s</div>' % plate, '\n    <meta name="viewport" '
                         'content="width=device-width, initial-scale=1.0"/>'),
    "text.xhtml": page('<p>The north. <a href="deadlink.xhtml#m1">Map</a></p>'),
    "content.opf": opf("3.0", [(n, n + ".xhtml", "application/xhtml+xml") for n in
                               ("linked", "areas", "film", "fixed", "fixedsvg", "deadlink",
                                "device", "text")]
                       + [("css", "style.css", "text/css"), ("img", "map.png", "image/png"),
                          ("clip", "clip.mp4", "video/mp4")],
                       ["linked", "areas", "film", "fixed", "fixedsvg", "deadlink", "device",
                        "text"]),
})

# The same goes for a cover. The second one is a sound SVG page, so nothing but the dark background
# and the margins would change, and a page with a size of its own needs neither.
build("linkedcover.epub", {
    "style.css": CSS,
    "cover.png": png(1200, 1800),
    "front.xhtml": page('<div><a href="front.xhtml#top"><img src="cover.png" alt="Cover"/></a>'
                        '</div>').replace('<body', '<body id="top"'),
    "content.opf": guide("front.xhtml"),
})
build("fixedcover.epub", {
    "style.css": CSS,
    "cover.png": png(1200, 1800),
    "front.xhtml": svg_cover.replace(' preserveAspectRatio="none"', '').replace(
        '</title>\n', '</title>%s\n' % fixed_size),
    "content.opf": guide("front.xhtml"),
})

# ---- 19. what a rebuilt page takes over from the head of the old one ----
# A screen reader picks its voice by the language, and the reader shows the title. The second page
# states neither, and nothing may be made up for it.
build("german.epub", {
    "style.css": CSS,
    "map.png": png(1200, 1800),
    "karte.xhtml": page('<div>%s</div>' % plate).replace('xml:lang="en"', 'xml:lang="de"').replace(
        '<title>p</title>', '<title>\n    Karte &amp; Legende\n  </title>'),
    "plain.xhtml": page('<div>%s</div>' % plate).replace(' xml:lang="en"', '').replace(
        '<title>p</title>', '<title/>'),
    "content.opf": opf("3.0", [("p1", "karte.xhtml", "application/xhtml+xml"),
                               ("p2", "plain.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "map.png", "image/png")], ["p1", "p2"]),
})

# ---- 20. the older way to name a place on a page ----
# <a name> does the same as an id. The last one has both, as XHTML 1.0 asks for, and must not come
# out with the same id twice.
build("namedanchor.epub", {
    "style.css": CSS,
    "map.png": png(1200, 1800),
    "p1.xhtml": page('<p><a href="p2.xhtml#plate">Plate</a> <a href="p2.xhtml#map">Map</a></p>'),
    "p2.xhtml": page('<div><a name="plate"></a><a id="map" name="map"></a>%s</div>' % plate),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("p2", "p2.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "map.png", "image/png")], ["p1", "p2"]),
})

# ---- 21. captions in the same box as the image ----
# Words above the box and below the image inside it, a caption that is not in an element of its own,
# and ids on both sides, all of which something links to.
build("captionbox.epub", {
    "style.css": CSS,
    "map.png": png(1200, 1800),
    "p1.xhtml": epub_page('<h1 id="head">Plate IV</h1>\n<div id="box">%s\n'
                          '<p id="legend" xml:lang="la" epub:type="caption">Terra <a '
                          'href="p2.xhtml">nova</a></p></div>'
                          % plate.replace('<img', '<img id="map"')),
    "p2.xhtml": page('<p>Fig. 1 %s The north.</p>' % plate),
    "p3.xhtml": page('<p>%s</p>' % ' '.join('<a href="p1.xhtml#%s">%s</a>' % (i, i)
                                           for i in ("head", "box", "map", "legend"))),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("p2", "p2.xhtml", "application/xhtml+xml"),
                               ("p3", "p3.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "map.png", "image/png")], ["p1", "p2", "p3"]),
})

# ---- 22. pages that are not written in UTF-8 ----
# Older German books are often in ISO-8859-1 or Windows-1252. The last page says it is UTF-8 and is
# not, so there is no telling what its umlauts are, and saving it would destroy them.
def written_in(encoding, text, declared=None):
    return text.replace("encoding='utf-8'", "encoding='%s'" % (declared or encoding)).encode(encoding)


greeting = page('<p>Gr\u00fc\u00dfe aus <a href="gone.xhtml">\u00d6sterreich</a></p>')
umlaut_plate = page('<div>%s</div>' % plate.replace('Map', '\u00dcbersicht')).replace(
    '<title>p</title>', '<title>\u201eKarte\u201c</title>')
build("encodings.epub", {
    "style.css": CSS,
    "map.png": png(1200, 1800),
    "latin1.xhtml": written_in('iso-8859-1', greeting),
    "utf16.xhtml": written_in('utf-16', greeting),
    "plate.xhtml": written_in('windows-1252', umlaut_plate),
    "wrong.xhtml": written_in('windows-1252', umlaut_plate, declared='utf-8'),
    "content.opf": opf("2.0", [("p1", "latin1.xhtml", "application/xhtml+xml"),
                               ("p2", "utf16.xhtml", "application/xhtml+xml"),
                               ("p3", "plate.xhtml", "application/xhtml+xml"),
                               ("p4", "wrong.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "map.png", "image/png")], ["p1", "p2", "p3", "p4"]),
})

# ---- 23. file names in UTF-8 without the flag that says so ----
# Names in an EPUB are UTF-8, but not every tool sets the zip flag for it. Python always does, so
# the names are put in afterwards, in place of stand-ins of the same length.
unflagged = build("unflagged.epub", {
    "style.css": CSS,
    "K--rnten.png": png(1200, 1800),
    "Einf--hrung.xhtml": page('<div>%s</div>' % plate.replace('map.png', 'K\u00e4rnten.png')),
    "p2.xhtml": page('<p><a href="Einf%C3%BChrung.xhtml">Introduction</a></p>'),
    "content.opf": opf("3.0", [("p1", "Einf%C3%BChrung.xhtml", "application/xhtml+xml"),
                               ("p2", "p2.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "K%C3%A4rnten.png", "image/png")], ["p1", "p2"]),
})
with open(unflagged, "rb") as f:
    archive = f.read()
for standin, name in ((b"Einf--hrung", "Einf\u00fchrung"), (b"K--rnten", "K\u00e4rnten")):
    assert archive.count(standin) == 2                         # before the file and in the index
    archive = archive.replace(standin, name.encode("utf-8"))
with open(unflagged, "wb") as f:
    f.write(archive)

# ---- 24. characters written by their HTML names ----
# "&nbsp;" and its like are not XML, but they are in many books, with the DOCTYPE that defines them
# or without. An empty line made of one is nothing to read, so the image page and the cover are
# still just that.
build("entities.epub", {
    "style.css": CSS,
    "map.png": png(1200, 1800),
    "cover.xhtml": page('<p>&nbsp;</p>\n<div>%s</div>' % plate,
                        '\n    <meta name="calibre:cover" content="true"/>'),
    "p1.xhtml": page('<p>One&nbsp;two &copy; <a href="gone.xhtml">three</a></p>').replace(
        '<html', '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
                 '"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">\n<html'),
    "p2.xhtml": page('<p>&nbsp;</p>\n<div>%s</div>' % plate.replace('Map', 'Caf&eacute; &amp; Bar')),
    "content.opf": opf("2.0", [("cover", "cover.xhtml", "application/xhtml+xml"),
                               ("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("p2", "p2.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "map.png", "image/png")], ["cover", "p1", "p2"]),
})

# ---- 25. an image whose name has to be escaped in a page ----
build("imagename.epub", {
    "style.css": CSS,
    "Tom & Jerry's.png": png(1200, 1800),
    "p1.xhtml": page('<div>%s</div>' % plate.replace('map.png', "Tom%20&amp;%20Jerry's.png")),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "Tom%20&amp;%20Jerry's.png", "image/png")], ["p1"]),
})

# ---- 26. one image per page, each sized in another way ----
# A page is named after how large a browser shows its image. The file is 1200 pixels wide, so
# whoever misses what sets the size takes the image for a full page. On the "unclear" ones that is
# something the engine cannot follow, and it has to notice.
IMAGE = '<div><img src="map.png" alt=""/></div>'


def sized(css, body=IMAGE):
    return page(body, '\n    <style type="text/css">%s</style>' % css)


def linked(sheet, body=IMAGE):
    return page(body, '\n    <link rel="stylesheet" type="text/css" href="%s"/>' % sheet)


def styled(style):
    return IMAGE.replace('<img', '<img style="%s"' % style)


def drawing(name):
    return IMAGE.replace('map.png', name)


# the same picture as SVG, except for the icon
drawings = {name: '<svg xmlns="http://www.w3.org/2000/svg" %s</svg>' % rest for name, rest in {
    "stroke.svg": 'stroke-width="2" width="1200" height="1800">',
    "symbol.svg": 'width="1200" height="1800"><symbol id="s" viewBox="0 0 24 24"/>',
    "inches.svg": 'width="12.5in" height="18.75in">',
    "typo.svg": 'width="1200" height="1800" viewBox="0 0 1..5 1800">',
    "long.svg": 'width="1200" height="1800" %s>' % ' '.join(
        'xmlns:a%d="http://ns.adobe.com/%d/"' % (i, i) for i in range(80)),
    "icon.svg": 'width="24" height="36" viewBox="0 0 1200 1800">',
}.items()}
sheets = {
    "style.css": CSS,
    "statements.css": '@charset "utf-8";\n@namespace epub "http://www.idpf.org/2007/ops";\n'
                      'img { width: 30%; }',
}
# every box is narrow until a block that counts on the screen of a reader makes it wide
for_screens = 'img { width: 100%; }\n' + ''.join(
    '.b%d { width: 10%%; } %s { .b%d { width: 100%%; } }\n' % (i, block, i)
    for i, block in enumerate(('@media all', '@media print, screen',
                               '@media only screen and (min-width: 421px)', '@media not print',
                               '@media (orientation: portrait)', '@supports (display: block)',
                               '@media (min-width: 0)')))
sizes = {
    "full-width.xhtml": sized('img { width: 90%; }'),
    "small-statements.xhtml": linked('statements.css'),
    "small-for-others.xhtml": sized(
        'img { width: 30%; } @media print { img { width: 91%; } }\n'
        '@media amzn-kf8, amzn-mobi { img { width: 92%; } }\n'
        '@media screen and (max-width: 420px) { img { width: 93%; } }\n'
        '@media screen and (min-width: 90em) { img { width: 94%; } }\n'
        '@media (orientation: landscape) { img { width: 95%; } }\n'
        '@supports not (display: block) { img { width: 96%; } }\n'
        '@supports (display: block) { @media not screen { img { width: 97%; } } }'),
    "full-for-screens.xhtml": sized(for_screens, '%s%s%s' % (
        ''.join('<div class="b%d">' % i for i in range(7)), IMAGE, '</div>' * 7)),
    "small-child.xhtml": sized('div > img { width: 30%; }'),
    "small-child-first.xhtml": sized('div>img { width: 30%; } img { width: 90%; }'),
    # the div next to the image is not the one meant, but the one above it is
    "small-child-far.xhtml": sized('.top > div img { width: 30%; }',
                                   '<div class="top"><div>%s</div></div>' % IMAGE),
    "full-grandchild.xhtml": sized('body > img { width: 30%; }'),
    "small-from-html.xhtml": sized('html > body img { width: 30%; } img { width: 100%; }'),
    "small-html.xhtml": sized('html { width: 30%; } img { width: 100%; }'),
    "full-inline.xhtml": sized('img { width: 30%; }', styled('width: 90%')),
    "full-inline-important.xhtml": sized('', styled('width: 90% !important')),
    "full-both-important.xhtml": sized('img { width: 30% !important; }',
                                       styled('width: 90% !important')),
    "small-sheet-important.xhtml": sized('img { width: 30% !important; }', styled('width: 90%')),
    "small-first-important.xhtml": sized('img { width: 30% !important; width: 90%; }'),
    "full-typo.xhtml": sized('img { width: 90%; width: 1..5%; }'),
    "full-no-unit.xhtml": sized('img { width: 90%; } div img { width: 300; }'),
    # what the file says
    "full-svg-stroke.xhtml": sized('', drawing('stroke.svg')),
    "full-svg-symbol.xhtml": sized('', drawing('symbol.svg')),
    "full-svg-inches.xhtml": sized('', drawing('inches.svg')),
    "full-svg-typo.xhtml": sized('', drawing('typo.svg')),
    "full-svg-long.xhtml": sized('', drawing('long.svg')),
    "small-svg-icon.xhtml": sized('', drawing('icon.svg')),
    # what the image itself says
    "small-pixels.xhtml": sized('img { width: 600px; }'),
    "full-pixels.xhtml": sized('img { width: 900px; }'),
    **{"full-%s.xhtml" % width: sized('img { width: %s; }' % width)
       for width in ("650pt", "55pc", "23cm", "230mm", "55em", "55rem", "110ch", "85vw")},
    "small-max-width.xhtml": sized('img { max-width: 30%; }'),
    "small-max-pixels.xhtml": sized('img { width: 100%; max-width: 300px; }'),
    "small-height.xhtml": sized('img { height: 3em; }'),
    "small-max-height.xhtml": sized('img { max-height: 3em; }'),
    "small-page-height.xhtml": sized('img { height: 20vh; }'),
    "full-page-height.xhtml": sized('img { height: 85vh; }'),
    "small-page-width.xhtml": sized('img { width: 30vw; }'),
    "small-hidden.xhtml": sized('img { display: none; }'),
    # the attributes count as well, unless a rule says something else
    "small-attributes.xhtml": sized('', IMAGE.replace('<img', '<img width="200" height="300"')),
    "small-attribute-percent.xhtml": sized('', IMAGE.replace('<img', '<img width="30%"')),
    "small-attribute-height.xhtml": sized('', IMAGE.replace('<img', '<img height="200"')),
    "full-attributes-overruled.xhtml": sized('img { width: 100%; height: auto; }', IMAGE.replace(
        '<img', '<img width="200" height="300"')),
    "full-attributes-auto.xhtml": sized('img { width: auto; height: auto; }', IMAGE.replace(
        '<img', '<img width="200" height="300"')),
    # what the boxes around it leave
    "small-box-em.xhtml": sized('div { width: 5em; } img { width: 100%; }'),
    "small-box-max.xhtml": sized('div { max-width: 40%; } img { width: 100%; }'),
    "small-box-margins.xhtml": sized('div { margin: 1em 35%; } img { width: 100%; }'),
    "small-box-padding.xhtml": sized('div { padding: 0 35%; } img { width: 100%; }'),
    "small-box-border.xhtml": sized('div { box-sizing: border-box; width: 100%; padding: 0 35%; }\n'
                                    'img { width: 100%; }'),
    "small-box-border-max.xhtml": sized(
        'div { box-sizing: border-box; max-width: 90%; padding: 0 8%; } img { width: 100%; }'),
    "small-box-height.xhtml": sized('div { height: 3em; } img { height: 100%; }'),
    # 84 % of the page height, but only because of its shape: the box is what limits it
    "small-box-high.xhtml": sized('div { width: 75%; } img { max-width: 100%; max-height: 100%; }'),
    "small-boxes.xhtml": sized('.outer { width: 60%; } .inner { margin: 0 15%; } img { width: 100%; }',
                               '<div class="outer"><div class="inner">%s</div></div>' % IMAGE),
    "small-margin-later.xhtml": sized(
        'div { margin: 0; margin-left: 35%; margin-right: 35%; } img { width: 100%; }'),
    "full-margin-gone.xhtml": sized(
        'div { margin-left: 35%; margin-right: 35%; margin: 0; } img { width: 100%; }'),
    "full-box-margins.xhtml": sized('div { margin: 0 5%; } img { width: 100%; }'),
    # as wide as the column, which is what the margins of the page leave
    "full-column.xhtml": sized('html, body.full { width: auto; margin: 0 12%; } img { width: 100%; }'),
    "full-no-box.xhtml": sized('span { width: 30%; } img { width: 100%; }',
                               '<div><span><img src="map.png" alt=""/></span></div>'),
    "small-made-a-box.xhtml": sized('span { display: block; width: 30%; } img { width: 100%; }',
                                    '<div><span><img src="map.png" alt=""/></span></div>'),
    "unclear-first-child.xhtml": sized('img:first-child { width: 30%; } .wide { width: 100%; }',
                                       IMAGE.replace('<img', '<img class="wide"')),
    "unclear-attribute.xhtml": sized('img[src *= "map"] { width: 30%; }'),
    "unclear-sibling.xhtml": sized('hr+img { width: 30%; } img { width: 100%; }',
                                   IMAGE.replace('<img', '<hr/><img')),
    "unclear-list.xhtml": sized(':is(p, div) { width: 30%; } img { width: 100%; }'),
    "unclear-larger.xhtml": sized('img { width: 30%; } div > :first-child { width: 100%; }'),
    "unclear-calc.xhtml": sized('div { margin: 1em calc((9em + 9%) * 2); } img { width: 100%; }'),
    # no matter what these are about, it is not how large the image is
    "full-first-child.xhtml": sized('img { width: 90%; } div:first-child { margin: 0; }'),
    "small-first-child.xhtml": sized('div { width: 30%; } img:first-child { width: 100%; }'),
    "full-elsewhere.xhtml": sized('img { width: 90%; } p:first-child, p + p img { width: 30%; }'),
    "full-states.xhtml": sized('img { width: 90%; } div:hover, div::before { width: 30%; }'),
}
build("sizes.epub", dict(sheets, **sizes, **drawings, **{
    "map.png": png(1200, 1800),
    "content.opf": opf("3.0", [("p%d" % i, name, "application/xhtml+xml")
                               for i, name in enumerate(sizes)]
                       + [("css%d" % i, name, "text/css") for i, name in enumerate(sheets)]
                       + [("svg%d" % i, name, "image/svg+xml") for i, name in enumerate(drawings)]
                       + [("img", "map.png", "image/png")], ["p%d" % i for i in range(len(sizes))]),
}))

# ---- 27. a caption that nobody is meant to see ----
# The heading is there for the table of contents. A rebuilt page has none of the book's CSS, so it
# would show there.
build("hiddencaption.epub", {
    "style.css": CSS + '.toc-only { display: none }',
    "map.png": png(1200, 1800),
    "p1.xhtml": page('<h2 class="toc-only">The North</h2>\n' + IMAGE),
    "p2.xhtml": page('<h2 class="toc-only">The North</h2>\n' + IMAGE + '\n<p>Plate I</p>'),
    "p3.xhtml": page(IMAGE + '\n<p>Plate II</p>'),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("p2", "p2.xhtml", "application/xhtml+xml"),
                               ("p3", "p3.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "map.png", "image/png")], ["p1", "p2", "p3"]),
})

# ---- 28. a caption that is read from right to left ----
build("righttoleft.epub", {
    "style.css": CSS,
    "map.png": png(1200, 1800),
    "p1.xhtml": page(IMAGE + '\n<p>\u05de\u05e4\u05d4 (1).</p>').replace(
        'xml:lang="en"', 'xml:lang="he" dir="rtl"'),
    "content.opf": opf("3.0", [("p1", "p1.xhtml", "application/xhtml+xml"),
                               ("css", "style.css", "text/css"),
                               ("img", "map.png", "image/png")], ["p1"]),
})

# ---- 29. a book that only its package file explains ----
# The package file is in another folder than the pages, one page is not called .xhtml, and the
# document that names the cover is not called nav.xhtml.
build("package.epub", {
    "text/style.css": CSS,
    "text/cover.png": png(1200, 1800),
    "text/map.png": png(1200, 1800),
    "text/front.xhtml": svg_cover,
    "text/map.xml": page(IMAGE),
    "text/contents.xhtml": epub_page('<nav epub:type="toc"><ol>\n'
                                     '  <li><a href="map.xml">Map</a></li>\n</ol></nav>\n'
                                     '<nav epub:type="landmarks"><ol>\n'
                                     '  <li><a epub:type="cover" href="front.xhtml">Cover</a></li>\n'
                                     '</ol></nav>'),
    "package/book.opf": opf("3.0", [("cover", "../text/front.xhtml", "application/xhtml+xml", "svg"),
                                    ("map", "../text/map.xml", "application/xhtml+xml"),
                                    ("toc", "../text/contents.xhtml", "application/xhtml+xml", "nav"),
                                    ("css", "../text/style.css", "text/css"),
                                    ("img1", "../text/cover.png", "image/png"),
                                    ("img2", "../text/map.png", "image/png")], ["cover", "map"]),
})

for f in sorted(os.listdir(OUT)):
    print("  built", f)
print("fixtures ->", OUT)
