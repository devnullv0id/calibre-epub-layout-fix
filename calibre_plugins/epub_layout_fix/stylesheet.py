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
from copy import copy
from functools import lru_cache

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
_LENGTH = r'[-+]?(?:[\d.]+(?:px|pt|pc|em|ex|cm|mm|in|%)|0)'
_NAME = r'(?:%s|-?[a-z_][-\w]*(?:\s+-?[a-z_][-\w]*)*)' % _STRING
#: Properties that set others as well, and the values of them that every reader understands
_SHORT_FORMS = {name: re.compile(r'\s*(?:inherit|%s)\s*' % values, _FLAGS) for name, values in (
    ('font', r'(?:(?:normal|italic|oblique|small-caps|bold|bolder|lighter|[1-9]00)\s+)*(?:{0}|{1})'
             r'(?:\s*/\s*(?:normal|{0}|[\d.]+))?(?:\s+|(?=["\'])){2}(?:\s*,\s*{2})*'.format(
                 _LENGTH, _SIZE, _NAME)),
    ('margin', r'(?:%s|auto)(?:\s+(?:%s|auto)){0,3}' % (_LENGTH, _LENGTH)),
    ('padding', r'%s(?:\s+%s){0,3}' % (_LENGTH, _LENGTH)))}
#: Properties that set one thing each, and no two of them the same
_SINGLE_RE = re.compile(r'line-height|font-(?:style|variant|weight|stretch|size|family)'
                        r'|(?:margin-|padding-)?(?:top|right|bottom|left)'
                        r'|(?:min-|max-)?(?:width|height)'
                        r'|text-(?:align|indent|transform|decoration)')
#: The first words of properties that can set the same although they begin with another word
_KIN = {word: words.split()[0] for words in (
    'align justify place', 'baseline alignment vertical', 'font line', 'hyphens adobe',
    'overflow word', 'text white', 'inset top right bottom left',
    'size width height inline block logical',
    'break page column columns gap row grid oeb') for word in words.split()}
_IDENT = r'(?:%s|[-\w]|[^\x00-\x7f])+' % _ESCAPE
_SELECTOR_RE = re.compile(
    r'(?P<step>\s*[>+~]\s*|\s+)|(?P<type>(?:(?:{0}|\*)?\|)?(?:{0}|\*))|(?P<id>#{0})'
    r'|(?P<kind>\.{0}|\[(?:[^]"\']|{1})*\])'
    r'|(?P<part>::{0}|:(?:first-line|first-letter|before|after)\b(?!-))'
    r'|(?P<state>:{0}(?:\([^()]*\))?)'.format(_IDENT, _STRING), _FLAGS)
#: A part of a selector that every reader understands
_OLD_RE = re.compile(
    r'\s*[>+]\s*|\s+|\*|[.#]?{0}|\[\s*{0}\s*(?:[~|]?=\s*(?:{0}|{1})\s*)?\]'
    r'|:(?:first-(?:child|line|letter)|before|after|link|visited|hover|active|focus|lang\({0}\))'
    .format(_IDENT, _STRING), _FLAGS)
#: Rules that have nothing to do with any others but those of their own kind
_LOOSE_RE = re.compile(r'@font-face|@page|@(?:-[a-z]+-)?keyframes')
_NUMBER_RE = re.compile(r'(-?)(?:\d+(?:\.\d+)?|\.\d+)(?:px|pt|pc|em|ex|cm|mm|in|(%))', _FLAGS)
_COLOR_RE = re.compile(r'#(?:[0-9a-f]{6}|[0-9a-f]{3})(?![0-9a-z])'
                       r'|rgb\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\)', _FLAGS)
#: What can have anything in it
_OPAQUE_RE = re.compile('|'.join((_COMMENT, _STRING, _URL)), _FLAGS)
_NO_COLOR_RE = re.compile(
    r'(?<![^\s,(])#(?!(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})(?![0-9a-z]))[0-9a-z]', _FLAGS)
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
        self.name = name if name.startswith('--') else name.lower()
        self.important = '!' in self.end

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


