#!/usr/bin/env python3
"""Headless tests for the corrections of stylesheets.

    python tests/test_stylesheet.py

Each is a stylesheet and what has to become of it. Whatever is not corrected has to stay as it was,
to the last space.
"""

import os
import random
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'calibre_plugins', 'epub_layout_fix'))

import stylesheet  # noqa: E402

FAILURES = []
CHECKS = [0]


def check(name, got, wanted, why):
    CHECKS[0] += 1
    print(('  PASS  ' if got == wanted else '  FAIL  ') + '%-12s %s' % (name, why))
    if got != wanted:
        FAILURES.append('%s: %s\n      %r\n      %r' % (name, why, got, wanted))


#: Everything that can keep a parser from seeing where a rule ends
ODD = ('\ufeff@charset "utf-8";\r\n<!-- /* } */ @namespace epub "http://www.idpf.org/2007/ops";\r\n'
       '@media screen and (min-width: 1em) { p::after { content: "}" } }\r\n'
       '.a\\{b, a[href$=".x;"] {color:red;;background:url( a\\)b.png )}\r\n'
       'p { content: \'\\\'{\'; filter: progid:Some.Thing(a=\'#80\', b=2); *zoom: 1 }\r\n'
       '@font-face{font-family:A;src:%s}\r\n'
       '@keyframes x { from { top: 0 } to { top: url("data:image/png;base64,AA==") } }\r\n'
       '/* the end */ -->\r\n')


def check_missing_files():
    print('\n=== files that are not there ===')

    def without(css):
        return stylesheet.without_files(css, lambda url: 'gone' in url)

    for before, after, why in (
            ('@font-face { font-family: A; src: url(gone.woff) format("woff"), url(b.ttf) }',
             '@font-face { font-family: A; src: url(b.ttf) }',
             'a font is loaded from the other file'),
            ('@font-face { src: url( "b.ttf" ), local(X), url(\'gone.ttf\') ; font-family: A }',
             '@font-face { src: url( "b.ttf" ), local(X) ; font-family: A }',
             'also if that is the first'),
            ('@font-face { src: url(gone.eot); src: url(gone.eot?#iefix) format("eot"), url(b.ttf) }',
             '@font-face { src: url(b.ttf) }', 'or in another list'),
            ('p { margin: 0 }\n@font-face { font-family: A; src: url(gone.ttf) }\na { margin: 0 }',
             'p { margin: 0 }\na { margin: 0 }', 'without any, there is no font'),
            ('/* fonts */\n@font-face { src: url(gone.ttf) }\n/* text */\np { margin: 0 }',
             '/* fonts */\n/* text */\np { margin: 0 }', 'but the comment stays'),
            ('@import url("gone.css") print; @import "gone.css";\np { margin: 0 }',
             '\np { margin: 0 }', 'nothing is imported'),
            ('\ufeff<!-- @import "gone.css"; p { margin: 0 } -->', '\ufeff<!-- p { margin: 0 } -->',
             'and what a stylesheet begins with stays'),
            ('p { background-image: url(gone.png); color: red } a { background: url(gone.png) }',
             'p { color: red }', 'a declaration goes, and a rule with its last one'),
            ('p { color: red; background: #fff URL(gone.png) no-repeat !important }',
             'p { color: red; background: #fff no-repeat !important }',
             'one with other values stays'),
            ('p { background: url(gone.png), url(b.png) !important }',
             'p { background: url(b.png) !important }', 'and so do the other pictures'),
            ('@media print { p { background: url(gone.png) } a { top: 0 } }',
             '@media print { a { top: 0 } }', 'inside of a block, too'),
            ('@media print { p { background: url(gone.png) } } a { top: 0 }', ' a { top: 0 }',
             'and the block goes with its last rule'),
            ('p { background: url(g\\6f ne.png) } a { top: 0 }', ' a { top: 0 }',
             'however it is written'),
            (ODD % 'url(gone.ttf),url(b.ttf)', ODD % 'url(b.ttf)', 'and nothing else changes')):
        check('missing', without(before), after, why)
    for css, why in ((ODD % 'url(b.ttf)', 'if none is missing'),
                     ('p { background: url(gone.png)', 'if a rule has no end'),
                     ('p { background: url(gone.png) }}', 'or two'),
                     ('p { background: url(gone.png) }; a { top: 0 }', 'or something that is none'),
                     ('p { background: url(gone.png); content: " }', 'if a text has none'),
                     ('p { background: url(gone.png) } \ufeffa { top: 0 }',
                      'if it is made of two files'),
                     ('p { background: url(gone.png); a { top: 0 } }',
                      'if there are rules in a rule'),
                     ('/* url(gone.png) */ p { content: "url(gone.png)" }',
                      'if it only looks like one')):
        check('missing', without(css), css, 'a stylesheet stays as it is ' + why)
    for css, why in (('p { top: 0; %s}' % ('/* left: 0; */ ' * 24), 'a lot of comments in a row'),
                     ('p { top: 0 } %sx' % ('/* a */ ' * 24), 'also with something behind them'),
                     ('p { content: "%s }' % ('\\201C ' * 9), 'escapes in a text without an end')):
        start = time.perf_counter()
        without(css)
        check('missing', time.perf_counter() - start < 1, True, 'it does not take long: ' + why)


