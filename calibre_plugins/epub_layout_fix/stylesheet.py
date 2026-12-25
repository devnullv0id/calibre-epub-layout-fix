#!/usr/bin/env python3
"""Corrects what calibre's *Check book* finds in a stylesheet.

Text goes in and text comes out, without anything of calibre, so it can be tested on its own. Only
what is corrected changes, everything else stays as it was to the last space. calibre would write the
whole stylesheet anew, and that breaks a selector now and then. A stylesheet that can't be read
without doubt is left alone.
"""

from __future__ import annotations

import re
from collections import Counter

__license__ = 'GPL v3'

#: Only the white space of ASCII is any in a stylesheet.
_FLAGS = re.ASCII | re.DOTALL | re.IGNORECASE

# Both can be read in one way only, or a search would try all of them when it finds nothing
_COMMENT = r'/\*[^*]*\*+(?:[^/*][^*]*\*+)*/'
_ESCAPE = r'\\(?:(?:[0-9a-f]{6}|[0-9a-f]{1,5}(?![0-9a-f]))(?:\r\n|\s|(?!\s))|\r\n|[^0-9a-f])'
_STRING = r'"(?:[^"\\\n\r]|{0})*"|\'(?:[^\'\\\n\r]|{0})*\''.format(_ESCAPE)
_URL = r'url\(\s*(?:%s|(?:[^"\'()\\\s]|%s)*)\s*\)' % (_STRING, _ESCAPE)

#: What tells where something ends. A quote that begins no text is a mistake.
_TOKEN_RE = re.compile('|'.join((_COMMENT, _STRING, _URL, _ESCAPE, r'[][{}();,"\']')), _FLAGS)
_SPACE_RE = re.compile(r'(?:\s|\ufeff|<!--|-->|%s)*' % _COMMENT, _FLAGS)
_DECLARATION_RE = re.compile(
    r'((?:\s|%s)*([-\w*]+)\s*:)(.*?)(\s*(?:!\s*important\s*)?)' % _COMMENT, _FLAGS)
_ESCAPE_RE = re.compile(r'\\(?:([0-9a-f]{1,6})\s?|\r\n|(.))', _FLAGS)
#: An url with the white space in front of it, or something in which one is only a text
_URL_RE = re.compile(r'\s*(?:%s|%s|(%s))' % (_COMMENT, _STRING, _URL), _FLAGS)

_SIZE = r'(?:x{1,2}-)?(?:small|large)|medium|smaller|larger'
#: The value of ``font`` up to the fonts, which come after the size
_BEFORE_FONTS_RE = re.compile(
    r'\s*(?:[-\w]+\s+)*?(?:[\d.]+(?:%%|[a-z]+)|%s)(?:\s*/\s*[\w.%%]+)?(?=[\s"\'])' % _SIZE, _FLAGS)
#: The name of a font that ends like a style, as in ``Arial Bold``
_STYLED_RE = re.compile(r'(?:[a-z_][-\w]*\s+)+(?:normal|italic|oblique|bold|bolder|lighter'
                        r'|(?:(?:semi|extra|ultra)-)?(?:condensed|expanded)|%s)' % _SIZE, _FLAGS)
#: What says enough in a list of fonts for calibre's check, though it is not the name of one
_GENERIC = frozenset((
    'serif', 'sans-serif', 'monospace', 'cursive', 'fantasy', 'system-ui', 'ui-serif',
    'ui-sans-serif', 'ui-monospace', 'ui-rounded', 'inherit', 'initial', 'unset', 'revert',
    'revert-layer'))
#: Properties that calibre's check does not know, but that some readers do
_INTENDED_RE = re.compile(r'(?:adobe|oeb)-|text-wrap-(?:mode|style)$')


class _Unreadable(ValueError):
    pass


class _Declaration:
    """``lead value end``, where the name is part of the lead. It is empty if there is none, as in the
    white space behind the last semicolon."""

    def __init__(self, text):
        found = _DECLARATION_RE.fullmatch(text)
        self.lead, name, self.value, self.end = found.groups() if found else (text, '', '', '')
        self.name = name.lower()

    def __str__(self):
        return self.lead + self.value + self.end