def _without(rules, gone, rest):
    """Some rules but for those that go. What is in front of one of them stays all the same: a
    comment may belong to more than that."""
    kept, comments = [], ''
    for rule in rules:
        if rule not in gone:
            rule.before, comments = comments + rule.before, ''
            kept.append(rule)
        elif rule.before.strip():
            comments += rule.before.rstrip()
    return kept, comments + rest


def _corrected(css, correct):
    """A stylesheet with what ``correct(rule)`` makes of its rules. It returns whether one stays."""
    def work(rules, rest):
        gone = set()
        for rule in rules:
            if rule.rules:
                rule.rules, rule.rest = work(rule.rules, rule.rest)
                stays = rule.rules
            else:
                stays = correct(rule)
            if not stays:
                gone.add(rule)
        return _without(rules, gone, rest)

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


@lru_cache(maxsize=None)
def _related(one, other):
    """Whether two properties can set the same thing, so that it counts which of them comes last"""
    one, other = [re.sub(r'^-[a-z]+-', '', name) for name in (one, other)]
    if one == other or one.startswith(other + '-') or other.startswith(one + '-'):
        return True
    if _SINGLE_RE.fullmatch(one) and _SINGLE_RE.fullmatch(other):
        return False
    one, other = [_KIN.get(word, word) for word in (one.split('-')[0], other.split('-')[0])]
    return one == other or 'all' in (one, other)


def _outdone(value, later):
    """Whether every reader that understands a value understands the later one as well. So it is if
    they are the same but for a number or a colour."""
    one, other = [_COLOR_RE.sub('#', text).split() for text in (value, later)]
    for word, its in zip(one, other):
        number, same = _NUMBER_RE.fullmatch(word), _NUMBER_RE.fullmatch(its)
        if word != its and not (number and (its == '0' or same and same.groups() == number.groups())):
            return False
    return len(one) == len(other)


def _idle(earlier, later):
    """The one of two entries for the same elements that has no effect in any reader, if any"""
    strong, weak = (earlier, later) if earlier.important > later.important else (later, earlier)
    if strong.name == weak.name:
        idle = _outdone(weak.value, strong.value)
    else:
        idle = (strong.name in _SHORT_FORMS and _SHORT_FORMS[strong.name].fullmatch(strong.value)
                and _SINGLE_RE.fullmatch(weak.name) and _related(weak.name, strong.name))
    return weak if idle else None


def _effective(declarations, corrected, left):
    """Leave out what has no effect in a rule: readers ignore it, or a short form after it sets the
    same once more."""
    kept = []
    for one in declarations:
        if '#' in one.value and one.name[:2] != '--' and _NO_COLOR_RE.search(
                _OPAQUE_RE.sub(' ', one.value)):
            corrected['color-no-invalid-hex'] += 1
        else:
            kept.append(one)
    for short in [d for d in kept if d.name in _SHORT_FORMS]:
        for one in kept[:kept.index(short)]:
            if not _SINGLE_RE.fullmatch(one.name) or not _related(one.name, short.name):
                continue
            idle = _idle(one, short) is one
            (corrected if idle else left)['declaration-block-no-shorthand-property-overrides'] += 1
            if idle:
                kept.remove(one)
    return kept


def _side_by_side(declarations, corrected, left):
    """Put what a rule says about the same property in one place, as a reader takes the last value
    that it understands. What never has an effect goes."""
    kept, todo = declarations[:], declarations[:]
    while todo:
        one = todo.pop()
        later = kept[kept.index(one) + 1:]
        others = [d for d in later if d.name == one.name]
        if not one.name or not others:
            continue
        between = [d for d in later[:later.index(others[0])] if d.name]
        # two that are next to each other are in order, unless they are the same
        idle = next((d for d in (_idle(one, d) for d in others if between
                                 or d.value.strip() == one.value.strip()) if d), None)
        if idle:
            kept.remove(idle)
            if idle is not one:
                todo.append(one)
        elif any(_related(one.name, d.name) for d in between):
            left['declaration-block-no-duplicate-properties'] += 1
            continue
        elif between:
            kept.remove(one)
            kept.insert(kept.index(others[0]), one)
        else:
            continue
        corrected['declaration-block-no-duplicate-properties'] += 1
    return kept