#: The names calibre's check of stylesheets has for what it finds
FALLBACK, TWICE = 'font-family-no-missing-generic-family-keyword', 'font-family-no-duplicate-names'
UNKNOWN = 'property-no-unknown'
DOUBLED = 'declaration-block-no-duplicate-properties'
OVERRIDDEN = 'declaration-block-no-shorthand-property-overrides'
COLOR, EMPTY = 'color-no-invalid-hex', 'block-no-empty'
SAME, ORDER = 'no-duplicate-selectors', 'no-descending-specificity'

#: What the fonts of the book are like
FONTS = {'a': 'serif', 'b': 'sans-serif', 'old type': 'monospace', 'c italic': 'serif'}


def check_fonts():
    print('\n=== lists of fonts ===')
    for before, after, corrected, why in (
            ('p { font-family: A }', 'p { font-family: A, serif }', {FALLBACK: 1},
             'one gets a fallback'),
            ("p { font-family: X, 'b' , A !important; top: 0 }",
             "p { font-family: X, 'b' , A, sans-serif !important; top: 0 }", {FALLBACK: 1},
             'that is like the first font which is in the book'),
            ('p { font: italic 700 1.2em/1.4 Old  Type } a { font:small-caps large"A" }',
             'p { font: italic 700 1.2em/1.4 Old  Type, monospace }'
             ' a { font:small-caps large"A", serif }', {FALLBACK: 2}, 'also in the short form'),
            ('p { font-family: /* or B */ \\41 , "serif" }',
             'p { font-family: /* or B */ \\41 , "serif", serif }', {FALLBACK: 1},
             'however it is written'),
            ('@media print { p { font-family: A } }', '@media print { p { font-family: A, serif } }',
             {FALLBACK: 1}, 'inside of a block, too'),
            ('p { font-family: A, "Times", a, Times, serif, Serif }',
             'p { font-family: A, "Times", serif }', {TWICE: 3}, 'each font is there once'),
            ('p { font: 1em B, b }', 'p { font: 1em B, sans-serif }', {FALLBACK: 1, TWICE: 1},
             'or both'),
            # calibre takes the end of such a name for a style, and overlooks the font behind it
            ('p { font-family: C  Italic }', 'p { font-family: "C Italic", serif }', {FALLBACK: 1},
             'a name that ends like a style is in quotes'),
            ('p { font: 1em X, Y Bold , serif }', 'p { font: 1em X, "Y Bold" , serif }',
             {FALLBACK: 1}, 'also if the list has a fallback')):
        check('fonts', stylesheet.tidied(before, FONTS), (after, corrected, {}), why)
    for css in ('p { font-family: A, serif } a { font: 1em A, Monospace } b { font: 1em inherit }',
                'p { font: caption } a { font: inherit } b { font: 1em } i { font-family: }',
                'p { font-family: var(--a) } a { font-family: A,, B } b { font-size: A }',
                'p { font-family: "C Italic", Y Bold, C, serif } a { font-family: Y 2 Bold, serif }',
                '@font-face { font-family: A; src: url(a.ttf) }', ODD % 'url(b.ttf)'):
        check('fonts', stylesheet.tidied(css, FONTS), (css, {}, {}),
              'nothing to correct: %.30r' % css)
    css = 'p { font-family: X, "Y (b)" } a { font: 1em X } b { font-family: X, x }'
    check('fonts', stylesheet.tidied(css, FONTS),
          (css.replace('X, x', 'X'), {TWICE: 1}, {FALLBACK: 3}),
          'left: what the book has no font for')


