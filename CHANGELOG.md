# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- **Dark letterbox bands off now means off.** It stopped the plugin painting a band but left one
  the book already carried, so books put through the PowerShell script this was ported from - which
  writes `svg { background-color: #000000 }` into the cover page - still showed black bands with the
  setting switched off. The block now states `background-color: transparent !important` when the
  setting is off, which also overrides a background the publisher chose.
- Two runs queued over the same book before either finished - a double-clicked button, or a manual
  run racing the import listener - left `ORIGINAL_EPUB` holding the first run's output instead of
  the real original, so *Restore original* restored an already-processed book.
- The report's CSV export wrote book text straight out, so a title beginning `=`, `+`, `-` or `@`
  became a formula when the file was opened in a spreadsheet.
- **A dead footnote link could delete the text around it.** Any dead link with an `epub:type` was
  taken for a landmark, and everything from the previous `<li` to the next `</li>` went with it,
  whole paragraphs included. Only entries of the landmarks list are removed now, and only if no
  working link is inside them; every other dead link leaves its text behind.
- **A page of text could be painted black.** In a book that did not declare its cover the way the
  plugin expected, any page called `titlepage.xhtml` was taken for it, and a declared cover page got
  the dark background even with text on it. A page with visible text is no longer treated as the
  cover, whatever it is called.
- The cover is also found when the guide lists `href` before `type`, and in EPUB 3 books that name
  it only in their landmarks.
- **Rebuilt image pages lost what was on them besides the image.** A link around the image, an image
  map, a video and the page size of fixed-layout books were gone afterwards. Such pages, the cover
  included, are left as they are now and listed in the report as `interactive` or `fixed-layout`.
- **Umlauts and accents were destroyed in pages that are not written in UTF-8.** Every such character
  became a replacement character when a page was changed, in ISO-8859-1 as in Windows-1252 or UTF-16.
  Pages are read in the encoding they declare and saved in the same one. A file that is not in the
  encoding it declares is converted to UTF-8 before anything else, since calibre's upgrade to EPUB 3
  and its polish lose these characters too. What they are follows from the language of the book.
- An `&` or `<` that is not written as `&amp;` or `&lt;` disappeared from the contents (`toc.ncx`) and
  the package file as soon as calibre saved them: a chapter "Black & white" became "Black white".
- **Files with an umlaut or accent in their name could get lost.** Not every tool sets the zip flag
  that says a name is in UTF-8, and such files came out renamed, `Einf├╝hrung.xhtml` for
  `Einführung.xhtml`, with nothing in the book pointing at them any more. The names are read as
  the UTF-8 they are, and the flag is set.
- Rebuilt pages keep their own language and title. They all claimed to be English, so a screen
  reader read the image description of a German book in an English voice, and had the file name for
  a title.
- A picture that the book marks as decoration, with an empty description, stays one on a rebuilt
  page. Screen readers announced it as a picture without a name, and *Check book* reported a missing
  description that was not missing before.
- Links into a rebuilt page that used the older `<a name>` instead of an `id` led nowhere.
- With *Also fix captioned pages* on, text in the same box as the image was dropped if there was
  text outside that box as well, and the ids of a caption appeared on the page twice. The caption is
  now everything on the page but the image. A page with text that the book hides, such as a heading
  for the table of contents, is left as it is: that text became visible. And a caption in Hebrew or
  Arabic keeps the direction the page gives it.
- A dead link that became plain text lost its `id`, so every working link to that spot broke. It
  keeps its `id` or `name` now, along with its class, language and style.
- Removing the only entry of the landmarks list left an empty `<ol>` behind, which is not valid in
  a navigation document. The list goes with its last entry now.
- A stretched SVG page with `preserveAspectRatio='none'` in single quotes was listed as repaired in
  the report but left as it was.
- Decorative SVG in text pages, such as a line drawn across the column, shrank to its original
  proportions, or was reported as an SVG that could not be repaired. Only an SVG holding a picture
  is examined now.
- Working links were removed as dead when the file name contained `&`, which a link has to spell
  `&amp;`, or when link and file name differed only in case or in how an accent is composed. Links
  are now decoded before the file is looked up, and such a difference no longer counts as missing.
  Neither do spaces around the link, or a path that climbs above the root of the book, which every
  browser resolves.