def _settled(declarations, corrected, left):
    """Do both until there is nothing more to do, as each can settle something for the other."""
    before = None
    while before != declarations:
        before, still = declarations, Counter()
        declarations = _side_by_side(_effective(declarations, corrected, still), corrected, still)
    left.update(still)
    return declarations


class _Selector:
    """What counts of a selector if rules change places: its specificity as ``weight``, the ``type``
    of element that it is for, and the ``part`` of that, such as ``before``. ``subject`` is all that
    it says about the element but for a state such as hover, which is what calibre's check compares,
    and ``old`` tells whether every reader understands it."""

    def __init__(self, written):
        self.written, self.old = written.strip(), True
        self.text = self.type = self.part = self.subject = ''
        text, weight = re.sub(_COMMENT, '', written, flags=_FLAGS).strip(), Counter()
        at, last = 0, 'step'
        while at < len(text) or last == 'step':
            found = _SELECTOR_RE.match(text, at)
            group = found and found.lastgroup
            if not found or self.part and group != 'state' or group in (
                    'step', 'type') and (group == 'type') != (last == 'step'):
                raise _Unreadable('a selector')
            at, word, last = found.end(), found.group(), group
            self.old = self.old and bool(_OLD_RE.fullmatch(word))
            if group == 'step':
                word = word.strip() or ' '
                self.type = self.subject = ''
            elif group == 'state' and word.lower().startswith(':not('):
                weight.update(dict(zip(('id', 'kind', 'type'), _Selector(word[5:-1]).weight)))
            elif group == 'state' and '(' in word and (
                    ' of ' in word or not re.match(r':(?:nth-|lang\(|dir\()', word, re.I)):
                raise _Unreadable('a selector')
            elif group == 'state':
                weight['kind'] += 1
            else:
                self.subject += word
                if group == 'type':
                    self.type = word.rpartition('|')[2].strip('*').lower()
                    weight['type'] += bool(self.type)
                elif group == 'part':
                    self.part = word.strip(':').lower()
                    weight['type'] += 1
                else:
                    weight[group] += 1
            self.text += word
        self.weight = weight['id'], weight['kind'], weight['type']


def _selectors(rule):
    """The selectors of a rule, or none if it has some that can't be read"""
    try:
        return [_Selector(text) for text in _split(rule.head, ',')] if not rule.kind else []
    except _Unreadable:
        return []


def _faults(rules):
    """What calibre's check finds about the selectors and the order of some rules"""
    found, lists, before = Counter(), set(), {}
    for selectors in map(_selectors, rules):
        texts = [one.text for one in selectors]
        if texts and frozenset(texts) in lists:
            found['no-duplicate-selectors'] += 1
        else:
            found['no-duplicate-selectors'] += sum(number > 1 for number in Counter(texts).values())
        lists.add(frozenset(texts))
        for one in selectors:
            weights = before.setdefault(one.subject, []) if one.subject else []
            found['no-descending-specificity'] += sum(one.weight < weight for weight in weights)
            weights.append(one.weight)
    return +found


def _list(selectors, head):
    """The head of a rule with some of its selectors, written the way it is"""
    space = re.match(r'\s*', _split(head, ',')[1]).group()
    return (',' + space).join(one.written for one in selectors) + head[len(head.rstrip()):]


def _tidy_lists(rules, rest):
    """Have each selector of a list there once, and the general ones in front."""
    rules = [copy(rule) for rule in rules]
    for rule in rules:
        if _faults([rule]):
            once = {}
            for one in _selectors(rule):
                once.setdefault(one.text, one)
            rule.head = _list(sorted(once.values(), key=lambda one: one.weight), rule.head)
    return rules, rest


