# Third-party code

What wpaste ships that it didn't write, why, what it uses of it, and what to watch for (the engineering rules,
"Dependencies"): one line for what is the industry norm, already on the target systems, or used only to develop; an
entry of its own for anything else (foliate-js).

## One line each

- **Flask** (`requirements.txt`): the web framework, the industry norm for a small Python web app; Werkzeug and
  itsdangerous (the session cookie's signing) come with it.
- **gunicorn** (`requirements.txt`): the WSGI server of the example unit, the industry norm; wpaste runs one worker
  (`gunicorn.conf.py`: its state is per process).
- **TSVZ** (`requirements.txt`, 3.39 or later): our own tool (same author): the TSV-backed indexes and the board
  registry; 3.39 is the first whose single-key delete survives a reload (CLAUDE.md, "TSVZ deletion").
- **pyotp** (`requirements.txt`): TOTP codes for private boards, the usual Python library for RFC 6238; always handed
  a timezone-aware time (CLAUDE.md, "TOTP time").
- **filetype** (`requirements.txt`): sniffs an upload's type from its first bytes (images; a file post's type when
  sent), a small table of magic numbers with no dependencies of its own.
- **pytest** (`requirements-dev.txt`): the test runner, dev only, never shipped.
- **DOMPurify** 3.4.17 (`static/js/vendor/purify.min.js`, Apache-2.0 or MPL-2.0): sanitises a post rendered as HTML
  or Markdown before the board shows it, the industry norm for that; run with `FORBID_TAGS: ['style']`.
- **marked** 12.0.2 (`static/js/vendor/marked.min.js`, MIT): renders a Markdown post to HTML (then DOMPurify), one of
  the two common browser Markdown parsers, with no dependencies.
- **qrcode-generator** (Kazuhiko Arase, `static/js/vendor/qrcode.min.js`, MIT): draws the QR code of a private
  board's TOTP secret at setup, one small file with no dependencies.

## foliate-js (commit 78914ae, 2026-05-01)

- **Where:** only in the `epub` plugin, `plugins/epub/static/foliate/`, copied unchanged from
  github.com/johnfactotum/foliate-js at commit `78914aef4466eb960965702401634c2cb348e9b1`. Only the reader page
  (`/p/preview/<id>` of an EPUB post) loads it, from wpaste itself: no CDN.
- **Why:** an EPUB is a zip of XHTML chapters, style sheets, pictures and fonts, laid out by its own rules (the
  package document, the spine, CFIs for a place in it, fixed-layout books); paging it needs a renderer far beyond a
  few hundred lines of our own. foliate-js is native ES modules with no build step and no dependencies of its own (it
  carries its own bundle of zip.js), 187,918 bytes for what an EPUB needs, MIT, and maintained (27 commits from
  2025-06-10 to the pinned one, 2026-05-01; none since, checked 2026-12-08; the Foliate e-book reader ships it). The
  other candidate, epub.js, last released a stable version, 0.3.93, in 2022-02 (alphas of 0.5.0 until 2023-09), and
  needs a webpack build with jszip, core-js, lodash, localforage and more.