- A rebuilt page with `&` in its file name was not marked with `properties="svg"` in the manifest,
  which makes an EPUB 3 invalid.
- A package file written in an unusual but valid way, with single quotes or with a prefix as in
  `<opf:item>`, was misread: an EPUB 3 was taken for an EPUB 2, and its cover could be missed. And if
  the package file is not in the folder of the pages or above it, rebuilt ones were not marked in it.
- Image pages and covers that contain `&nbsp;`, or any other character written by its HTML name, were
  listed as `unparsable` and left as they were. They are repaired like any other page now. On a page
  of text with a dead link, such a name even made the plugin give up the whole book.
- **One fault made the plugin give up the whole book**, and every repair with it. An image with `&` or
  `'` in its name was enough, or something that was wrong with the book before: no `mimetype` entry,
  a link to an image it does not have, a page that is not well-formed. Only damage done by the run
  itself keeps a book from being saved now.
- **A book the plugin gave up on was reported as if there had been nothing to do.** When a repaired
  copy does not pass the check at the end, the book stays as it was, but neither the summary nor the
  exit code of the command line said so. It is listed as failed now, with what was wrong, and its
  repairs are no longer counted as done.
- A polish, EPUB 3 upgrade or beautify that failed was never mentioned, so the book looked as if it
  had been done. The summary and the command line name the stage and the reason now.
- Cancelling one book in calibre's job list lost the summary of the whole batch if the book was still
  waiting, and listed it as failed if it was being processed. It is counted as cancelled now, in the
  report as well.
- A job that was cancelled while it ran went on to the end in the background, and the other books
  waited for it. It stops before the next stage now, and a conversion stops halfway.
- The files made for a job stayed on the disk until calibre was closed: the copy of the source format
  and the metadata for every conversion, and all files of a job that failed or was cancelled. They
  are removed as soon as the job is over.
- Every book that was polished, upgraded to EPUB 3 or beautified left a complete unpacked copy in the
  temporary folder until calibre was closed. With polish on, the default, that was every book. Each
  stage removes its copy now.
- The first rule of a stylesheet was ignored if an `@charset`, `@import` or `@namespace` line came
  before it. If that was the rule that makes an image small, the image was blown up to a full page.
- Rules in an `@media` block were applied even if the block was not meant for a reader, but for print,
  Kindle or the small screen of a phone. Some books show a small image as wide as the page on phones
  that way, and it was taken for a full-page image everywhere.
- CSS rules with a `>` in the selector, such as `div > img`, were ignored, along with the size they set.
- An image with `!important` in its `style` attribute was never taken for a full-page image, however
  wide it was. And a `style` attribute won over a stylesheet rule that says `!important`, which has
  to be the other way round.
- A mistyped width in the CSS, such as `1..5%`, made the whole book fail. A value that is not a size
  is skipped now, as a browser does it, and the one before it counts.
- **Small images were blown up to a full page** if their size came from anything but a width in per
  cent or pixels. A chapter ornament in a box 5em wide was taken for a full-page image, and so was
  one that is small because of `max-width`, a height, wide margins around it, or its `width` and
  `height` attributes. All of these count now, and an image that is hidden stays hidden.
- A full-page image inside a `<span>` was passed over if the CSS gives the `<span>` a width, which has
  no effect on such an element.
- CSS rules that start at the `html` element, such as `html body img`, were ignored as well, and so
  was a width set on that element.
- CSS the plugin cannot follow, such as `p:first-child`, `h1 + p` or `calc()`, was treated as if it
  was not there. Where it decides whether an image counts as full-page, the page is left alone now
  and listed in the report as `unreadable-css`.
- Some JPEG files were listed as `unreadable-image`, and their page or cover left as it was: those with
  a padding byte in front of the part that holds the size, which the format allows.
- The size of an SVG file was taken from the first width in it, even that of a line, and a mistyped
  `viewBox` made the whole book fail. What counts now is the `width` and `height` of the drawing
  itself, in any unit, and its `viewBox` where these are missing. An icon drawn on a large canvas is
  no longer taken for a full-page image.
- **A repaired cover was cut off on phones.** It got the height of the screen and a width to match,
  which is more than a phone has. A square or landscape cover was cut off on e-readers too. It ends
  at the edge of the screen now, with bands above and below.
