#!/usr/bin/env python3
"""Corrects what calibre's *Check book* finds in a book.

Check book can correct errors itself, but it leaves the choice to someone who looks at the book. Some
of its corrections do more harm than the error, so only those in :data:`CORRECTIONS` are used here.
Everything else is left as it is and named in the result.
"""

from __future__ import annotations

import html
import posixpath
import re
import struct
from collections import Counter

__license__ = 'GPL v3'


def _as_calibre(container, errors):
    """What the button beside the error does."""
    for error in errors:
        error(container)


def _damaged(container, errors):
    """The files that would lose something if calibre saved them. It reads a broken page as a browser
    does, but it drops what it can't make out in any other file."""
    from calibre.ebooks.oeb.base import OEB_DOCS

    return {e.name for e in errors if type(e).__name__ not in ('EmptyFile', 'NonUTF8')
            and container.mime_map[e.name] not in OEB_DOCS}


def _well_formed(container, errors):
    """Write files as calibre reads them."""
    names = {e.name for e in errors} - _damaged(container, errors)
    for name in names:
        container.parsed(name)
        container.dirty(name)
    return bool(names)


def _elsewhere(container):
    """What there is in each file that can name another file or a place without calibre looking for it
    there. Those are scripts, page maps, drawings and what goes with a recording, among others. If
    calibre changes a name, it is still the old one there."""
    from calibre.ebooks.oeb.base import NCX_MIME, OEB_DOCS, OEB_STYLES, urlunquote
    from calibre.ebooks.oeb.polish.utils import OEB_FONTS

    found = {}
    for name, mime in container.mime_map.items():
        text = script = ''
        if mime in OEB_DOCS:
            page = container.parsed(name)
            text = '\n'.join(page.xpath('//@srcset|//@usemap|//@*[starts-with(name(), "data-")]'
                                        '|//@*[name() != "style" and contains(., "url(")]'))
            script = '\n'.join(page.xpath('//*[local-name()="script"]/text()'))
        elif not (name in (container.opf_name, 'META-INF/encryption.xml') or mime == NCX_MIME
                  or mime in OEB_STYLES or mime in OEB_FONTS
                  or mime.startswith(('image/', 'audio/', 'video/')) and mime != 'image/svg+xml'):
            text = container.raw_data(name, decode=False).decode('utf-8', 'replace')
            if 'script' in mime or 'json' in mime:
                text, script = '', text
        # a script has the name of a place in quotes
        found[name] = urlunquote(html.unescape(text + re.sub('[\'"`]', '#', script)))
    return found


def _rename(container, names):
    """Rename files, all at once, but for those that would still have the old name elsewhere."""
    from calibre.ebooks.oeb.polish.replace import rename_files

    elsewhere = '\n'.join(_elsewhere(container).values()).lower()
    taken, renamed = {name.lower() for name in container.name_path_map}, {}
    for old, new in names.items():
        if posixpath.basename(old).lower() in elsewhere and old != container.opf_name:
            continue
        (stem, ext), number = posixpath.splitext(new), 0
        while new.lower() in taken:
            number += 1
            new = '%s_%d%s' % (stem, number, ext)
        taken.add(new.lower())
        renamed[old] = new
    if renamed:
        rename_files(container, renamed)
    return bool(renamed)


def _file_names(container, errors):
    return _rename(container, {e.name: e.sname for e in errors})


def _file_types(container, errors):
    """The type in the manifest goes by the name of the file. If a picture really is of the type that
    is there, it is the name that is wrong. So it is if a page has a name that no page has."""
    from calibre.ebooks.oeb.base import OEB_DOCS
    from calibre.utils.imghdr import what

    wrong, pages = [], {}
    for error in errors:
        if error.change_ext_to and error.ext_mt not in OEB_DOCS:
            pages[error.file_name] = posixpath.splitext(error.file_name)[0] + '.xhtml'
        elif error.opf_mt != 'image/%s' % what(
                None, container.raw_data(error.file_name, decode=False)):
            error.change_ext_to = None
            wrong.append(error)
    _as_calibre(container, wrong)
    return bool(pages) and _rename(container, pages) or bool(wrong)


