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
DOUBLED = 'declaration-block-no-duplicate-properties'
OVERRIDDEN = 'declaration-block-no-shorthand-property-overrides'
COLOR, EMPTY = 'color-no-invalid-hex', 'block-no-empty'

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


def main():
    check_missing_files()
    check_fonts()
    check_intended()
    check_effect()
    print('\n%d checks, %d failures' % (CHECKS[0], len(FAILURES)))
    for f in FAILURES:
        print('   !!', f)
    return 1 if FAILURES else 0


if __name__ == '__main__':
    sys.exit(main())