- **A repaired cover was cut off at the bottom** in readers that use a browser engine, on any screen
  wider than the proportions of the cover, such as an e-reader or a tablet. calibre puts the picture
  in a box without a height, so its `height: 100%` meant nothing and it went by the width instead. The
  box is as high as the page now. calibre's own viewer never showed this, because it opens the cover
  image instead of the cover page.
- calibre's *Check book* reported a duplicate selector on a repaired cover page that had rules for
  `html, body` or `svg` before.
- A book whose cover is a plain image was changed again by the second run, and saved again with it.
- CSS you had added to a repaired cover page behind the rules of the plugin was deleted by the next run.
- With *Beautify all files* on, every run repaired the cover once more, saved the book again and
  counted it as changed, because calibre writes the rules of the plugin in a format of its own.
- *Embed referenced fonts* added another copy of a font with every run if a page uses a weight that the
  font does not come in, as `bolder` in a bold heading does. calibre embeds the nearest one then, and
  does not see in the next run that it is there. The book grew each time and was saved again.
- *Beautify all files* runs after the layout fix now instead of before it, so the rebuilt pages are
  formatted along with the rest. The second run did that before, and saved every repaired book again.
- A polish that removes soft hyphens or unused CSS found something to do in every rebuilt page and in
  some repaired covers, so the book was saved once more by the second run.
- Unused CSS and images are removed after the layout fix now instead of before it. The CSS that only
  the old version of a rebuilt page had used was found by the second run, which saved the book again.
- A book whose cover stays a plain image, because the page has a hidden heading for example, was saved
  again by every run if polish removes unused CSS. The cover page got a rule for a drawing it does not
  have, polish took it out, and the next run put it back.
- With *Dark letterbox bands* off, the summary, the report and the command line listed a repaired
  cover as unchanged. The summary counts repaired covers now instead of those with dark bands.
- With *Repair stretched covers* off, the cover was treated like any other image page, and so it was
  repaired or rebuilt all the same. It is left alone now.
- **With *EPUB 2 (leave as-is)* a book was upgraded to EPUB 3 all the same**, because polish did it:
  *Upgrade book internals* was one of its operations, and on unless switched off there. The target
  version alone decides now, and the operation is gone from the Polish panel. On the command line,
  `--polish` without any operation switched on upgraded the book as well; it says now that there is
  nothing to polish.
- With no settings of its own, the polish stage goes by those of calibre's Polish window. If only
  *Update metadata* or *Update the cover* was ticked there, which it leaves to calibre, every book was
  unpacked and packed again for nothing, and `--polish` did not say that it has nothing to do.
- *Use calibre's settings* on the Polish page did nothing if you had never used calibre's own Polish
  window. It switches everything off now, which is what that window shows.
- **Work that had been done was thrown away if the layout needed no repair.** The buttons only saved
  a book that the layout fix had changed. A converted book is always saved now, and so is one that
  polish or beautify changed. An upgrade to EPUB 3 alone is still no reason to replace a book.
- **A book was replaced even if its original could not be kept**, because the disk was full, for
  example. There was nothing to restore then, and the EPUB itself could end up cut off. Such a book is
  left as it is now and reported as failed.
- With automatic fixing on, calibre could hang when it was closed or switched to another library just
  after a book had been added.
- With calibre's content server on, closing calibre while a report was being made opened that report in
  the middle of it, and calibre waited until you had closed the window.
- With automatic fixing on, *Restore original* did not last: the plugin took the restored EPUB for a
  new one and repaired it again a few seconds later, unless it had seen the book since calibre was
  started. It leaves such a book alone now.
- With automatic fixing on, a book whose file took longer than the waiting time to arrive was
  forgotten if it was not an EPUB. That is easily the case with a large file, or if an import plugin
  has to work on it first.
- With automatic fixing on, a new book in a format calibre cannot read, an audiobook for example, was
  taken for done. Its EPUB was not repaired if it came later.
- Formats calibre cannot read were taken for a conversion, which then failed: an audiobook, or KFX
  without the KFX Input plugin even if the book had an AZW3 as well. A book with nothing else is
  skipped now, and *Convert to EPUB and fix* no longer blames the calibre version for it.
- Series, tags, publisher, comments, rating or ISBN that you had removed in calibre were back in a
  converted book, taken from the file it was made of. It has what the library has now, as with
  calibre's own conversion.