def _new_id(text, taken):
    """An id like the text, but none of those that are taken."""
    base = re.sub('[^a-zA-Z0-9_.-]', '_', text)
    if not re.match('[a-zA-Z]', base):
        base = 'id' + base
    new, number = base, 1
    while new in taken:
        number += 1
        new = '%s-%d' % (base, number)
    taken.add(new)
    return new


def _change_package_ids(container, ids):
    """Change ids in the package file, given as ``{old: new}``, and all that refers to them there."""
    for el in container.opf.iter('*'):
        for attribute in ('id', 'idref', 'toc', 'page-map', 'fallback', 'media-overlay',
                          'unique-identifier'):
            if el.get(attribute) in ids:
                el.set(attribute, ids[el.get(attribute)])
        if el.get('refines', '').startswith('#') and el.get('refines')[1:] in ids:
            el.set('refines', '#' + ids[el.get('refines')[1:]])
        if el.get('name') == 'cover' and el.get('content') in ids:
            el.set('content', ids[el.get('content')])
    container.dirty(container.opf_name)


def _valid_ids(container, errors):
    """calibre changes an id in the package file without most of what refers to it. And calibre 6.7
    does not change those of a page in the stylesheets, so there they stay as they are."""
    taken = set(container.opf.xpath('//@id'))
    listed = {old: _new_id(old, taken) for old in dict.fromkeys(
        e.invalid_id for e in errors if e.name == container.opf_name)}
    if listed:
        _change_package_ids(container, listed)
    elsewhere = '\n'.join(_elsewhere(container).values())
    ids = [e for e in errors if hasattr(e, 'fix_batch') and e.name != container.opf_name
           and not re.search('#%s(?![\\w:.-])' % re.escape(e.invalid_id), elsewhere)]
    return bool(ids) and ids[0].fix_batch(container, ids) or bool(listed)


def _double_ids(container, errors):
    """A link leads to the first element with the id, so the others can do without. If a stylesheet
    uses it, they all look as they do because of it. The entries of the manifest and of ``toc.ncx``
    have to have one, so they get another, unless something in the package file refers to the id: that
    can mean any of them."""
    from calibre.ebooks.oeb.base import OEB_DOCS, OEB_STYLES

    styles = []
    for name, mime in container.mime_map.items():
        if mime in OEB_STYLES:
            styles.append(container.raw_data(name))
        elif mime in OEB_DOCS:
            styles += container.parsed(name).xpath('//*[local-name()="style"]/text()')
    styles = '\n'.join(styles)
    ids = [e for e in errors if container.mime_map[e.name] in OEB_DOCS
           and not re.search('#%s(?![\\w-])' % re.escape(e.duplicate_id), styles)]
    _as_calibre(container, ids)
    named = {value.lstrip('#') for el in container.opf.iter('*') for attribute, value in el.items()
             if attribute != 'id'}
    entries = [e for e in errors if container.mime_map[e.name] not in OEB_DOCS
               and not (e.name == container.opf_name and e.duplicate_id in named)]
    for error in entries:
        root = container.parsed(error.name)
        taken = set(root.xpath('//@id'))
        for el in [el for el in root.xpath('//*[@id]') if el.get('id') == error.duplicate_id][1:]:
            el.set('id', _new_id(error.duplicate_id, taken))
        container.dirty(error.name)
    return bool(ids or entries)


def _font_files(container):
    """The names that the stylesheets call the font files of the book by, as ``{file: names}``."""
    from calibre.ebooks.oeb.base import OEB_DOCS, OEB_STYLES
    from css_parser.css import CSSRule
    from tinycss.fonts3 import parse_font_family

    styles = []
    for name, mime in container.mime_map.items():
        if mime in OEB_STYLES:
            styles.append((name, container.raw_data(name)))
        elif mime in OEB_DOCS:
            styles += [(name, text) for text in container.parsed(name).xpath(
                '//*[local-name()="style"]/text()')]
    files = {}
    for name, text in styles:
        for rule in container.parse_css(text).cssRules.rulesOfType(CSSRule.FONT_FACE_RULE):
            family = parse_font_family(rule.style.getPropertyValue('font-family'))[:1]
            for value in rule.style.getPropertyCSSValue('src') or ():
                file = container.href_to_name(getattr(value, 'uri', None), name)
                if file in container.mime_map:
                    files.setdefault(file, set()).update(family)
    return files


