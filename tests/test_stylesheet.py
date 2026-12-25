#!/usr/bin/env python3
"""Headless tests for the corrections of stylesheets.

    python tests/test_stylesheet.py

Each is a stylesheet and what has to become of it. Whatever is not corrected has to stay as it was,
to the last space.
"""

import os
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


def main():
    check_missing_files()
    check_fonts()
    check_intended()
    print('\n%d checks, %d failures' % (CHECKS[0], len(FAILURES)))
    for f in FAILURES:
        print('   !!', f)
    return 1 if FAILURES else 0


if __name__ == '__main__':
    sys.exit(main())