- Of a book that has only other formats, such as ODT, RTF and TXT, any one was converted, and possibly
  another one after a restart. The order set in calibre decides between them now.
- A book that had been converted or polished before was converted from the result of that, so the
  changes added up. It is converted from its original now, as calibre does it.
- When a single book was converted, the *EPUB output* page of calibre's window won over the plugin's
  target version, and calibre stretched the cover, which was only repaired with *Repair stretched
  covers* on. Several books at once were converted as intended.
- Every conversion left its unpacked files in the temporary folder until calibre was closed. It has a
  process of its own now, like calibre's own conversions, which takes them along when it ends. It can
  also be cancelled at any moment, and calibre survives if it crashes.
- With automatic fixing on, books in another format were converted with calibre's built-in settings.
  What you had set under *Preferences → Conversion*, such as margins or extra CSS, had no effect.
- A dry run was listed as *Finished* in calibre's list of jobs like any other. It says *Dry run -
  discarded* now, as it was meant to. A report is no longer called a dry run there while that setting
  is on.
- The red pin of a report or a dry run replaced a mark the book already had, one from another plugin
  or your own, and that was gone for good. A book with another mark keeps it and is not pinned, and
  you are told how many there are.
- *Fix layout (last settings)* did nothing, and said nothing, if none of the selected books had an
  EPUB. And if only some had none, no button but *Fix layout...* mentioned them. The summary and the
  report count the books that were skipped now.
- *Restore defaults* in the window for converting one book left the pages *Polish* and *Layout fixes*
  as they were. It resets them as well now, and like everything there it only counts with *OK*.
- A *book jacket* that polish added showed the title, the authors and the rest as they were stored in
  the book, not as your library has them. The metadata in the book are brought up to date first now,
  all but the cover, as calibre's own Polish window asks you to.
- The same window offered to fine-tune the table of contents after the conversion, which only
  calibre's own conversion can do. The option is gone from there.
- None of the plugin's windows opened with the calibre packages of Linux distributions.
- The plugin claimed to work with calibre 5.0, but its windows need 6.7. Older versions refuse to
  install it now.
- **On the command line, `--convert book.azw3` replaced a `book.epub` beside it** without a word, and
  `--backup` did not save that one. A file is not converted any more if its EPUB is there already.
- **An abort or a full disk could leave half a book.** The command line wrote the finished book over
  the old one. It puts the new one beside it now and swaps the two when it is complete. A backup that
  was not completed is gone as well; the next run took it for a good one.
- **`--output-dir` replaced the original** if it was the folder the book is in. That is an error now.
- `--from-format AZW3` converted a book without an AZW3 from another format, over the EPUB it had. That
  EPUB is repaired now, as without the option.
- `--from-format` did nothing without `--convert`, nor for files, `--search` did nothing beside `--ids`,
  and neither they nor `--all` did anything without a `--library`. Each of these is an error now, like
  the other combinations that cannot work.
- An id for `--ids` that is not in the library was skipped as a book without an EPUB. It is reported as
  failed now.
- With `--json`, what calibre itself had to say about a book went to stdout as well, in front of the
  JSON: with `-vv`, or if a book was damaged. It goes to stderr now.
- With `--backup`, nothing said that a `.bak` from an earlier run was kept and the present version of
  the book not saved. The line about the book names the backup now and says whether it is an older one.
- Books with a file name of about 180 characters or more could not be worked on under Windows with its
  default limit for paths, which the copy in the temporary folder went over.
- Names with wildcards such as `*.azw3`, as in the examples of the README, did not work on Windows,
  where the program has to look for the files itself.
- The command line converted books with calibre's built-in settings. What you had set under
  *Preferences → Conversion* had no effect, nor had the settings saved for a book. They count now
  unless you give `--defaults`.
- A `--search` that calibre cannot read ended in a traceback and exit code 1 instead of a message and 2.
- `--dry-run` said *nothing to do*, and `--fail-on-change` stayed at 0, for a book that a real run
  would have converted, polished or beautified without any layout repair. It counts such a book now.
- With `--polish` or `--beautify`, every run wrote every book again, because calibre packs an EPUB 3
  with the current time. A book they do not change is left alone now, and the line about a rewritten
  book only names what has changed it.
- With `--recursive` and an `--output-dir` inside the searched folder, the second run took the results
  of the first for books and reported each of them as failed.
