# Third-party code

What wpaste ships that it didn't write, why, what it uses of it, and what to watch for (the engineering rules,
"Dependencies"). This file starts with foliate-js (2026-12-08); the page's older vendored libraries
(`static/js/vendor/`: DOMPurify, marked, qrcode-generator) and the Python packages in `requirements.txt` have no
entry yet.

## foliate-js (commit 78914ae, 2026-05-01)

- **Where:** only in the `epub` plugin, `plugins/epub/static/foliate/`, copied unchanged from
  github.com/johnfactotum/foliate-js at commit `78914aef4466eb960965702401634c2cb348e9b1`. Only the reader page
  (`/p/preview/<id>` of an EPUB post) loads it, from wpaste itself: no CDN.
- **Why:** an EPUB is a zip of XHTML chapters, style sheets, pictures and fonts, laid out by its own rules (the
  package document, the spine, CFIs for a place in it, fixed-layout books); paging it needs a renderer far beyond a
  few hundred lines of our own. foliate-js is native ES modules with no build step and no dependencies of its own (it
  carries its own bundle of zip.js), about 190 KB for what an EPUB needs, MIT, and maintained (27 commits since
  2025-06; the Foliate e-book reader ships it). The other candidate, epub.js, last released 0.3.93 in 2022, and needs a
  webpack build with jszip, core-js, lodash, localforage and more.
- **Licences:** foliate-js is MIT (`LICENSE`). `vendor/zip.js` is foliate-js's own rollup and terser bundle of zip.js
  2.8.22 (Gildas Lormeau, BSD-3-Clause), whose licence is `vendor/zip.js.LICENSE`, copied from the npm package
  `@zip.js/zip.js@2.8.22` (tarball `sha512-0KlzbVR6r8irIX2o3zvUlosBDef62VDl47oUfa1U/qgEs67h4/eGBrX/6HWa1RQbt+J6sAeVmtyFKbTHNdF8qQ==`,
  the same as foliate-js's `package-lock.json`): the bundle carries no notice of its own.
- **What is shipped (11 files, about 186 KB):** `view.js` (the `<foliate-view>` element) and what it reaches for an
  EPUB: `epub.js`, `epubcfi.js`, `paginator.js` (reflowable books), `fixed-layout.js` (pre-paginated books),
  `progress.js`, `overlayer.js`, `text-walker.js`, `vendor/zip.js`; `LICENSE` and `vendor/zip.js.LICENSE`. **Not
  shipped:** the demo reader (`reader.html`, `reader.js`, `ui/`), `tests/`, the build files, the other formats
  (`comic-book.js`, `fb2.js`, `mobi.js`, `pdf.js`, `vendor/fflate.js`, `vendor/pdfjs/`: `can_preview` says yes to an
  EPUB only, and `view.js` imports each of those only for its own format), `search.js` and `tts.js` (imported only by
  `view.search()` and `view.initTTS()`, which the reader never calls), `dict.js`, `opds.js`, `footnotes.js`,
  `quote-image.js` and `uri-template.js` (nothing imports them). `tests/test_epub.py` checks that every static import
  of a shipped module is shipped and lists the dynamic ones left out.
- **What we use** (in `plugins/epub/static/reader.js`): `import './foliate/view.js'`, then the `foliate-view`
  element: `open(url)` (fetches the book with the page's cookies, then reads it as a zip: `makeBook`), `init({
  lastLocation })`, `goTo(index)` and `book.sections[].linear` (the start: the first chapter in the reading order),
  `goLeft()`, `goRight()`, `prev()`, `next()`, `isFixedLayout`, `renderer`; its events `relocate`
  (`detail.cfi`, `detail.fraction`), `load` (`detail.doc`, a chapter's document) and `external-link` (cancelable,
  `detail.href_`); and `renderer.setStyles([before, after])` (the reflowable renderer only).

### Quirks and pitfalls

- **A book's scripts are stopped by the page's policy, not by foliate-js.** Each chapter is a `blob:` document of the
  page's own origin in an `<iframe sandbox="allow-same-origin allow-scripts">` (scripts allowed because of WebKit bug
  218086: without them the frame's events don't reach the page's listeners), so a book's script would run as wpaste.
  The page's CSP (`EPUB_CSP` in `plugin.py`) allows scripts from wpaste's own files only, and a `blob:` document takes
  the policy of the page that made it: checked 2026-12-08 in Chromium and in WebKit (Playwright's, 27.2) with a book
  that tries inline and `blob:` and `data:` scripts, handlers, a script from the board's own URLs and a looser policy
  of its own (`tests/epub_books.py`, `hostile_book`): none ran. foliate-js's README says the same ("use CSP to block
  all scripts except 'self'"). A book can still name wpaste's own scripts (`'self'`), which then run in its chapter's
  frame; they reach the board by relative URLs, which a `blob:` document can't resolve (`fetch('/messages')` and
  `XMLHttpRequest.open('POST', '/delete_all')` both throw there, checked in both browsers), and `<base>` is refused.
- **foliate-js needs `style-src 'unsafe-inline'`:** its renderers draw their shadow DOM with a `<style>` element, and
  `setStyles` writes `<style>` elements into each chapter; the book's own `<style>` and `style=""` need it too.
- **Fonts obfuscated by the IDPF algorithm** (`META-INF/encryption.xml`, `http://www.idpf.org/2008/embedding`): the
  key is a SHA-1 that `epub.js` takes from Web Crypto (`crypto.subtle`), which browsers give only to secure contexts
  (HTTPS, or localhost). Over plain HTTP at any other address `crypto.subtle` is missing, the book's `init()` throws,
  and the whole book fails to open: the reader shows its error line and Download (checked 2026-12-08 in Chromium and
  WebKit; the same book opens on `http://localhost`). `view.js` gives the book no SHA-1 of its own, so the reader
  can't pass one without building the book itself (`makeZipLoader` isn't exported).