def check_intended():
    print('\n=== what is there for certain readers ===')
    comment = '/* stylelint-disable property-no-unknown */'
    for before, after, number, why in (
            ('h1 {\n  top: 0;\n  adobe-hyphenate: none;\n}\nh2 { ADOBE-text-layout: x }',
             'h1 {\n  top: 0;\n  %s\n  adobe-hyphenate: none;\n}\nh2 { ADOBE-text-layout: x }', 2,
             'a comment says that it is intended, and one is enough'),
            ('a{oeb-column-number:1}', 'a{%soeb-column-number:1}', 1, 'also where there is no space'),
            ('@media print { p { text-wrap-mode: wrap; text-wrap-style: balance } }',
             '@media print { p { %s text-wrap-mode: wrap; text-wrap-style: balance } }', 2,
             'also for what is too new for the check')):
        after %= comment
        check('intended', stylesheet.tidied(before, {}), (after, {UNKNOWN: number}, {}), why)
        check('intended', stylesheet.tidied(after, {}), (after, {}, {}),
              'and that is all there is to do')
    css = 'p { colour: red; -webkit-hyphens: none; text-wrap: balance }'
    check('intended', stylesheet.tidied(css, {}), (css, {}, {}), 'a mistake is not intended')


def check_effect():
    print('\n=== what has no effect in a rule ===')
    for before, after, corrected, why in (
            ('p { top: 1px; color: red; top: 1px }', 'p { color: red; top: 1px }', {DOUBLED: 1},
             'an entry that is there twice is there once'),
            ('p { color: red !important; top: 0; color: red }', 'p { color: red !important; top: 0 }',
             {DOUBLED: 1}, 'and it is the one that counts'),
            ('p { margin: -1em 2%; color: #fff; top: 0; color: rgb(0, 9, 99); margin: -.5em 0 }',
             'p { top: 0; color: rgb(0, 9, 99); margin: -.5em 0 }', {DOUBLED: 2},
             'the first of two values goes if they only differ in a number or a colour'),
            ('p { width: 1em; top: 0; width: 5% } a { width: 0; top: 0; width: 1em }',
             'p { top: 0; width: 1em; width: 5% } a { top: 0; width: 0; width: 1em }', {DOUBLED: 2},
             'but not if they are of another kind'),
            ('sup {\n  vertical-align: super;\n  font-size: .6em;\n  vertical-align: 35%;\n}',
             'sup {\n  font-size: .6em;\n  vertical-align: super;\n  vertical-align: 35%;\n}',
             {DOUBLED: 1}, 'a reader may not know the second value, so the first stays beside it'),
            ('p { font-style: normal; font-size: 1em; line-height: 1; font-style: italic; top: 0;'
             ' font-style: oblique }',
             'p { font-size: 1em; line-height: 1; top: 0; font-style: normal; font-style: italic;'
             ' font-style: oblique }', {DOUBLED: 2}, 'also if there are three'),
            ('p { font-size: 1em; color: red; font: inherit }', 'p { color: red; font: inherit }',
             {OVERRIDDEN: 1}, 'what the short form sets again goes'),
            ('p { font-weight: 700; line-height: 1; font: bold 160%/75% A B, serif; line-height: 2 }',
             'p { font: bold 160%/75% A B, serif; line-height: 2 }', {OVERRIDDEN: 2},
             'but not what comes after it'),
            ('p { margin-top: 1em; margin: 0 auto !important; padding-left: 1em; padding: 1px 2% }',
             'p { margin: 0 auto !important; padding: 1px 2% }', {OVERRIDDEN: 2}, 'whatever that is'),
            ('p { color: #fffff; top: 0 } a { border: 1px solid #12 } b { top: 0 }',
             'p { top: 0 } b { top: 0 }', {COLOR: 2}, 'a colour that is none goes with its entry'),
            ('p { } @media print {\n}\n/* links */ a { }\nb { top: 0 }',
             '\n/* links */\nb { top: 0 }', {EMPTY: 3}, 'and an empty rule does, but no comment')):
        check('effect', stylesheet.tidied(before, {}), (after, corrected, {}), why)
    for css, left, why in (
            ('p { width: 1em; width: 1rem; color: #fff; '
             'background: url(#a) #1234 #123456 #12345678 }', {}, 'nothing to correct'),
            ('p { /* nothing yet */ } @layer a { }', {}, 'nor here'),
            ('p { background: url(a.png); background-color: red; background: none }', {DOUBLED: 1},
             'something in between counts as well'),
            ('p { margin-top: 1em; margin: 0 calc(1em + 2px) } '
             'a { font-size: 2em; font: 1rem A, serif }',
             {OVERRIDDEN: 2}, 'not every reader knows the value of the short form'),
            ('p { font-size: 1em !important; font: inherit }', {OVERRIDDEN: 1},
             'the short form does not count'),
            ('p { --A: 1px; top: 0; --a: 2px; --b: #12 }', {},
             'the names of variables are their own')):
        check('effect', stylesheet.tidied(css, {}), (css, {}, left), 'a rule stays as it is: ' + why)
    for one, others in (
            ('break-before', '-webkit-column-break-before page-break-before'),
            ('-epub-hyphens', 'adobe-hyphenate'), ('columns', 'oeb-column-number column-width'),
            ('gap', 'row-gap grid-column-gap'), ('place-items', 'align-items justify-items'),
            ('inset', 'top left'), ('overflow-wrap', 'word-wrap'), ('inline-size', 'width height'),
            ('min-width', 'min-block-size'), ('vertical-align', 'baseline-shift'),
            ('white-space', 'text-wrap'), ('border', 'border-left-color'),
            ('-webkit-margin-start', 'margin-left')):
        for other in others.split():
            css = 'p { /* stylelint-disable */ %s: a; %s: b; %s: c }'
            check('effect', stylesheet.tidied(css % (one, other, one), {}),
                  (css % (one, other, one), {}, {DOUBLED: 1}),
                  '%s can set the same as %s' % (other, one))
    for names in ('top left', 'width height', 'max-width max-height', 'margin-top margin-left',
                  'float clear'):
        one, other = names.split()
        check('effect', stylesheet.tidied('p { %s: a; %s: b; %s: c }' % (one, other, one), {}),
              ('p { %s: b; %s: a; %s: c }' % (other, one, one), {DOUBLED: 1}, {}),
              '%s does not set %s' % (other, one))
    css = 'p { top: 0; margin-top: 1em; margin-top: 1em; margin: 2vw }'
    check('effect', stylesheet.tidied(css, {}),
          ('p { top: 0; margin-top: 1em; margin: 2vw }', {DOUBLED: 1}, {OVERRIDDEN: 1}),
          'only what is still there is left')
    check('effect', stylesheet.tidied('p { font: 1rem A, serif; font-size: 2em; font: inherit }', {}),
          ('p { font: 1rem A, serif; font: inherit }', {OVERRIDDEN: 1}, {}), 'and nothing else')