def _renamed_font(raw, family):
    """A font file with another name for its family, or ``None`` if its names are in a rare format."""
    from calibre.utils.fonts.sfnt.container import Sfnt

    font = Sfnt(raw)
    table = font[b'name'].raw
    version, count, start = struct.unpack_from('>3H', table)
    if version:
        return None
    records, strings = b'', b''
    for i in range(count):
        *kind, ident, length, offset = struct.unpack_from('>6H', table, 6 + 12 * i)
        text = table[start + offset:start + offset + length]
        if ident in (1, 16, 21):                               # the family, for old and new programs
            text = (family.encode('mac_roman', 'replace') if kind[0] == 1
                    else family.encode('utf-16-be'))
        if text not in strings:                                # many fonts repeat it for each
            strings += text                                    # language, and there is room for 64 KB
        records += struct.pack('>6H', *kind, ident, len(text), strings.index(text))
    font[b'name'].raw = struct.pack('>3H', version, count, 6 + len(records)) + records + strings
    return font()[0]


def _font_names(container, errors):
    """A font file gets the name that the stylesheets call it by. calibre would change it there, but
    the regular and the bold file of a font often have names of their own. A file that goes by more
    than one name in the stylesheets keeps its own."""
    from calibre.utils.fonts.utils import get_all_font_names

    wrong = {e.css_name for e in errors}
    done = False
    for name, families in _font_files(container).items():
        if len(families) != 1 or not families & wrong:
            continue
        raw, (family,) = container.raw_data(name, decode=False), families
        try:
            misnamed = get_all_font_names(raw).get('family_name') != family
        except Exception:                                      # noqa: BLE001 - it is no font
            continue
        if misnamed:
            new = _renamed_font(raw, family)
            if new:
                with container.open(name, 'wb') as f:
                    f.write(new)
                done = True
    return done


def _font_kinds(container):
    """What a reader can show in place of the fonts of the book, as ``{name in lower case: kind}``."""
    from calibre.utils.fonts.utils import get_font_characteristics, panose_to_css_generic_family

    kinds = {}
    for file, names in _font_files(container).items():
        try:
            kind = panose_to_css_generic_family(
                get_font_characteristics(container.raw_data(file, decode=False))[5])
        except Exception:                                      # noqa: BLE001 - calibre can't read it
            kind = ''
        for name in names:
            # what a reader has for handwriting can be anything
            kinds.setdefault(name.lower(), kind if kind in ('sans-serif', 'monospace') else 'serif')
    return kinds


def _missing_places(container, errors):
    """A link to a place that is not on the page leads to the top of the page, which is where readers
    go anyway. One to a place on its own page leads nowhere, so it is no link any more.

    For calibre a place is also missing if the link has its name in the encoded form of a URL. Readers
    find it, so there the link gets the name as it is.
    """
    from calibre.ebooks.oeb.base import OEB_DOCS, urlunquote

    places = {}
    for name in {e.name for e in errors}:
        for link in container.parsed(name).xpath('//@href|//@src'):
            page, _hash, place = link.partition('#')
            target = container.href_to_name(link, name) if page else name
            if not place or container.mime_map.get(target) not in OEB_DOCS:
                continue
            if target not in places:
                places[target] = set(container.parsed(target).xpath('//@id|//@name'))
            if place in places[target]:
                continue
            el, attribute = link.getparent(), link.attrname
            if urlunquote(place) in places[target]:
                el.set(attribute, page + '#' + urlunquote(place))
            elif page:
                el.set(attribute, page)
            else:
                del el.attrib[attribute]
        container.dirty(name)


#: The elements that are there for a file only. The others keep what else they have.
_LOADS_A_FILE = frozenset({'link', 'img', 'image', 'source', 'track', 'embed', 'iframe'})