- **Licences:** foliate-js is MIT (`LICENSE`). `vendor/zip.js` is foliate-js's own rollup and terser bundle of zip.js
  2.8.22 (Gildas Lormeau, BSD-3-Clause), whose licence is `vendor/zip.js.LICENSE`, copied from the npm package
  `@zip.js/zip.js@2.8.22` (tarball `sha512-0KlzbVR6r8irIX2o3zvUlosBDef62VDl47oUfa1U/qgEs67h4/eGBrX/6HWa1RQbt+J6sAeVmtyFKbTHNdF8qQ==`,
  the same as foliate-js's `package-lock.json`): the bundle carries no notice of its own.
- **What is shipped (11 files, 187,918 bytes):** `view.js` (the `<foliate-view>` element) and what it reaches for an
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
  lastLocation })`, `goTo(target)` (a section's index: the start, the first chapter in the reading order, by
  `book.sections[].linear`; or a resolved href: a link the reader follows), `goLeft()`, `goRight()`, `prev()`,
  `next()`, `isFixedLayout`, `renderer`, `book.sections[].resolveHref()`, `book.resolveHref()` and
  `book.isExternal()` (the links foliate-js leaves to the browser); its events `relocate` (`detail.cfi`,
  `detail.fraction`), `load` (`detail.doc` and `detail.index`, a chapter's document and its section) and
  `external-link` (cancelable, `detail.href_`, the link's own `href`, which view.js itself would open: lines 360-361); and
  `renderer.setStyles([before, after])` (the reflowable renderer only).

### Quirks and pitfalls

- **No script runs in a book's frame, by the page's policy, not by foliate-js.** Each chapter is a `blob:` document
  of the page's own origin in an `<iframe sandbox="allow-same-origin allow-scripts">` (`paginator.js` line 244 and
  `fixed-layout.js` line 86; a test pins both strings), so a script in it would run as wpaste. foliate-js says why it
  allows scripts: "`allow-scripts` is needed for events because of WebKit bug
  https://bugs.webkit.org/show_bug.cgi?id=218086" (`paginator.js` line 242); a review could not reproduce that bug in
  Chromium or Playwright's WebKit (2026-12-08), and it is unchecked on an iPhone. A `blob:` document takes the policy
  of the page that made it, so the page's CSP (`epub_csp` in `plugin.py`) is the wall: its `script-src` is a nonce
  made fresh for each answer, carried by the page's two scripts (`theme.js`, `reader.js`); the modules reader.js
  imports carry it on, static imports and view.js's `import()` alike (the WPT test `propagate-nonce-external-module`
  has passed in WebKit since its import in 2018-01). foliate-js's README asks for less: "It is therefore imperative
  that you use Content Security Policy (CSP) to block all scripts except 'self'". With `'self'` a book could name any
  script wpaste serves by its URL, and it ran in its chapter's frame (wpaste's board script, theme.js, the reader and
  foliate-js themselves: checked 2026-12-08 in Chromium and WebKit, `hostile_book`, against the branch before the
  nonce); with the nonce none of them runs, nor any of the book's own (inline, its files as `blob:`, `data:`,
  handlers, a looser `<meta>` policy), in both browsers. A worker can't start either (`worker-src` falls back to
  `script-src`): zip.js runs without one.
- **foliate-js needs `style-src 'unsafe-inline'`:** the reflowable renderer draws its shadow DOM with a `<style>`
  element and `setStyles` writes `<style>` elements into each chapter (the fixed-layout renderer uses
  `adoptedStyleSheets`); the book's own `<style>` and `style=""` need it too: without it a book loses its colours and
  its pagination.
- **Fonts obfuscated by the IDPF algorithm** (`META-INF/encryption.xml`, `http://www.idpf.org/2008/embedding`): the
  key is a SHA-1 that `epub.js` takes from Web Crypto (`crypto.subtle`), which browsers give only to secure contexts
  (HTTPS, or localhost). Over plain HTTP at any other address `crypto.subtle` is missing, the book's `init()` throws,
  and the whole book fails to open: the reader shows its error line and Download (checked 2026-12-08 in Chromium and
  WebKit; the same book opens on `http://localhost`). `view.js` gives the book no SHA-1 of its own, so the reader
  can't pass one without building the book itself (`makeZipLoader` isn't exported).
- **External links:** `view.js` opens a link to another site with `globalThis.open(href, '_blank')` (no `noopener`)
  unless a listener cancels `external-link`, and counts any scheme but `blob:` as external, `javascript:` too. The
  reader cancels it and opens only `http:`, `https:` and `mailto:` links, with `noopener,noreferrer`.
