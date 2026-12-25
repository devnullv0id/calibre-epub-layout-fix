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
    """The text of everything that can name a file or a place without calibre looking for it there,
    such as scripts, page maps, drawings and what goes with a recording. If calibre changes a name,
    it is still the old one there."""
    from calibre.ebooks.oeb.base import NCX_MIME, OEB_DOCS, OEB_STYLES, urlunquote
    from calibre.ebooks.oeb.polish.utils import OEB_FONTS

    texts, scripts = [], []
    for name, mime in container.mime_map.items():
        if mime in OEB_DOCS:
            texts += container.parsed(name).xpath(
                '//@srcset|//@usemap|//@*[starts-with(name(), "data-")]'
                '|//@*[name() != "style" and contains(., "url(")]')
            scripts += container.parsed(name).xpath('//*[local-name()="script"]/text()')
        elif not (name == container.opf_name or name.startswith('META-INF/') or mime == NCX_MIME
                  or mime in OEB_STYLES or mime in OEB_FONTS
                  or mime.startswith(('image/', 'audio/', 'video/')) and mime != 'image/svg+xml'):
            text = container.raw_data(name, decode=False).decode('utf-8', 'replace')
            (scripts if 'script' in mime or 'json' in mime else texts).append(text)
    # a script has the name of a place in quotes
    texts += [re.sub('[\'"`]', '#', script) for script in scripts]
    return urlunquote(html.unescape('\n'.join(texts)))


def _rename(container, names):
    """Rename files, all at once, but for those that would still have the old name elsewhere."""
    from calibre.ebooks.oeb.polish.replace import rename_files

    elsewhere = _elsewhere(container).lower()
    taken, renamed = {name.lower() for name in container.name_path_map}, {}
    for old, new in names.items():
        if posixpath.basename(old).lower() in elsewhere:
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
    elsewhere = _elsewhere(container)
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


#: What is corrected and how, by the class calibre has for the error. A correction gets the book and
#: all errors of its class that one of the checks has found. It returns ``False`` if it did nothing.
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
        for check in _checks():
            errors = {}
            for error in check(container):
                errors.setdefault(type(error).__name__, []).append(error)
            for kind, all_of_it in errors.items():
                found[kind] += len(all_of_it)
                # calibre 6.7 has no name for a kind of error, but its first message is as good
                names.setdefault(kind, getattr(all_of_it[0], 'RULE_NAME', '') or all_of_it[0].msg)
                new = [e for e in all_of_it if (kind, e.name, e.msg) not in tried]
                if kind in CORRECTIONS and new:
                    tried.update((kind, e.name, e.msg) for e in new)
                    busy = CORRECTIONS[kind](container, new) is not False or busy
        first = found if first is None else first
    if _text(container) != text:
        raise ValueError(_('the text of a page would have changed'))
    return tuple({names[kind]: number for kind, number in errors.items()}
                 for errors in (first - found, found))