class _Place:
    """A rule with what counts for its place among the others"""

    def __init__(self, rule):
        self.rule, self.selectors = rule, _selectors(rule)
        self.names = frozenset(one.text for one in self.selectors)
        self.inner = [_Place(one) for one in rule.rules or ()]
        self.fixed = not (self.selectors or rule.rules is not None or _LOOSE_RE.fullmatch(rule.kind))
        self.sets = {(d.important, d.name, ' '.join(d.value.split())) for d in (
            rule.declarations() if self.selectors else ()) if d.name}


def _clash(one, other):
    """Whether it can make a difference which of two rules comes first"""
    if one.fixed or other.fixed:
        return True
    if one.inner or other.inner:
        return any(_clash(a, b) for a in one.inner or [one] for b in other.inner or [other])
    if not one.selectors or not other.selectors:
        return one.rule.kind == other.rule.kind
    return any(a.weight == b.weight and a.part == b.part and (not a.type or b.type in ('', a.type))
               for a in one.selectors for b in other.selectors) and any(
        a[0] == b[0] and a != b and _related(a[1], b[1]) for a in one.sets for b in other.sets)


def _without_idle(rules, rest):
    """Leave out what has no effect because of another rule for the same elements."""
    same, gone = {}, set()
    for rule in rules:
        names = frozenset(one.text for one in _selectors(rule))
        others = same.setdefault(names, []) if names else []
        for other in others:
            both = other.declarations(), rule.declarations()
            idle = [_idle(a, b) for a in both[0] for b in both[1] if a.name and b.name]
            for one, declarations in zip((other, rule), both):
                kept = [d for d in declarations if d not in idle]
                one.keep(declarations, kept)
                if len(kept) < len(declarations) and not any(d.name for d in kept):
                    gone.add(one)
        others.append(rule)
    return _without(rules, gone, rest)


def _merged(rules, rest):
    """Make one of two rules for the same elements, unless a rule in between counts for both."""
    places, last, gone = [_Place(rule) for rule in rules], {}, set()
    for i, place in enumerate(places):
        j = last.get(place.names)
        if place.selectors:
            last[place.names] = i
        if j is None:
            continue
        between = [one for one in places[j + 1:i] if one.rule not in gone]
        if not any(_clash(one, place) for one in between):
            into = j
        elif not any(_clash(places[j], one) for one in between):
            into = i
        else:
            continue
        first, second = places[j].rule.declarations(), place.rule.declarations()
        if first[-1].name:
            first[-1].end = first[-1].end.rstrip()
        else:
            second[0].lead = first.pop().lead.rstrip() + second[0].lead
        left = Counter()
        kept = _settled(first + second, Counter(), left)
        if not left:
            gone.add(places[i + j - into].rule)
            rule = places[into].rule
            rule.keep(first + second, kept)
            places[into], last[place.names] = _Place(rule), into
    return _without(rules, gone, rest)


class _Order:
    """Some rules, and which of them have to come before each one"""

    def __init__(self, rules):
        self.places = [_Place(rule) for rule in rules]
        self.at = {place: i for i, place in enumerate(self.places)}
        self.known, self.goals = {}, {place: set() for place in self.places}

    def wrong(self):
        """Those that calibre's check wants to change places, as ``(earlier, later)``"""
        before = {}
        for later in self.places:
            for one in later.selectors:
                yield from ((earlier, later) for weight, earlier in before.get(one.subject, ())
                            if one.weight < weight)
            for one in later.selectors:
                if one.subject:
                    before.setdefault(one.subject, []).append((one.weight, later))

    def needs(self, place):
        """What has to come before a rule: what does so now and would make a difference, and what is
        to do so"""
        if place not in self.known:
            self.known[place] = {one for one in self.places[:self.at[place]] if _clash(one, place)}
        return self.known[place] | self.goals[place]

    def waits(self, place, other):
        """Whether a rule has to come after another one, if only because of those in between"""
        todo, seen = [place], set()
        while todo:
            needs = self.needs(todo.pop())
            if other in needs:
                return True
            todo += needs - seen
            seen |= needs
        return False