def check_doubles():
    print('\n=== two rules for the same ===')
    for before, after, number, why in (
            ('p { top: 0 }\nh1 { top: 0 }\np { color: red; left: 0 }\n',
             'p { top: 0; color: red; left: 0 }\nh1 { top: 0 }\n', 1, 'they become one'),
            ('.a,\n.b > i { top: 0 } .b>i, .a { color: red !important }',
             '.a,\n.b > i { top: 0; color: red !important }', 1, 'however they are written'),
            ('.a { top: 1px } .b { top: 2px; left: 0 } .a { top: 3px; left: 1px } .a { left: 2px }',
             ' .b { top: 2px; left: 0 } .a { top: 3px; left: 2px }', 2,
             'what a later one sets again goes'),
            ('.a { color: red } .b { top: 1px } .a { top: 2em }',
             ' .b { top: 1px } .a { color: red; top: 2em }', 1,
             'one of them goes to the other, but not past a rule that counts'),
            ('i p { top: 0 } b p { top: 0; left: 0 } u p { top: 2% !important; left: 2% !important }'
             ' p::before { top: 1px; left: 1px } i h1 { top: 1px; left: 1px } i p { left: 0 }',
             'i p { top: 0; left: 0 } b p { top: 0; left: 0 } u p { top: 2% !important; left: 2% '
             '!important } p::before { top: 1px; left: 1px } i h1 { top: 1px; left: 1px }', 1,
             'one that says the same does not count, nor one of another importance, part or kind'),
            ('.b { left: 9px } .a { top: 0 } .b { width: 1px } i { top: 0 } .a { width: 2px }',
             '.b { left: 9px; width: 1px } .a { top: 0; width: 2px } i { top: 0 }', 2,
             'nor does one that has become one with another'),
            ('.a { top: 2px } .b { left: 0 } .a { top: 1px }', ' .b { left: 0 } .a { top: 1px }', 1,
             'one that has nothing left to say goes'),
            ('.a { top: 0 !important } .b { left: 0 } .a { top: 1px }',
             '.a { top: 0 !important } .b { left: 0 }', 1, 'whichever that is'),
            ('/* 1 */ a { top: 0 } i { top: 0; /* 2 */ } /* 3 */ a { left: 0 } i { /* 4 */ left: 0 }',
             '/* 1 */ a { top: 0; left: 0 } i { top: 0; /* 2 */ /* 4 */ left: 0 } /* 3 */', 2,
             'comments stay where they are'),
            ('i, b, i { top: 0 } @media print { i, b { top: 0 } b, i { left: 0 } }',
             'i, b { top: 0 } @media print { i, b { top: 0; left: 0 } }', 2,
             'also in a list, and a block has rules of its own')):
        check('doubles', stylesheet.tidied(before, {}), (after, {SAME: number}, {}), why)
    for css, left, why in (
            ('p { top: 0 } P { top: 0 } p::after { top: 0 } p, { top: 0 } p p { top: 0 }', {},
             'nothing to correct'),
            ('.a { top: 0 } .b { top: 1em; width: 1em } .a { width: 2px }', {SAME: 1},
             'a rule in between counts for both'),
            ('.a { top: 0 } @media tv { .b { top: 1px } } .a { top: 1em } @layer; .a { top: 2vw }',
             {SAME: 2}, 'and so does what is in a block, or cannot be told'),
            ('.a { background: none } .a { background-color: red; background: url(a.png) }',
             {SAME: 1}, 'one rule would have an error as well')):
        check('doubles', stylesheet.tidied(css, {}), (css, {}, left), 'both stay: ' + why)
    css = '.b { top: 0 } .a { left: 0 } .b { left: 1px } .a { top: 1px }'
    check('doubles', stylesheet.tidied(css, {}),
          (' .a { left: 0 } .b { top: 0; left: 1px } .a { top: 1px }', {SAME: 1}, {SAME: 1}),
          'what one rule says now counts for the next two')