def _change_styles(container, name, change):
    """Let ``change(css)`` work on a stylesheet, or on those in a page. -> whether anything changed"""
    from calibre.ebooks.oeb.base import OEB_DOCS, OEB_STYLES
    from calibre.ebooks.oeb.polish.utils import extract

    changed = False
    if container.mime_map[name] in OEB_STYLES:
        try:
            css = container.raw_data(name, decode=False).decode('utf-8')
        except UnicodeDecodeError:
            return False
        new = change(css)
        if new != css:
            if new.strip():
                with container.open(name, 'wb') as f:
                    f.write(new.encode('utf-8'))
            else:
                container.remove_item(name)
            changed = True
    elif container.mime_map[name] in OEB_DOCS:
        for el in container.parsed(name).xpath('//*[local-name()="style" and text()]'):
            new = change(el.text)
            if new != el.text:
                el.text = new
                if not new.strip():
                    extract(el)
                changed = True
        for el in container.parsed(name).xpath('//*[@style != ""]'):
            css = 'a{%s}' % el.get('style')
            new = change(css)
            if new != css:
                el.set('style', new[2:-1])
                if not new:
                    del el.attrib['style']
                changed = True
        if changed:
            container.dirty(name)
    return changed


def _stylesheets(container):
    """Correct the stylesheets. -> ``(corrected, left)``"""
    from calibre.ebooks.oeb.polish.check.links import check_links
    from calibre_plugins.epub_layout_fix.fixer import COVER_END_MARKER, COVER_MARKER
    from calibre_plugins.epub_layout_fix.stylesheet import tidied

    fonts, corrected, left = _font_kinds(container), Counter(), Counter()
    # what the plugin wrote on a cover page, which it would write again if one of the rules was gone
    own = re.compile(r'(/\*\s*%s\s*\*/.*?/\*\s*%s\s*\*/)' % (COVER_MARKER, COVER_END_MARKER), re.S)

    def change(css):
        parts = own.split(css)
        for i in range(0, len(parts), 2):
            parts[i], done, not_done = tidied(parts[i], fonts)
            corrected.update(done)
            left.update(not_done)
        return ''.join(parts)

    names = list(container.mime_map)
    for name in names:
        _change_styles(container, name, change)
    if len(names) > len(container.mime_map):
        # a stylesheet that had nothing else in it is gone
        _missing_files(container, [e for e in check_links(container)
                                   if type(e).__name__ == 'DanglingLink'])
    return corrected, left


def _missing_files(container, errors):
    """A page does without the file, and a list without the entry.

    calibre's own correction covers neither ``toc.ncx`` nor the guide, and it takes a missing font out
    of a list of fonts in a way that makes the whole list invalid.
    """
    from calibre.ebooks.oeb.base import NCX_MIME, OEB_DOCS, iterlinks
    from calibre.ebooks.oeb.polish.utils import extract
    from calibre_plugins.epub_layout_fix.stylesheet import without_files

    missing = {(e.name, e.target_name) for e in errors}
    done = False
    for name in {e.name for e in errors}:
        def is_missing(href):
            return (name, container.href_to_name(href, name)) in missing

        gone = []
        if container.mime_map[name] in OEB_DOCS:
            gone = [(el, attribute)
                    for el, attribute, href, _at in iterlinks(container.parsed(name), False)
                    if is_missing(href)]
            for el, attribute in gone:
                if el.tag.rpartition('}')[2] in _LOADS_A_FILE:
                    extract(el)
                else:
                    el.attrib.pop(attribute, None)
        elif name == container.opf_name:
            gone = [el for el in container.opf_xpath('//opf:reference[@href]|//opf:link[@href]')
                    if is_missing(el.get('href'))]
            for el in gone:
                container.remove_from_xml(el)
            for guide in container.opf_xpath('//opf:guide[not(*)]'):
                container.remove_from_xml(guide)
        elif container.mime_map[name] == NCX_MIME:
            gone = _without_entries(container.parsed(name), is_missing)
        if gone:
            container.dirty(name)
            done = True
        done = _change_styles(container, name, lambda css: without_files(css, is_missing)) or done
    return done


def _no_fonts(container, errors):
    """What does not even begin like a font can't be shown by any reader, so the book does without it.
    For calibre a font in the format WOFF is not valid either, but that is only calibre."""
    none = [e.name for e in errors if container.raw_data(e.name, decode=False)[:4] not in (
        b'\0\1\0\0', b'OTTO', b'true', b'typ1', b'ttcf', b'wOFF', b'wOF2')]
    for name in none:
        container.remove_item(name)
    return bool(none)