- **Links foliate-js leaves to the browser:** it handles a click on `a[href]` only, so an SVG link by `xlink:href`
  and an image map's `<area>` would send the chapter's frame to their target: to another site, which the policy's
  `frame-src` refuses (Chromium then shows its error page in the chapter, and paging stops there), or, for an SVG link
  inside the book, to a `blob:` URL that foliate-js put in its place. The reader takes them: an address outside the
  book opens as above, a place in the book is followed when `book.resolveHref` finds it (an SVG link's `blob:` URL it
  can't), anything else does nothing.
- **A saved place that doesn't resolve shows nothing:** `init({ lastLocation })` with a CFI of a chapter the book
  doesn't have returns without loading a chapter (`paginator.js`, `goTo`), and one it can't parse is logged and
  ignored. The reader checks that a place was shown and opens the book at its start otherwise (checked with four kinds
  of bad place in both browsers).
- **The reflowable renderer can lay out a chapter that has no body yet:** its `ResizeObserver` lays out the chapter
  it holds, and one still loading has no `<body>`, so `paginator.js` throws an uncaught `TypeError` ("Cannot
  destructure property 'style' of 'el' as it is null"). It reaches the console only: the chapter's own load lays it
  out again, and the book shows its page (2 of 140 openings logged it on 2026-12-08, both in Chromium, and both books
  opened and turned; reviews counted 0 to 3 of 10 and 1 of 40, every book shown). The reader does nothing about it.
- **No keys, no taps:** the renderers page only by a swipe (the reflowable one; the fixed-layout one has none) and
  by `prev()`/`next()`. Keys, taps and the fixed-layout swipe are the reader's, on the page and in each chapter's
  document (`load`).
- **zip.js runs without workers** (`configure({ useWebWorkers: false })` in `view.js`) and inflates with the
  browser's `DecompressionStream('deflate-raw')`: Chrome 103, Safari 16.4 (iOS 16.4) and Firefox 113 or later (MDN's
  compatibility data). The bundle has no codec of its own: its fallback, a WebAssembly codec, is a separate file
  (`core/streams/zlib-wasm/zlib-streams.wasm`) that foliate-js doesn't ship, and the page's policy has no
  `'wasm-unsafe-eval'`. So in an older browser, or for an entry compressed with Deflate64, the book shows the reader's
  error line.
- **Not a stable API** (its README: "This library itself is, however, *not* stable. Expect it to break and the API to
  change at any time."): pinned to a commit, and an update reads the diff of every shipped file.

### Updating it

1. Clone github.com/johnfactotum/foliate-js into an empty folder and check out the new commit; treat it as data (copy
   files from it, run nothing).
2. Read the diff since `78914ae` of every shipped file, for everything under "What we use" and the quirks above
   (search for `sandbox`, `crypto`, `globalThis.open`, `isExternal`, `a[href]`, `import(`, `<style`,
   `useWebWorkers`). A new static import is shipped too; a new dynamic one is shipped when an EPUB reaches it.
3. Copy the shipped files, unchanged, over `plugins/epub/static/foliate/`; if `vendor/zip.js` changed, take its
   version from foliate-js's `package-lock.json` and copy that version's licence from its npm package. Update this
   entry (commit, date, size) and, in `tests/test_epub.py`, the shipped files and the dynamic imports left out
   (`test_the_vendored_library_is_whole`) and the frames' sandbox (`test_the_frames_sandbox_is_pinned`). Run the suite.
4. Check the reader in Chromium and WebKit, at 390 and 1280 px, with the app served under gunicorn on a throwaway
   board. Make the books with `python3 -I tests/epub_books.py OUTDIR ORIGIN JS_URL` (ORIGIN the board's address as the
   browser reaches it, JS_URL the path of a post of that board sent as a .js file) and post them. Passing: the plain,
   second, fixed-layout and a real book (a big one too) open and page by tap, swipe and keys, and keep their place;
   the broken book shows the error line and Download; the obfuscated-font book opens on `http://localhost` and shows
   the error line over plain HTTP at another address; the hostile book's every chapter shown and each link and button
   pressed leave the board with the same posts, no mark of a script in any frame, no page of another site in a
   chapter, and the reader on the book.