- If a folder has a book in several formats but not as EPUB, `--convert` converted the first of them
  in the alphabet and reported every other one as failed. It takes the best one now.

### Added

- **Errors that calibre's *Check book* finds are corrected**, after the layout fixes and without
  changing how the book looks. It is on by default; there is a box for it on the page *Layout fixes*
  and `--no-check-book` on the command line. A book is saved even if nothing else was wrong with it.
  What is left is listed in the summary. What is corrected:
  - pages that are not well-formed, characters written by a name that only HTML knows, files in
    another encoding than UTF-8, and files with nothing in them
  - wrong file types in the manifest
  - names of files and ids that some readers cannot handle, and ids that a page has twice
  - links that differ from the file in upper and lower case, and links to files or places that do not
    exist
  - references to an `id` that is not there
  - files that nothing in the book refers to, which are deleted, and files that it uses but does not
    list in its manifest
  - entries of the package file that lead nowhere or are there twice, a missing identifier, and a cover
    at the start of the book that readers are told to skip
  - a second page for the cover at the end of the book, which is deleted, so that the entry *Cover* in
    the contents leads to the start
  - fonts that the stylesheet calls by another name than the font file does, and lists of fonts without
    a fallback such as `serif`
  - entries for certain readers such as `adobe-hyphenate`, which get a comment that says so
  - empty rules in the stylesheets, and entries that are invalid, doubled or overridden in their rule
  - rules that a stylesheet has twice for the same elements, which become one, and general rules behind
    more specific ones, which change places if no reader can tell the difference
  - a spine without its `toc.ncx`, and cover entries that a Nook cannot read
- `tests/test_oracle.py`, which runs calibre's own *Tools → Check book* before and after the fix
  and fails if a warning or error class appears more often afterwards - the only suite that judges
  the plugin by something other than its own assumptions. Over 32 real books, 11 came out cleaner.
- The settings matrix now checks that no internal link is left pointing at a missing id.
  `unresolved_refs` splits the `#fragment` off and only verifies the file, so the anchor half of
  every link had gone untested while anchor preservation is a headline feature. The `anchors.epub`
  fixture gained the nav and NCX links its name always implied, so the check has something to bite
  on in CI rather than only against real books.
- `tests/test_fixer.py` compares the decision about every page of a folder of real books with the
  one recorded before, and lists the pages that are judged differently. It takes the place of the
  parity test, which compared totals with those of the PowerShell script and only worked with the
  same 21 books.

## [0.2.0] - 2026-08-06

### Added

- **A command line**, through calibre's plugin CLI hook:
  `calibre-debug -r "EPUB Layout Fix" -- --help`. Runs the same pipeline as the toolbar buttons,
  on files and directories or on library books picked with `--search`, `--ids` or `--all`.
  `--report` and `--dry-run` write nothing. `--convert`, `--output-dir` and `--backup` cover the
  file cases. Every layout setting has a flag; `--defaults` ignores the saved configuration
  entirely. `--json` gives the full result including the ledger, and the exit status separates a
  failed book (1), a bad command line (2) and, with `--fail-on-change`, books that need work (3).

  Progress is printed per book as it finishes, and a book that fails costs that book rather than
  the run. Repeated runs are a no-op: a result is kept only when the fix changed something, a
  conversion produced a new book, or `--polish`/`--beautify` was named, so a scheduled run cannot
  churn a library or overwrite each book's `ORIGINAL_EPUB` with the previous run's output. Polish
  runs without *Embed referenced fonts* and *Download external resources*, which reach off the
  machine. See the README for the rest.

- `tests/test_cli.py`, covering the above against real books and a throwaway library.

- **A dry run.** Runs the whole pipeline on a temporary copy and discards the result instead of
  saving it: nothing in the library changes and no `ORIGINAL_EPUB` backup is made. Unlike the
  report action it says what a real run would *produce*, since polish, the EPUB 3 upgrade and
  beautify all happen first. Available as a setting, and as *Fix layout (dry run)* in the menu for
  a one-off that leaves the setting alone. It says so everywhere it could be mistaken for a real
  run: the job name, every stage in the Status column (*Dry run: polishing*, not *Polishing*), the
  finished state (*Dry run - discarded*, not *Finished*) and the summary. A setting left on cannot
  quietly swallow a run.
