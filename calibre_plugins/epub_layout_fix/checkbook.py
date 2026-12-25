#!/usr/bin/env python3
"""Corrects what calibre's *Check book* finds in a book.

Check book can correct errors itself, but it leaves the choice to someone who looks at the book. Some
of its corrections do more harm than the error, so only those in :data:`CORRECTIONS` are used here.
Everything else is left as it is and named in the result.
"""

from __future__ import annotations

from collections import Counter

__license__ = 'GPL v3'


def _as_calibre(container, errors):
    """What the button beside the error does."""
    for error in errors:
        error(container)


def _file_types(container, errors):
    """The type in the manifest goes by the name of the file. If a picture really is of the type that
    is there, it is the name that is wrong."""
    from calibre.utils.imghdr import what

    wrong = [e for e in errors if e.change_ext_to is None and e.opf_mt != 'image/%s' % what(
        None, container.raw_data(e.file_name, decode=False))]
    _as_calibre(container, wrong)
    return bool(wrong)


#: What is corrected and how, by the class calibre has for the error. A correction gets the book and
#: all errors of its class that one of the checks has found. It returns ``False`` if it did nothing.
CORRECTIONS = {
    'CaseMismatch': _as_calibre,
    'DanglingIdReference': _as_calibre,
    'MimetypeMismatch': _file_types,
    'MissingNCXRef': _as_calibre,
    'NookCover': _as_calibre,
}


def _checks():
    """What Check book looks at, but for the stylesheets: it needs a browser for them, which there is
    only in the main thread of calibre."""
    from calibre.ebooks.oeb.polish.check.fonts import check_fonts
    from calibre.ebooks.oeb.polish.check.links import (check_link_destinations, check_links,
                                                       check_mimetypes)
    from calibre.ebooks.oeb.polish.check.opf import check_opf
    from calibre.ebooks.oeb.polish.check.parsing import check_filenames, check_ids, check_markup
    return (check_links, check_opf, check_mimetypes, check_filenames, check_ids,
            check_link_destinations, check_fonts, check_markup)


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