def check_order():
    print('\n=== the order of the rules ===')
    for before, after, corrected, why in (
            ('.a p { top: 0 }\nh1 { top: 0 }\np { top: 1px }\n',
             'p { top: 1px }\n.a p { top: 0 }\nh1 { top: 0 }\n', {ORDER: 1},
             'a rule comes before a more specific one'),
            ('.a p { left: 0 } i { top: 0 } * { top: 1px } p { top: 2px } b { top: 3px }',
             'p { top: 2px } .a p { left: 0 } i { top: 0 } * { top: 1px } b { top: 3px }',
             {ORDER: 1}, 'and nothing else moves'),
            ('.a p { left: 0 } div i * { top: 1px } .x { top: 0 } div p { top: 2px }',
             'div i * { top: 1px } div p { top: 2px } .a p { left: 0 } .x { top: 0 }', {ORDER: 1},
             'but for what has to stay in front of it'),
            ('.a u, .a u:hover { color: red }\n.b u, .b u:hover { color: blue }',
             '.a u { color: red }\n.b u { color: blue }\n.a u:hover { color: red }\n'
             '.b u:hover { color: blue }', {ORDER: 1}, 'a list is split if that is the only way'),
            ('a:hover, a { top: 0 } i, b, i { top: 0 }', 'a, a:hover { top: 0 } i, b { top: 0 }',
             {ORDER: 1, SAME: 1}, 'a list has an order, too'),
            ('.x .b { left: 0 } i.c { top: 0 } i.a { width: 1em } i.a { top: 1px } '
             '.b, i.a { width: 0 }',
             'i.c { top: 0 } i.a { width: 1em; top: 1px } .b, i.a { width: 0 } .x .b { left: 0 }',
             {ORDER: 1, SAME: 1}, 'two rules for the same become one before they are apart'),
            ('p { top: 0 } @media print { .a p { top: 0 } p { top: 0 } i { top: 0 } i { left: 0 } }',
             'p { top: 0 } @media print { p { top: 0 } .a p { top: 0 } i { top: 0; left: 0 } }',
             {ORDER: 1, SAME: 1}, 'and so does a block'),
            ('\ufeff/* My book */\n.a p { top: 0 }\n\n/* All */\np { top: 1px }\ni { top: 0 }',
             '\ufeff/* My book */\np { top: 1px }\n.a p { top: 0 }\n\n/* All */\ni { top: 0 }',
             {ORDER: 1}, 'comments stay where they are')):
        check('order', stylesheet.tidied(before, {}), (after, corrected, {}), why)
    for css, left, why in (
            ('p { top: 0 } .a p { top: 1px } h1.a p { top: 0 } p::after { top: 0 }', {},
             'nothing to correct'),
            ('.a p { top: 0 } @media print { p { top: 1px } .b p { top: 1px } } p { top: 2px }',
             {ORDER: 1}, 'a block in between counts for both'),
            ('.a u, .a u:last-child { top: 0 } .b u, .b u:last-child { top: 1px }', {ORDER: 1},
             'half of a list would count where the whole does not'),
            ('.a p { top: 0 } p, .a > { top: 1px } p, .a* { top: 1px } p, .a::before i { top: 1px }',
             {}, 'and no reader understands these'),
            ('.a p { top: 0 } p:is(.b) { top: 0 } p { top: 1px }', {ORDER: 1},
             'nobody knows how specific that is')):
        check('order', stylesheet.tidied(css, {}), (css, {}, left), 'the order stays: ' + why)
    start = time.perf_counter()
    stylesheet.tidied('.%s::x { top: 0 } p { top: 0 } p { left: 0 }' % ('a' * 24), {})
    check('order', time.perf_counter() - start < 1, True, 'a long name does not take long')