- **Books that need work are flagged in the library** with a red pin, using calibre's own
  marked-books mechanism. `marked:needs-fix` lists them. A report or a dry run sets the pin; a
  real run takes it off once the book is fixed. Marks made by other plugins survive, and
  re-running refreshes only our own label rather than accumulating stale pins. The colour is
  normally chosen at random per label from calibre's palette, so the model's icon cache is seeded
  with `render_pin('red')` first.
- **A report action.** *EPUB Layout Fix - report* runs the full detection and writes nothing, then
  shows one row per book expanding to one row per page examined: action, category, image size and
  the reason it was chosen. Exports to CSV. The engine could always plan a run without performing
  it (`analyze_epub`) and has always recorded a ledger entry for every page it looked at; neither
  had a way in from the interface until now.
- **Captioned pages and multi-image pages can now be fixed**, both off by default. A page with one
  image and a caption of up to 120 characters keeps the caption below the image, with its own
  markup rather than flattened to text, and gives it 15% of the page height. A page with several
  images and no text stacks them, sharing the height equally, and is skipped whole if any single
  image fails the width threshold. Both were previously detected and then always left alone.
- **Beautify all files**, off by default, in the Polish panel. Runs calibre's own
  `pretty_all` — the editor's *Tools → Beautify all files* — over every content document,
  stylesheet and the OPF, last before the layout fixes so the generated pages keep their own
  formatting. It is whitespace-safe by construction, but it changes nothing about the rendered
  book and rewrites every file, so a book that needed no repair still comes out changed; hence
  the default.

- **The bulk conversion window when more than one book is selected.** *Convert to EPUB and fix…*
  always opened calibre's single-book window, built for the first selected book, and then applied
  those settings to all of them — including Metadata and a Search & replace written against one
  book's text. It now picks the window the way calibre does: one book gets *Convert*, several get
  *Bulk convert N books*, which drops the categories that cannot be shared and adds **Use saved
  conversion settings for individual books**. That checkbox is honoured, layered the way calibre's
  own bulk convert layers it — the input format's bulk defaults, then the book's saved settings,
  then the window's settings on top — but the plugin never writes those saved settings back.

- **Fix books automatically as they are added to the library**, off by default, configured under
  *Preferences → Plugins → Customize → Automatic*. It hooks calibre's database event stream rather
  than the *Add books* action, so drag and drop, the content server, a connected device and a
  watched folder all trigger it. Books arriving in another format are converted to EPUB and the
  format they arrived in is kept. Events are debounced so one import produces one batch and one
  summary. Three guards stop the plugin re-processing its own write-back: a suppression set, the
  `ORIGINAL_EPUB` backup and a per-session record of what has been queued.
- `alt` text is carried across as the rewritten page's accessible name (`role="img"` plus an SVG
  `<title>`), instead of being dropped.
- References to files that are not in the archive are neutralised, across every content document
  rather than only the navigation one — a dangling TOC entry becomes unlinked text, a dangling
  landmark is removed, and a `<link rel="stylesheet">` pointing at a stylesheet calibre trimmed is
  dropped. calibre leaves a dead cover link behind whenever it replaces the publisher's cover page,
  and a dead `page_styles1.css` link in some books.
- `python build.py --restart` closes calibre, builds, installs and starts calibre again.
  `--check-version` guards a release tag against a mismatched `PLUGIN_VERSION`.
- A GitHub Actions workflow that runs the engine suite and builds the zip on every push. Releases
  follow `PLUGIN_VERSION`: a version with no tag yet gets one, with the zip attached. Bumping the
  version in `action_base.py` is the release action, so a tag can never name a version the zip
  disagrees with, and GitHub's own `/releases/latest` stays pointed at the newest one.

### Fixed

- The red pin never appeared in the row margin. calibre's icon cache maps a label to a
  `(colour, QIcon)` pair; a bare icon there made `marked_text_icon_for` raise inside `headerData`,
  which cost every row its pin while leaving the marks intact, so `marked:needs-fix` found the
  books and nothing showed. The test fake had no such attribute, so the failed seeding was
  swallowed and the suite stayed green. It now models the real shape.