def _without_entries(ncx, is_missing):
    """Take the entries out of a ``toc.ncx`` that lead to a missing file. One that has others in it
    leads where the first of those does."""
    gone = [el for el in ncx.xpath('//*[local-name()="content" and @src]')
            if is_missing(el.get('src'))]
    for el in gone:
        working = [src for src in el.getparent().xpath('.//*[local-name()="content"]/@src')
                   if not is_missing(src)]
        if working:
            el.set('src', working[0])
            continue
        entry, entries = el.getparent(), el.getparent().getparent()
        if entries is not None:
            entries.remove(entry)
            if entries.xpath('local-name()="pageList" and not(*[local-name()="pageTarget"])'):
                entries.getparent().remove(entries)
    # entries have the same number if they lead to the same place, and none may be left out
    numbers = {}
    for entry in ncx.xpath('//*[@playOrder]') if gone else ():
        src = ''.join(entry.xpath('*[local-name()="content"]/@src'))
        entry.set('playOrder', str(numbers.setdefault(src, len(numbers) + 1)))
    return gone


def _links_of(container, name):
    """The files that a file of the book loads or leads to."""
    if name != container.opf_name:
        return {container.href_to_name(href, name) for href, _line, _at in container.iterlinks(name)}
    ids = set(container.opf_xpath(
        '//opf:itemref/@idref|//opf:item/@fallback|//opf:item/@media-overlay|//opf:spine/@page-map'
        '|//opf:item[contains(@properties, "nav")]/@id|//opf:meta[@name="cover"]/@content'))
    # an id that is there twice can mean either file
    return {container.href_to_name(el.get('href'), name) for el in container.opf_xpath('//*[@href]')
            if el.tag.rpartition('}')[2] != 'item' or el.get('id') in ids}


def _has_text(container, name):
    """Whether there is more to read on a page, apart from its links, than on a cover or in a table of
    contents."""
    text = container.parsed(name).xpath(
        '//*[local-name()="body"]//text()[not(ancestor::*[local-name()="a"])]')
    return len(''.join(''.join(text).split())) > 200


def _reading(container, name):
    """What there is to read on a page, without spaces. What describes a picture does not count."""
    return ''.join(''.join(container.parsed(name).xpath(
        '//*[local-name()="body"]//text()[not(parent::*[local-name()="style" '
        'or local-name()="title" or local-name()="desc"])]')).split())


#: What can be on a page that is only there for a picture
_PICTURE_PAGE = frozenset({'br', 'desc', 'div', 'figure', 'image', 'img', 'p', 'section', 'span',
                           'svg', 'title'})


def _picture_on(container, name):
    """The picture that is all there is on a page. It is ``''`` if the page is empty, and ``None`` if
    there is something else."""
    from calibre.ebooks.oeb.base import OEB_DOCS, iterlinks

    if container.mime_map.get(name) not in OEB_DOCS or _reading(container, name):
        return None
    page = container.parsed(name)
    elements = page.xpath('//*[local-name()="body"]//*')
    if {el.tag.rpartition('}')[2] for el in elements} - _PICTURE_PAGE:
        return None
    pictures = {container.href_to_name(href, name) for el, _attribute, href, _at
                in iterlinks(page, False) if el.tag.rpartition('}')[2] in ('img', 'image')} or {''}
    return pictures.pop() if len(pictures) == 1 else None


def _second_covers(container, names):
    """Delete those pages that show the cover once more, or nothing since their picture is missing.
    What leads there leads to the cover at the start then. -> whether there was one

    A conversion leaves such a page at the end if its own page for the cover takes the first place.
    """
    from calibre.ebooks.oeb.polish.cover import get_raster_cover_name
    from calibre.ebooks.oeb.polish.replace import replace_links

    first = next((name for name, _linear in container.spine_names), None)
    cover = get_raster_cover_name(container)
    if not cover or _picture_on(container, first) != cover:
        return False
    art = container.raw_data(cover, decode=False)

    def is_second(name):
        picture = _picture_on(container, name)
        if picture:
            return container.raw_data(picture, decode=False) == art
        return picture == '' and 'cover' in posixpath.basename(name).lower()

    second = [name for name in names if is_second(name)]
    if second:
        elsewhere = '\n'.join(_elsewhere(container).values()).lower()
        second = [name for name in second if posixpath.basename(name).lower() not in elsewhere]
    for name in second:
        container.remove_item(name)
    if second:
        replace_links(container, dict.fromkeys(second, first), lambda name, place: '')
    return bool(second)