#: The selectors of the made up stylesheets: how specific each is, and which elements it means. An
#: old reader does not know the last two, and does without a rule that has one of them.
SELECTORS = {
    '*': ((0, 0, 0), lambda e: True), 'p': ((0, 0, 1), lambda e: e['p']),
    'h1': ((0, 0, 1), lambda e: not e['p']), 'div p': ((0, 0, 2), lambda e: e['p'] and e['div']),
    'i + p': ((0, 0, 2), lambda e: e['p'] and e['after']), '.a': ((0, 1, 0), lambda e: e['a']),
    '.b': ((0, 1, 0), lambda e: e['b']), 'p.a': ((0, 1, 1), lambda e: e['p'] and e['a']),
    '.x p': ((0, 1, 1), lambda e: e['p'] and e['x']), '#c': ((1, 0, 0), lambda e: e['id']),
    'div .a': ((0, 1, 1), lambda e: e['div'] and e['a']),
    '.x .b': ((0, 2, 0), lambda e: e['x'] and e['b']),
    'p:hover': ((0, 1, 1), lambda e: e['p'] and e['hover']),
    'p:last-of-type': ((0, 1, 1), lambda e: e['p'] and e['last']),
    '.a:not(.b)': ((0, 2, 0), lambda e: e['a'] and not e['b'])}
NEW = tuple(SELECTORS)[-2:]
#: What it sets, and to what. An old reader does not know the last value of each.
VALUES = {
    'margin': ('0', '1em 2px', 'inherit', '2vw'), 'margin-top': ('0', '1em', '-2em', '5%', '2vw'),
    'margin-left': ('0', '3px', 'calc(1em + 1px)'), 'line-height': ('1', '2em', '3', '1rem'),
    'font': ('inherit', 'bold 1em/2 A, serif', '1rem A, serif'),
    'font-size': ('1em', '2em', 'small', '1rem'),
    'color': ('red', '#fff', 'rgb(1, 2, 3)', 'hsl(0, 0%, 0%)')}
PARTS = {'margin': ('margin-top', 'margin-left'), 'font': ('font-size', 'line-height')}


def made_up(rnd):
    """A stylesheet in which a lot is there twice and in a strange order"""
    def rule():
        selectors = rnd.sample(list(SELECTORS), rnd.choice((1, 1, 1, 2, 3)))
        entries = [
            name + ': ' + rnd.choice(VALUES[name]) + rnd.choice(('', '', '', '', ' !important'))
            for name in rnd.choices(list(VALUES), k=rnd.randint(1, 4))]
        return '%s { %s }' % (', '.join(selectors), '; '.join(entries))
    return '\n'.join('@media print {\n%s\n}' % '\n'.join(rule() for _ in range(rnd.randint(1, 3)))
                     if rnd.random() < .1 else rule() for _ in range(rnd.randint(2, 9)))