- **The library's metadata reached the converted book.** The conversion wrapper passed no metadata,
  so the output kept whatever the source file had embedded: authors appeared in sort form and, on
  multi-author books, in the wrong order; every `file-as` refinement read `Unknown`; and the
  `calibre:<uuid>` identifier that ties a file to its library record was replaced by a fresh one.
  The library metadata is now written to a temporary OPF and passed as `read_metadata_from_opf`,
  the way calibre's own *Convert* action does. The cover is stripped from it deliberately, so the
  publisher's own cover page and full-resolution cover image survive.
- **The cover page was repaired by a weaker path than every other page.** It was patched in place
  while keeping its stylesheet links and `class` attributes, so a rule like
  `.calibre2 { height: auto; width: auto }` outranked its `height="100%"` presentation attribute
  and left the cover at the reader's default size — the defect the plugin exists to repair. It now
  gets explicit full-bleed overrides, or the full rewrite when the page qualifies for it.
- The injected cover block is delimited at both ends, so re-running replaces it whole. Previously a
  second run rewrote *every* `background-color` in the document.
- A batch could stall short of its report: completions were counted by collected results, so a job
  returning nothing meant the summary never appeared.
- The library view is refreshed after the fixed book is written back, so the format size updates
  without waiting for something else to refresh it.
- Temporary files are removed for skipped and failed books too, not only committed ones.

- **`tests/test_matrix.py`**, a wide end-to-end sweep. It crosses ten settings combinations with
  every fixture and any books passed on the command line, and after each run asserts the
  invariants that must hold whatever is switched on: the archive is a valid EPUB with `mimetype`
  first and stored and every CRC intact, every XHTML and the OPF still parse, no entry is gained
  or lost, anything not meant to be touched is byte-identical, nothing references a file that is
  not in the archive, `analyze_epub` agrees with `fix_epub` and writes nothing, and a second run
  changes nothing. Under `calibre-debug` it also crosses the target version, polish, beautify and
  conversion stages, and checks every setting round-trips from `config` into the engine.
- `tests/test_library.py` now drives the toolbar action's own path against a real library — job
  spec, worker, write-back, backup, view refresh and temporary-file cleanup — with a stubbed main
  window.

### Changed

- Filtering the library down to the flagged books is now offered rather than done: the question
  comes after the summary, defaults to no, and carries calibre's *Ask this again* checkbox.

### Removed

- `jobs.run_batch`, unused since jobs became one per book, and the `write_audit_csv` /
  `audit_csv_path` preferences, which were never read.

## [0.1.0] - 2026-08-04

First working version.

### Added

- **Layout fixing engine** (`fixer.py`), free of calibre and Qt imports so it can be tested
  headlessly. Rewrites full-page images as SVG page objects, repairs SVG pages carrying
  `preserveAspectRatio="none"`, and paints dark letterbox bands around covers.
  - Detection resolves the real CSS cascade rather than matching class names, so it works on books
    from any producer. Percentage widths compound down the ancestor chain, which keeps deliberate
    ornaments from being mistaken for full-page art.
  - Image dimensions read from JPEG, PNG, GIF, WebP, BMP and SVG headers.
  - `properties="svg"` added to the OPF manifest for EPUB 3 only, matched on the resolved href so
    percent-encoded and `./`-prefixed entries still match.
  - Anchor ids preserved on rewritten pages so table-of-contents and page-list links keep working.
  - Archives rebuilt with `mimetype` first and stored, and verified before anything is replaced.
  - Every image-bearing page that is not rewritten is recorded with a reason.
- **Three calibre actions**, each placeable independently in Preferences → Toolbars & menus:
  *Fix layout…*, *Fix layout (last settings)* and *Convert to EPUB and fix…*.
- **Layout fixes and Polish panels** that slot into calibre's own conversion window rather than
  imitating it. The Polish panel is built from calibre's operation list at runtime.
- **Target EPUB version**, defaulting to EPUB 3, which upgrades book internals using calibre's own
  step before the layout fixes are applied.
- Background execution as a normal calibre job, and an `ORIGINAL_EPUB` backup so calibre's own
  *Restore original* reverts a run.
- Test suites: engine fixtures and parity, an offscreen Qt smoke test, and an end-to-end pipeline
  test.

[Unreleased]: https://github.com/devnullv0id/calibre-epub-layout-fix/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/devnullv0id/calibre-epub-layout-fix/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/devnullv0id/calibre-epub-layout-fix/releases/tag/v0.1.0