def _unused_files(container, errors):
    """No reader shows a file that nothing refers to, so it goes. One that is only missing in the
    manifest is added to it.

    calibre looks no further than the pages in the reading order. Here a file stays if anything has a
    link to it that does not go itself. So does a page with a text of its own, and a picture called
    cover in a book that does not say what its cover is.
    """
    from calibre.ebooks.oeb.base import OEB_DOCS
    from calibre.ebooks.oeb.polish.cover import get_raster_cover_name

    done = _second_covers(container, {e.name for e in errors})
    errors = [e for e in errors if container.exists(e.name)]
    unused, has_cover = {}, get_raster_cover_name(container)
    for name in {e.name for e in errors}:
        base, mime = posixpath.basename(name).lower(), container.mime_map[name]
        if (_has_text(container, name) if mime in OEB_DOCS
                else mime.startswith('image/') and 'cover' in base and not has_cover):
            continue
        unused[name] = base
    listed = {container.opf_name}.union(container.href_to_name(href, container.opf_name)
                                        for href in container.opf_xpath('//opf:item/@href'))
    elsewhere, needed = _elsewhere(container), set()
    stay = [name for name in container.mime_map if name not in unused]
    for name in stay:
        links, text = _links_of(container, name), elsewhere[name].lower()
        if name in listed:
            needed |= links
        named = [other for other, base in unused.items() if other in links or base in text]
        stay += named
        for other in named:
            del unused[other]
    for name in unused:
        container.remove_item(name)
    unlisted = {e.name for e in errors if e.name in needed and e.name not in listed}
    for name in unlisted:
        container.add_name_to_manifest(name)
    return bool(done or unused or unlisted)


def _package(container, errors):
    """Entries of the package file that are there for nothing or twice, and what refers to them."""
    from uuid import uuid4

    from calibre.ebooks.oeb.base import DC, NCX_MIME, OEB_DOCS, urlunquote
    from lxml import etree

    find, remove = container.opf_xpath, container.remove_from_xml
    before = etree.tostring(container.opf)
    taken = set(find('//@id'))

    for item in find('//opf:manifest/opf:item[not(@href)]'):
        remove(item)
    for href in {e.bad_href for e in errors if hasattr(e, 'bad_href')}:
        # one on the web has no name in the book, and it has to be listed
        if container.href_to_name(href, container.opf_name):
            container.remove_item(container.href_to_name(href, container.opf_name))
    for el in find('//*[@id=""]'):
        del el.attrib['id']
    for item in find('//opf:manifest/opf:item[not(@id)]'):
        item.set('id', _new_id(posixpath.basename(item.get('href')), taken))
    items, same = {}, {}
    for item in find('//opf:manifest/opf:item'):
        first = items.setdefault(item.get('href'), item)
        if first is not item:
            properties = first.get('properties', '').split() + item.get('properties', '').split()
            if properties:
                first.set('properties', ' '.join(dict.fromkeys(properties)))
            same[item.get('id')] = first.get('id')
            remove(item)
    if same:
        _change_package_ids(container, same)

    files, seen = container.manifest_id_map, set()
    for page in find('//opf:spine/opf:itemref'):
        if page.get('idref') not in files or page.get('idref') in seen:
            remove(page)
        seen.add(page.get('idref'))
    for page in find('//opf:spine/opf:itemref[1][@linear="no"]'):
        name = files[page.get('idref')]
        if (container.mime_map.get(name) in OEB_DOCS and not _has_text(container, name) and
                container.parsed(name).xpath('//*[local-name()="img" or local-name()="image"]')):
            # that is the cover; other pages may have a reason not to be in the reading order
            del page.attrib['linear']
    for spine in find('//opf:spine[@toc]'):
        if container.mime_map.get(files.get(spine.get('toc'))) != NCX_MIME:
            del spine.attrib['toc']

    # some books have the name of the picture there in place of its id
    pictures = {posixpath.basename(name): i for i, name in files.items()
                if container.mime_map.get(name, '').startswith('image/')}
    for cover in find('//opf:metadata/opf:meta[@name="cover"]'):
        if cover.get('content') not in files:
            picture = pictures.get(posixpath.basename(urlunquote(cover.get('content', ''))))
            if picture:
                cover.set('content', picture)
            else:
                remove(cover)
    for cover in find('//opf:metadata/opf:meta[@name="cover"]')[1:]:
        remove(cover)
    _second_covers(container, [files[page.get('idref')]
                               for page in find('//opf:spine/opf:itemref[@linear="no"]')])

    for name in find('//opf:metadata/dc:identifier'):
        if not (name.text or '').strip():
            remove(name)
    names = find('//opf:metadata/dc:identifier')
    # the key to a font that is encrypted is made of the identifier, so there it stays as it is
    if container.opf.get('unique-identifier') not in [el.get('id') for el in names] and not (
            container.obfuscated_fonts):
        if not names:
            for metadata in find('//opf:metadata'):
                names = [metadata.makeelement(DC('identifier'))]
                names[0].text = 'urn:uuid:%s' % uuid4()
                container.insert_into_xml(metadata, names[0])
        if names:
            if not names[0].get('id'):
                names[0].set('id', _new_id('uid', taken))
            container.opf.set('unique-identifier', names[0].get('id'))

    changed = etree.tostring(container.opf) != before
    if changed:
        container.dirty(container.opf_name)
    return changed