class _Rule:
    """A rule, or what else there is in a stylesheet: ``before head { body }`` or ``before head;``.
    There are white space and comments in front of it. A block of rules has them in ``rules``."""

    def __init__(self, before, head, body):
        self.before, self.head, self.body, self.rules, self.rest = before, head, body, None, ''
        self.kind = re.match(r'@[-\w]*|', head).group().lower()
        if self.kind in ('@media', '@supports') and body is not None:
            self.rules, self.rest = _read(body)
        elif '{' in _TOKEN_RE.findall(body or '') and not self.kind.endswith('keyframes'):
            raise _Unreadable('rules in a rule')
        elif body is None and not self.kind:
            raise _Unreadable('no rule')

    def __str__(self):
        body = self.body if self.rules is None else _write(self.rules, self.rest)
        return self.before + self.head + (';' if body is None else '{%s}' % body)

    def declarations(self):
        return [_Declaration(text) for text in _split(self.body, ';')]

    def keep(self, declarations, kept):
        """Write those that are to stay. The last one ends where the last one did."""
        if kept and kept[-1] is not declarations[-1]:
            kept[-1].end = kept[-1].end.rstrip() + re.search(r'\s*$', str(declarations[-1])).group()
        self.body = ';'.join(map(str, kept))


def _split(text, separator):
    """Cut a text at each of the separators that is not in brackets, in a string or in a comment."""
    parts, start, depth = [], 0, 0
    for token in _TOKEN_RE.finditer(text):
        if token.group() in ('(', '[', '{'):
            depth += 1
        elif token.group() in (')', ']', '}'):
            depth -= 1
        elif token.group() == separator and not depth:
            parts.append(text[start:token.start()])
            start = token.end()
    return parts + [text[start:]]


def _read(css):
    """-> ``(rules, rest)``, the rest being the white space at the end"""
    rules, start, opened, open_ = [], 0, 0, []

    def add(end, body):
        at = _SPACE_RE.match(css, start, end).end()
        rules.append(_Rule(css[start:at], css[at:end], body))

    for token in _TOKEN_RE.finditer(css):
        text = token.group()
        if text in ('(', '[', '{'):
            if text == '{' and not open_:
                opened = token.start()
            open_.append(text)
        elif text in (')', ']', '}'):
            if not open_ or open_.pop() + text not in ('()', '[]', '{}'):
                raise _Unreadable('brackets')
            if text == '}' and not open_:
                add(opened, css[opened + 1:token.start()])
                start = token.end()
        elif text in ('"', "'"):
            raise _Unreadable('a string without an end')
        elif text == ';' and not open_:
            add(token.start(), None)
            start = token.end()
    if open_ or not _SPACE_RE.fullmatch(css, start):
        raise _Unreadable('a rule without an end')
    if '\ufeff' in css[1:]:
        raise _Unreadable('a mark that belongs to the beginning, and in a name otherwise')
    return rules, css[start:]


def _write(rules, rest):
    return ''.join(map(str, rules)) + rest


def _corrected(css, correct):
    """A stylesheet with what ``correct(rule)`` makes of its rules. It returns whether one is to stay.
    A comment in front of one that is not stays all the same: it may belong to more than that."""
    def work(rules, rest):
        kept, comments = [], ''
        for rule in rules:
            if rule.rules:
                rule.rules, rule.rest = work(rule.rules, rule.rest)
                stays = rule.rules
            else:
                stays = correct(rule)
            if stays:
                rule.before, comments = comments + rule.before, ''
                kept.append(rule)
            elif rule.before.strip():
                comments += rule.before.rstrip()
        return kept, comments + rest

    try:
        rules, rest = _read(css)
    except _Unreadable:
        return css
    return _write(*work(rules, rest))


def _text(token):
    """What a string or an url says."""
    inner = re.fullmatch(r'(?:url\(\s*)?(.*?)(?:\s*\))?', token, re.S | re.I).group(1)
    return _ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 16)) if m.group(1) else m.group(2) or '',
                          inner[1:-1] if inner[:1] in ('"', "'") else inner)


