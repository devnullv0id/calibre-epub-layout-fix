# Building and testing

## Build

```
python build.py                                   # -> dist/EPUB-Layout-Fix.zip
python build.py --install                         # also runs calibre-customize -a
python build.py --restart                         # close calibre, build, install, start it again
```

Use `--restart` while developing. calibre gets closed first because it writes its stale in-memory
plugin list back on exit, which silently undoes an install made while it was open.

## Releasing

Bump `PLUGIN_VERSION` in `calibre_plugins/epub_layout_fix/action_base.py`, update the changelog,
and push to main. That is the whole release process: CI reads the version, and if no tag matches
it yet, creates the tag at that commit and publishes a release with the zip attached. Pushing
again without a bump publishes nothing, so ordinary commits are safe.

The repo lives on GitHub and on Forgejo, and `origin` pushes to both, so one push runs both CIs
and each publishes the release its own forge is missing. `scripts/publish_release.py` is what
does it: it reads `GITHUB_API_URL`, so the same step works on either. Nothing coordinates the
two — a forge that was unreachable catches up on the next push.

There is no `latest` tag to maintain. Both forges resolve `/releases/latest` to the newest
non-prerelease release on their own, which is the link the README points at.

Every push also uploads the zip as a run artifact, released or not, so the newest build is always
downloadable from the Actions tab. `build.py --check-version` still guards a tag pushed by hand
against a mismatched `PLUGIN_VERSION`.

That upload is the one step the two forges do differently. `upload-artifact@v4` refuses to run
anywhere it does not recognise as github.com, and naming a different action for Forgejo takes
GitHub down instead — it resolves every action in a job before it evaluates any `if:`, and fails
on one it cannot find, or on the deprecated v3. So GitHub keeps the action and Forgejo runs
`scripts/upload_artifact.py`, which posts the zip to the same artifact API the action would.

## Tests

```
python tests/test_fixer.py [reference-books]      # engine: fixtures, reference books, idempotency
python tests/test_stylesheet.py                   # corrections of stylesheets, text in and text out
python tests/test_matrix.py [book ...]            # every setting x every book, engine only
calibre-debug tests/test_matrix.py [book ...]     # ... plus the pipeline and settings plumbing
calibre-debug tests/smoke_gui.py                  # Qt widgets, offscreen
calibre-debug tests/test_pipeline.py [book ...]   # convert -> polish -> upgrade -> fix
calibre-debug tests/test_library.py               # throwaway library, action path, import listener
calibre-debug tests/test_progress.py              # job stages
calibre-debug tests/test_cli.py                   # the command line, end to end
calibre-debug tests/test_oracle.py                # calibre's own Check book, before vs after
calibre-debug tests/test_check_book.py            # the stage that corrects what Check book finds
```

`test_oracle.py` is the only suite that judges the fix by something other than the plugin's own
assumptions: it runs calibre's *Tools → Check book* before and after and fails if a warning or
error class appears more often afterwards. Set `EPLF_BOOKS` to include real books — off by default
because the checker is slow, several minutes for 32 books.

The suites that drive calibre load the **installed** plugin, not the working tree. Run
`python build.py --install` first or you will be testing the last build.

The engine imports nothing from calibre or Qt, so `test_fixer.py` runs under a plain interpreter.
Hand it a folder of real books, or set `EPLF_REFERENCE_LIB`, and it also checks that every page of
them is judged the way it was when that was recorded, and lists the pages that are not. `--record`
writes the decisions to `decisions.json` in that folder: once for a new folder, and again after a
change that was meant to alter them. The books are not in the repository, so any varied set will do.

`test_matrix.py` is the broad one. It crosses eleven settings combinations with every fixture and any
books you hand it (or a folder in `EPLF_BOOKS`), then checks what has to hold whatever is switched
on: the archive is a valid EPUB with every CRC intact, every XHTML and the OPF still parse, no
entry is gained or lost, anything not meant to be touched is byte-identical, every page has the same
text as before, nothing references a file that is not in the archive, and a second run changes
nothing. Under `calibre-debug` it also
crosses the target version, polish, beautify and conversion stages, and checks that each setting
read back through `config` is the one the engine receives.

## Layout

| File | Contains |
|---|---|
| `fixer.py` | The engine. No calibre or Qt imports, so it is testable on its own |
| `checkbook.py` | The corrections of what calibre's Check book finds |
| `stylesheet.py` | Those for the text of a stylesheet. No calibre or Qt imports either |
| `jobs.py` | Worker entry points; runs on calibre's job thread, conversions in a process of their own; never touches the GUI |
| `ui.py` | The four `InterfaceAction`s and the job plumbing |
| `cli.py` | The command line, reached through `Plugin.cli_main` |
| `panel.py` | The settings widgets, shared by the conversion window and Preferences |
| `config.py` | Persisted settings and the Preferences page |
| `automation.py` | The import listener |
| `dialog.py`, `report_dialog.py` | The conversion window and the report window |
| `action_base.py` | The `InterfaceActionBase` declarations and the version number |

calibre loads one `Plugin` subclass per zip, so `FixLayoutAction.initialize` registers the other
three by appending them to calibre's initialised-plugin list. That is what makes all four appear
separately under **Preferences → Toolbars & menus**.
