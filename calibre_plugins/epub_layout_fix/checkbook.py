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
from collections import Counter

__license__ = 'GPL v3'


def _as_calibre(container, errors):
    """What the button beside the error does."""
    for error in errors:
        error(container)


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


def _valid_ids(container, errors):
    """calibre 6.7 does not change an id in the stylesheets, so there it stays as it is. In the
    package file calibre changes it without most of what refers to it."""
    elsewhere = '\n'.join(_elsewhere(container).values())
    ids = [e for e in errors if hasattr(e, 'fix_batch') and e.name != container.opf_name
           and not re.search('#%s(?![\\w:.-])' % re.escape(e.invalid_id), elsewhere)]
    return bool(ids) and ids[0].fix_batch(container, ids)


def _double_ids(container, errors):
    """A link leads to the first element with the id, so the others can do without. If a stylesheet
    uses it, they all look as they do because of it. And an entry of the manifest or of ``toc.ncx``
    has to have one."""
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
    return bool(ids)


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


def _missing_files(container, errors):
    """A page does without the file, and a list without the entry.

    calibre's own correction covers neither ``toc.ncx`` nor the guide. It does cover the stylesheets,
    but it takes a missing font out of a list of fonts in a way that makes the whole list invalid. So
    they are left alone.
    """
    from calibre.ebooks.oeb.base import NCX_MIME, OEB_DOCS, iterlinks
    from calibre.ebooks.oeb.polish.utils import extract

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
    return done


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


#: The letters that a page may have outside its links and still be no more than an old cover or an old
#: table of contents.
_LITTLE_TEXT = 200


def _unused_files(container, errors):
    """No reader shows a file that nothing refers to, so it goes. One that is only missing in the
    manifest is added to it.

    calibre looks no further than the pages in the reading order. Here a file stays if anything has a
    link to it that does not go itself. So does a page with a text of its own, and a picture called
    cover in a book that does not say what its cover is.
    """
    from calibre.ebooks.oeb.base import OEB_DOCS
    from calibre.ebooks.oeb.polish.cover import get_raster_cover_name

    unused, has_cover = {}, get_raster_cover_name(container)
    for name in {e.name for e in errors}:
        base, mime = posixpath.basename(name).lower(), container.mime_map[name]
        if mime in OEB_DOCS:
            text = container.parsed(name).xpath(
                '//*[local-name()="body"]//text()[not(ancestor::*[local-name()="a"])]')
            if len(''.join(''.join(text).split())) > _LITTLE_TEXT:
                continue
        elif mime.startswith('image/') and 'cover' in base and not has_cover:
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
    return bool(unused or unlisted)


#: What is corrected and how, by the class calibre has for the error. A correction gets the book and
#: all errors for it that one of the checks has found. It returns ``False`` if it did nothing.
CORRECTIONS = {
    'BadDestinationFragment': _missing_places,
    'CaseMismatch': _as_calibre,
    'DanglingIdReference': _as_calibre,
    'DanglingLink': _missing_files,
    'DuplicateId': _double_ids,
    'EscapedName': _file_names,
    'InvalidId': _valid_ids,
    'MimetypeMismatch': _file_types,
    'MissingNCXRef': _as_calibre,
    'NookCover': _as_calibre,
    'Unmanifested': _unused_files,
    'UnreferencedDoc': _unused_files,
    'UnreferencedResource': _unused_files,
}


def _checks():
    """What Check book looks at, but for the stylesheets: it needs a browser for them, which there is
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
    """What there is to read on each page, in the order of the book."""
    from calibre.ebooks.oeb.base import OEB_DOCS

    return [''.join(''.join(container.parsed(name).xpath(
        '//*[local-name()="body"]//text()[not(parent::*[local-name()="style"])]')).split())
        for name, _linear in container.spine_names if container.mime_map[name] in OEB_DOCS]


def correct(container):
    """Correct the errors of an unpacked book. -> ``(corrected, left)``, each as ``{error: number}``

    One correction can bring up or settle another error, so the book is checked until there is nothing
    more to correct. What is still there after its correction is not tried again.
    """
    text = _text(container)
    first, tried, names = None, set(), {}
    busy = True
    while busy:
        busy, found = False, Counter()
        if container.opf_name in container.dirtied:
            # calibre sorts some errors by line, and a new entry has none until the file is read again
            container.commit_item(container.opf_name)
        for check in _checks():
            errors, new = {}, set()
            for error in check(container):
                kind = type(error).__name__
                found[kind] += 1
                # calibre 6.7 has no name for a kind of error, but its first message is as good
                names.setdefault(kind, getattr(error, 'RULE_NAME', '') or error.msg)
                if kind in CORRECTIONS and (kind, error.name, error.msg) not in tried:
                    new.add((kind, error.name, error.msg))
                    errors.setdefault(CORRECTIONS[kind], []).append(error)
            tried |= new
            for correction, its_errors in errors.items():
                busy = correction(container, its_errors) is not False or busy
        first = found if first is None else first
    if _text(container) != text:
        raise ValueError(_('the text of a page would have changed'))
    return tuple({names[kind]: number for kind, number in errors.items()}
                 for errors in (first - found, found))