def without_files(css, is_missing):
    """A stylesheet that does without some of the files it loads. ``is_missing(url)`` tells which."""
    def left_of(url):
        return '' if url.group(1) and is_missing(_text(url.group(1))) else url.group()

    def without(declaration):
        """Whether anything is left of a declaration"""
        parts = []
        for part in _split(declaration.value, ','):
            left = _URL_RE.sub(left_of, part)
            # a font does not need what is said about a file that is not there
            if left == part or left.strip() and declaration.name != 'src':
                parts.append(left)
        declaration.value = ','.join(parts)
        return bool(parts)

    def correct(rule):
        if rule.kind == '@import':
            return not any(is_missing(_text(token)) for token in _TOKEN_RE.findall(rule.head)
                           if token[0] in '"\'uU')
        if rule.body is None or rule.kind not in ('', '@font-face', '@page'):
            return True
        declarations = rule.declarations()
        kept = [d for d in declarations if not d.name or without(d)]
        rule.keep(declarations, kept)
        names, left = [{d.name for d in some if d.name} for some in (declarations, kept)]
        return left == names or bool(left) and ('src' in left or 'src' not in names)

    return _corrected(css, correct)


def _font(text):
    """-> ``(name, generic)`` of an entry in a list of fonts"""
    text = re.sub(_COMMENT, ' ', text, flags=_FLAGS).strip()
    if text[:1] in ('"', "'"):
        return _text(text).lower(), False
    name = ' '.join(_text(text).split()).lower()
    return name, name in _GENERIC


def _list_fonts(declaration, fonts, corrected, left):
    """Have each font of a list there once, and at the end what a reader can show in place of them."""
    value, listed = declaration.value, {}
    before = _BEFORE_FONTS_RE.match(value) if declaration.name == 'font' else None
    if not (before or declaration.name == 'font-family') or '(' in _TOKEN_RE.findall(value):
        return
    before = before.group() if before else ''
    parts = _split(value[len(before):], ',')
    for part in parts:
        listed.setdefault(_font(part), part)
    if ('', False) in listed:
        return
    corrected['font-family-no-duplicate-names'] += len(parts) - len(listed)

    names, parts, kind = list(listed), list(listed.values()), None
    if not any(generic for _name, generic in names):
        kind = next((fonts[name] for name, _generic in names if name in fonts), None)
        (corrected if kind else left)['font-family-no-missing-generic-family-keyword'] += 1
    if kind:
        names.append((kind, True))
        parts.append(' ' + kind)
    for i, (_name, generic) in enumerate(names[1:]):
        name = parts[i].strip()
        if generic and _STYLED_RE.fullmatch(name):
            # calibre's check does not see the fallback behind it if there are no quotes
            parts[i] = parts[i].replace(name, '"%s"' % ' '.join(name.split()))
            corrected['font-family-no-missing-generic-family-keyword'] += not kind
    declaration.value = before + ','.join(parts)


def _marked(css, corrected):
    """Say in a comment that what is there for certain readers is intended. It is for everything from
    there to the end of the stylesheet, so there is one in front of the first of them."""
    def correct(rule):
        if not rule.kind and rule.body is not None:
            declarations = rule.declarations()
            for declaration in declarations:
                if _INTENDED_RE.match(declaration.name):
                    if not corrected['property-no-unknown']:
                        space = re.match(r'\s*', declaration.lead).group()
                        declaration.lead = (space + '/* stylelint-disable property-no-unknown */'
                                            + declaration.lead)
                    corrected['property-no-unknown'] += 1
            rule.keep(declarations, declarations)
        return True

    return css if 'stylelint-disable' in css else _corrected(css, correct)


def tidied(css, fonts):
    """Correct what there is no file involved in. -> ``(css, corrected, left)``, the last two as
    ``{error: number}`` with the names that calibre's check has for them.

    ``fonts`` tells which kind the fonts of the book are of, as ``{name in lower case: 'serif'}``.
    """
    corrected, left = Counter(), Counter()

    def correct(rule):
        if not rule.kind and rule.body is not None:
            declarations = rule.declarations()
            for declaration in declarations:
                _list_fonts(declaration, fonts, corrected, left)
            rule.keep(declarations, declarations)
        return True

    return _marked(_corrected(css, correct), corrected), +corrected, +left