def shown(css, element, old, media):
    """What a reader makes of an element: ``{property: value}``"""
    found = {}
    if media:
        css = re.sub(r'@media print \{((?:[^{}]*\{[^{}]*\})*)\s*\}', r'\1', css)
    else:
        css = re.sub(r'@media print \{(?:[^{}]*\{[^{}]*\})*\s*\}', '', css)
    for place, (head, body) in enumerate(re.findall(r'([^{}]+)\{([^{}]*)\}', css)):
        selectors = [one.strip() for one in head.split(',')]
        meant = [SELECTORS[one][0] for one in selectors if SELECTORS[one][1](element)]
        if not meant or old and set(selectors).intersection(NEW):
            continue
        for entry in filter(str.strip, body.split(';')):
            name, value = [part.strip() for part in entry.split(':')]
            value, important, _rest = value.partition(' !important')
            if old and value == VALUES[name][-1]:
                continue
            for part in PARTS.get(name, (name,)):
                rank = (bool(important), max(meant), place)
                if rank >= found.get(part, ((), None))[0]:
                    found[part] = (rank, value if part == name else name + ' ' + value)
    return {name: value for name, (_rank, value) in found.items()}


def heads(css):
    """The selectors of each rule, for every block of rules on its own"""
    blocks = re.findall(r'@media print \{((?:[^{}]*\{[^{}]*\})*)', css)
    return [[[one.strip() for one in head.split(',')] for head in re.findall(r'([^{}]+)\{', block)]
            for block in blocks + [re.sub(r'@media print \{(?:[^{}]*\{[^{}]*\})*\s*\}', '', css)]]


def doubles(css):
    """How many rules are for the same as one before them"""
    return sum(len(rules) - len(set(map(frozenset, rules))) for rules in heads(css))


def descending(css):
    """How often a selector is behind a more specific one for the same elements"""
    number = 0
    for rules in heads(css):
        before = []
        for one in sum(rules, []):
            last = re.sub(r':[-\w]+(\([^)]*\))?', '', one.split()[-1])
            number += sum(last == its and SELECTORS[one][0] < SELECTORS[other][0]
                          for its, other in before)
            before.append((last, one))
    return number


def check_made_up():
    """The most important thing about all of this: no reader shows anything else."""
    print('\n=== what a page looks like ===')
    rnd, sheets = random.Random(1), 500
    wrong, again, missed, worse, before, after = [], [], [], [], 0, 0
    for _ in range(sheets):
        css = made_up(rnd)
        new, _corrected, left = stylesheet.tidied(css, {})
        for _element in range(8):
            element = {name: rnd.random() < .6
                       for name in ('p', 'a', 'b', 'x', 'div', 'after', 'hover', 'last', 'id')}
            for old, media in ((False, False), (False, True), (True, False), (True, True)):
                if shown(css, element, old, media) != shown(new, element, old, media):
                    wrong.append((css, new, element, old, media))
        if stylesheet.tidied(new, {}) != (new, {}, left):
            again.append(css)
        if (doubles(new), descending(new)) != (left.get(SAME, 0), left.get(ORDER, 0)):
            missed.append((css, new, left))
        if doubles(new) > doubles(css) or descending(new) > descending(css):
            worse.append((css, new))
        before += doubles(css) + descending(css)
        after += doubles(new) + descending(new)
    check('made up', wrong[:1], [], '%d stylesheets, and every element looks as it did: %d do not'
          % (sheets, len(wrong)))
    check('made up', again[:1], [], 'another run has nothing to do')
    check('made up', missed[:1], [], 'it is said what is left')
    check('made up', worse[:1], [], 'which is never more than before')
    check('made up', after < before / 3, True, 'less than a third: %d of %d' % (after, before))


def main():
    check_missing_files()
    check_fonts()
    check_intended()
    check_effect()
    check_doubles()
    check_order()
    check_made_up()
    print('\n%d checks, %d failures' % (CHECKS[0], len(FAILURES)))
    for f in FAILURES:
        print('   !!', f)
    return 1 if FAILURES else 0


if __name__ == '__main__':
    sys.exit(main())