#: What is corrected and how, by the class calibre has for the error. A correction gets the book and
#: all errors for it that one of the checks has found. It returns ``False`` if it did nothing.
CORRECTIONS = {
    'BadDestinationFragment': _missing_places,
    'BadEntity': _well_formed,
    'BadNamespace': _well_formed,
    'CaseMismatch': _as_calibre,
    'DanglingIdReference': _as_calibre,
    'DanglingLink': _missing_files,
    'DuplicateHref': _package,
    'DuplicateId': _double_ids,
    'EmptyFile': _as_calibre,
    'EmptyID': _package,
    'EmptyIdentifier': _package,
    'EscapedName': _file_names,
    'FontAliasing': _font_names,
    'HTMLParseError': _well_formed,
    'IncorrectCover': _package,
    'IncorrectIdref': _package,
    'IncorrectToc': _package,
    'InvalidFont': _no_fonts,
    'InvalidId': _valid_ids,
    'MimetypeMismatch': _file_types,
    'MissingHref': _package,
    'MissingNCXRef': _as_calibre,
    'MultipleCovers': _package,
    'NamedEntities': _well_formed,
    'NoHref': _package,
    'NoUID': _package,
    'NonLinearItems': _package,
    'NonUTF8': _well_formed,
    'NookCover': _as_calibre,
    'PrivateEntities': _well_formed,
    'Unmanifested': _unused_files,
    'UnreferencedDoc': _unused_files,
    'UnreferencedResource': _unused_files,
    'XMLParseError': _well_formed,
}


#: What to call an error if what calibre says about it only fits one file
FILE_ERRORS = {
    'HTMLParseError': _('Page that is not well-formed'),
    'PrivateEntities': _('File with entities of its own'),
    'XMLParseError': _('File that is not well-formed'),
}


#: What is corrected in the stylesheets, by the name that calibre's check has for it
STYLE_ERRORS = {
    'block-no-empty': _('Empty rule'),
    'color-no-invalid-hex': _('Invalid colour'),
    'declaration-block-no-duplicate-properties': _('Duplicate property in a rule'),
    'declaration-block-no-shorthand-property-overrides': _('Property that a later one overrides'),
    'font-family-no-duplicate-names': _('Duplicate font in a list'),
    'font-family-no-missing-generic-family-keyword': _('Font without a fallback'),
    'no-descending-specificity': _('General rule behind a more specific one'),
    'no-duplicate-selectors': _('Second rule for the same elements'),
    'property-no-unknown': _('Entry for certain readers, marked as intended'),
}