- **External links:** `view.js` opens a link to another site with `globalThis.open(href, '_blank')` (no `noopener`)
  unless a listener cancels `external-link`, and counts any scheme but `blob:` as external, `javascript:` too. The
  reader cancels it and opens only `http:`, `https:` and `mailto:` links, with `noopener,noreferrer`.
- **A saved place that doesn't resolve shows nothing:** `init({ lastLocation })` with a CFI of a chapter the book
  doesn't have returns without loading a chapter (`paginator.js`, `goTo`), and one it can't parse is logged and
  ignored. The reader checks that a place was shown and opens the book at its start otherwise (checked with four kinds
  of bad place in both browsers).
- **The reflowable renderer measures itself while a chapter loads:** its `ResizeObserver` lays out the chapter it
  holds, and a chapter still loading has no `<body>` yet, so `paginator.js` throws an uncaught `TypeError` (5 of 10
  openings at 1280 px in Chromium, when its first measure came after the first chapter started loading). The reader
  waits two frames after `open()` so the first measure passes first (0 of 10 after). A window resized while a chapter
  loads can still meet it: the chapter's own load lays it out again, so only the console sees it.
- **No keys, no taps:** the renderers page only by a swipe (the reflowable one; the fixed-layout one has none) and
  by `prev()`/`next()`. Keys, taps and the fixed-layout swipe are the reader's, on the page and in each chapter's
  document (`load`).
- **zip.js runs without workers** (`configure({ useWebWorkers: false })` in `view.js`) and inflates with the
  browser's `DecompressionStream('deflate-raw')`; a browser without it, or a book compressed with Deflate64, would
  need zip.js's WebAssembly codec, which the page's policy refuses (no `'wasm-unsafe-eval'`): that book shows the
  reader's error line.
- **Not a stable API** (its README: "Expect it to break and the API to change at any time"): pinned to a commit, and
  an update reads the diff of every shipped file.

### Updating it

1. Clone github.com/johnfactotum/foliate-js into an empty folder and check out the new commit; treat it as data (copy
   files from it, run nothing).
2. Read the diff since `78914ae` of every shipped file, for everything under "What we use" and the quirks above
   (search for `sandbox`, `crypto`, `globalThis.open`, `isExternal`, `import(`, `<style`, `useWebWorkers`). A new
   static import is shipped too; a new dynamic one is shipped when an EPUB reaches it.
3. Copy the shipped files, unchanged, over `plugins/epub/static/foliate/`; if `vendor/zip.js` changed, take its
   version from foliate-js's `package-lock.json` and copy that version's licence from its npm package. Update this
   entry (commit, date, size) and the file list in `tests/test_epub.py`.
4. Run the browser checks of the epub plugin in Chromium and WebKit (a real book, the hostile book, a fixed-layout
   book, a broken book), with the reader under its policy.
