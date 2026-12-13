# Cinema Academic Library — LNReader plugin repository

Openly licensed academic books, articles and theses on cinema sociology,
reception studies and Moroccan / Maghrebi cinema, readable chapter by chapter
in LNReader's native reader (progress tracking and offline downloads work
because every section is a stable chapter URL).

## Live repository
Paste into the app (Sources → Add a plugin repository):
`https://zackariael.github.io/cinema-academic-library/plugins.min.json`
(requires the GitHub repository to be public with Pages on: branch `main`, folder `/`).

## Current collection (see catalog/stats.json)
Only openly licensed (Creative Commons) or public-domain texts are copied here.
Works that are free to read on OpenEdition under the "Licence OpenEdition Books",
or deposited on HAL without an open licence, are listed in
`inventory/references.csv` with the reason, not in the plugin.

## Growing the collection
```
python3 tools/discover.py --root .            # OpenAlex + HAL candidates -> sources/candidates.json
python3 tools/fetch_sources.py --root . --only openedition-journals --limit 500 --min-score 5
python3 tools/fetch_sources.py --root . --only openedition-books --limit 300
python3 tools/fetch_sources.py --root . --only hal --limit 700
node tools/build.js && node tools/serve.js . 8787 &
node test/run-tests.js http://127.0.0.1:8787/plugins.min.json --report test/pipeline-test-report.md
tools/sync_repo.sh . ../cinema-academic-library https://zackariael.github.io/cinema-academic-library/
```
`fetch_sources.py` reads the licence on each source page; `sources/processed.json`
remembers what was already checked. The importer uses an honest tool user agent
and respects robots.txt.

## Layout
```
plugins.min.json                  repository manifest (paste its URL in the app)
plugins/academic-library.js       the plugin (built from src/, ~12 KB, no content inside)
catalog/books.json                catalog the plugin loads (one request, cached 10 min)
catalog/stats.json                counts by type and language
books/{id}/metadata.json          metadata + table of contents + licence + QA
books/{id}/chapters/001.html      one reading section (clean HTML fragment, UTF-8)
covers/{id}.jpg                   official cover, or a typographic one flagged coverGenerated
static/icon.png                   plugin icon
inventory/references.csv          relevant works NOT readable here (outside the plugin)
private/                          your own files (git-ignored, never published)
src/ tools/ test/                 source, importer, builder, tests
```

## Add a document
1. Get an authorised file (PDF, EPUB, DOCX, TXT, HTML, or a folder of HTML chapters).
2. Write `meta.json`: `title`, `author`, `license` (required), plus `year`, `lang`
   (fr|en|ar), `type` (book|article|thesis), `source`, `publisher`, `subjects`,
   `relevance` (0-100), `summary`, `doi`, `cover` (URL/path of the official cover).
3. `python3 tools/import_book.py FILE --meta meta.json --root .`
   (refuses non-open licences; add `--private` for personal files → `private/`).
4. `node tools/build.js` — rebuilds catalog, plugin and manifest.
5. Serve and test: `node tools/serve.js . 8787` then
   `node test/run-tests.js http://127.0.0.1:8787/plugins.min.json --report report.md`
6. Commit and push; GitHub Pages republishes. Bump `version` in config.json
   (`node tools/build.js --version 1.0.1`) only when the plugin code changes.

## Deploy (GitHub Pages)
`node tools/build.js --site https://USER.github.io/REPO/` then push to `main`
with Pages set to "Deploy from branch: main / root". Repository URL for the app:
`https://USER.github.io/REPO/plugins.min.json`.

## Importer features
Running header/footer removal, page markers `[p. N]`, footnotes kept (class
`note`), PDF outline → chapters, EPUB spine/TOC, DOCX headings, TXT chapter
detection (fr/en/ar), Arabic RTL per paragraph, cp1256/cp1252 fallback,
large sections split (`--max-words`, default 9000), duplicate detection
(title+author fingerprint, DOI), completeness ratio (`qa.keptRatio`), OCR via
tesseract when installed, licence attribution in every chapter footer.

## Plugin compatibility notes (verified against LNReader source)
The app loads plugins with
`Function('require','module','const exports = module.exports = {}; CODE; return exports.default')`
and offers `require('@libs/fetch')` → `fetchApi`, `fetchText`. The plugin is
CommonJS, ES5-parseable, uses only `fetchApi`, has 15 s timeouts with one
retry, detects HTML pages returned instead of JSON/chapters, and reports the
real HTTP status in its error messages.