def _check_files(container):
    """What Check book looks at first, which is each file by itself."""
    from calibre.ebooks.oeb.base import OEB_DOCS, OEB_STYLES
    from calibre.ebooks.oeb.polish.check.images import check_raster_images
    from calibre.ebooks.oeb.polish.check.main import XML_TYPES
    from calibre.ebooks.oeb.polish.check.parsing import (EmptyFile, check_encoding_declarations,
                                                         check_xml_parsing)
    from calibre.ebooks.oeb.polish.cover import is_raster_image

    errors = []
    for name, mime in container.mime_map.items():
        raw = container.raw_data(name, decode=False)
        if mime in XML_TYPES or mime in OEB_DOCS:
            errors += check_xml_parsing(name, mime, raw)
            errors += check_encoding_declarations(name, container)
        elif is_raster_image(mime):
            errors += check_raster_images(name, mime, raw)
        elif mime in OEB_STYLES and not raw:
            errors.append(EmptyFile(name))
    return errors


def _checks():
    """What it looks at next, but for the stylesheets: it needs a browser for them, which there is
    only in the main thread of calibre.

    The links come before the ids, as calibre changes an id only in links that have it as it is."""
    from calibre.ebooks.oeb.polish.check.fonts import check_fonts
    from calibre.ebooks.oeb.polish.check.links import (check_link_destinations, check_links,
                                                       check_mimetypes)
    from calibre.ebooks.oeb.polish.check.opf import check_opf
    from calibre.ebooks.oeb.polish.check.parsing import check_filenames, check_ids, check_markup
    return (check_links, check_opf, check_mimetypes, check_filenames, check_link_destinations,
            check_ids, check_fonts, check_markup)


def _text(container):
    """What there is to read on each page that has a text. The order does not count: calibre puts the
    pages that readers are told to skip at the end, so one that is no longer among them has another
    place."""
    from calibre.ebooks.oeb.base import OEB_DOCS

    return sorted(filter(None, (_reading(container, name) for name in dict(container.spine_names)
                                if container.mime_map[name] in OEB_DOCS)))


def _settle(container, checks, names, corrections=CORRECTIONS):
    """Correct what some checks find. -> ``(corrected, left)``, each as ``{kind: number}``

    One correction can bring up or settle another error, so the book is checked until there is nothing
    more to correct. What is still there after its correction is not tried again. ``names`` gets what
    each kind of error is called.
    """
    first, tried = None, set()
    busy = True
    while busy:
        busy, found = False, Counter()
        if container.opf_name in container.dirtied:
            # calibre sorts some errors by line, and a new entry has none until the file is read again
            container.commit_item(container.opf_name)
        for check in checks:
            errors, new = {}, set()
            for error in check(container):
                kind = type(error).__name__
                found[kind] += 1
                # calibre 6.7 has no name for a kind of error, but its first message is as good
                names.setdefault(kind, getattr(error, 'RULE_NAME', '') or error.msg)
                if kind in corrections and (kind, error.name, error.msg) not in tried:
                    new.add((kind, error.name, error.msg))
                    errors.setdefault(corrections[kind], []).append(error)
            tried |= new
            for correction, its_errors in errors.items():
                busy = correction(container, its_errors) is not False or busy
        first = found if first is None else first
    return first - found, found


def correct(container):
    """Correct the errors of an unpacked book. -> ``(corrected, left)``, each as ``{error: number}``

    calibre saves the package file with every EPUB 3, and many corrections have to save ``toc.ncx``.
    So if one of the two is damaged, nothing is corrected.
    """
    from calibre.ebooks.oeb.base import NCX_MIME, OPF_MIME

    names = dict(STYLE_ERRORS, **FILE_ERRORS)
    keep = any(container.mime_map[name] in (NCX_MIME, OPF_MIME)
               for name in _damaged(container, _check_files(container)))
    text = _text(container)
    corrected, left = _settle(container, (_check_files,), names, {} if keep else CORRECTIONS)
    if not keep:
        for done, still in _settle(container, _checks(), names), _stylesheets(container):
            corrected += done
            left += still
        if _text(container) != text:
            raise ValueError(_('the text of a page would have changed'))
    return tuple({names[kind]: number for kind, number in errors.items()}
                 for errors in (corrected, left))