def _parts(rule):
    """A rule in parts whose selectors all have the same weight. A reader that does not understand one
    of them does without the rule, and then it has to stay in one piece."""
    selectors = _selectors(rule)
    weights = sorted({one.weight for one in selectors})
    if len(weights) < 2 or not all(one.old for one in selectors):
        return [rule]
    parts = [copy(rule) for _weight in weights]
    for part, weight in zip(parts, weights):
        part.head = _list([one for one in selectors if one.weight == weight], rule.head)
    for part in parts[1:]:
        part.before = re.search(r'\s*$', rule.before).group() or '\n'
    return parts


def _sorted(rules, rest):
    """Put the general rules in front of the others. No reader can tell the difference: it takes the
    more specific of two wherever they are, and two that are equally specific stay in their order if
    they set the same."""
    order = _Order(rules)
    for earlier, later in order.wrong():
        order.goals[earlier].add(later)
    rules = []
    for place in order.places:
        parts = _parts(place.rule)
        rules += parts if len(parts) > 1 and order.waits(place, place) else [place.rule]
    order = _Order(rules)
    for earlier, later in order.wrong():
        if not order.waits(later, earlier):
            order.goals[earlier].add(later)

    # Only what a rule needs moves up in front of it. Comments and white space stay where they are.
    done, comments, spaces = {}, '', []
    for place in order.places:
        notes = place.rule.before.rstrip()
        spaces.append(place.rule.before[len(notes):])
        comments += notes
        if place in done:
            continue
        first, todo = not done, [place]
        while todo:
            # all that was in front of this one is done
            needs = order.goals[place] if todo[-1] is place else order.needs(todo[-1])
            needs = needs.difference(done)
            if needs:
                todo += sorted(needs, key=order.at.get, reverse=True)
            else:
                done.setdefault(todo.pop(), '')
        done[next(iter(done)) if first else place], comments = comments, ''
    for (place, notes), space in zip(done.items(), spaces):
        place.rule.before = notes + space
    return [place.rule for place in done], comments + rest


def _arranged(css, corrected, left):
    """A stylesheet with its rules the way calibre's check wants them"""
    def work(rules, rest):
        before = after = _faults(rules)
        if before:
            others = rules, rest
            # part of a list can be for the same elements as another rule
            for step in (_tidy_lists, _without_idle, _merged, _sorted, _merged):
                others = step(*others)
            after = _faults(others[0])
            if after == before or after - before:
                after = before
            else:
                rules, rest = others
        corrected.update(before - after)
        left.update(after)
        for rule in rules:
            if rule.rules:
                rule.rules, rule.rest = work(rule.rules, rule.rest)
        return rules, rest

    try:
        rules, rest = _read(css)
    except _Unreadable:
        return css
    return _write(*work(rules, rest))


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
    corrected, left, before = Counter(), Counter(), None

    def correct(rule):
        if rule.body is None:
            return True
        if not rule.body.strip() and rule.kind in ('', '@media', '@supports', '@font-face', '@page'):
            corrected['block-no-empty'] += 1
            return False
        if rule.kind:
            return True
        declarations = rule.declarations()
        kept = _settled(declarations, corrected, left)
        for declaration in kept:
            _list_fonts(declaration, fonts, corrected, left)
        rule.keep(declarations, kept)
        return any(d.name for d in kept) or not any(d.name for d in declarations)

    # a rule that is in two parts now, or one with another, can have something else to correct
    while css != before:
        before, left = css, Counter()
        css = _arranged(_corrected(css, correct), corrected, left)
    return _marked(css, corrected), +corrected, +left
