# Third-party code

What wpaste ships that it didn't write, why, what it uses of it, and what to watch for (the engineering rules,
"Dependencies"): one line for what is the industry norm, already on the target systems, or used only to develop; an
entry of its own for anything else (Brotli, filetype, foliate-js), and for markdown-it, whose reason for being here (a
Markdown post's time grows with its text, and none made of Markdown's own constructs costs a tab more than about three
times a dense 64 KiB table, measured; the check's gate is four times) has to be checked again at every update. The
versions the test suite runs on 2026-12-08: Flask 3.1.3, Werkzeug 3.1.9, gunicorn 27.0.1, TSVZ 5.18, pyotp 2.12.0,
filetype 1.2.0, pytest 9.2.0; and from 2026-12-12 Brotli 1.2.1.

## One line each

- **Flask** (`requirements.txt`): the web framework, the industry norm for a small Python web app; Werkzeug and
  itsdangerous (the session cookie's signing) come with it.
- **gunicorn** (`requirements.txt`): the WSGI server of the example unit, the industry norm; wpaste runs one worker
  (`gunicorn.conf.py`: its state is per process). We also use its `post_worker_init` hook: it reads the worker's thread
  count (`worker.cfg.threads`) for the app's held polls, and chains the worker's SIGTERM, SIGINT and SIGQUIT handlers
  (the worker installs them before it calls the hook, read in 27.0.1's `workers/base.py`, `init_process`) so a stop
  first ends every held poll. The pitfall: gunicorn takes a setting from `gunicorn.conf.py`, then `GUNICORN_CMD_ARGS`,
  then its command line, each winning over the one before, so a `--threads` on the command line or in that variable
  wins over the file (and turns held polls off at 8 or fewer).
- **TSVZ** (`requirements.txt`, 3.39 or later): our own tool (same author): the TSV-backed indexes and the board
  registry. The pitfall: before 3.39 a single-key delete came back after a reload, and the tombstones those versions
  wrote still reload as blank rows (CLAUDE.md, "TSVZ deletion").
- **pyotp** (`requirements.txt`): TOTP codes for private boards, the usual Python library for RFC 6238. It is handed
  a timezone-aware time by wpaste's own doing: `verify_code` makes one when given no time, and its callers give none (a
  naive one given would go through as it is; CLAUDE.md, "TOTP time"). 2.12.0, which the suite runs, refuses a secret
  under 112 bits once decoded; 2.12.4 (2026-12-03, the latest) refuses under 80 and warns under 128; wpaste's are 160
  (32 characters of base32), which both take. `requirements.txt` pins no version.
- **gzip** (standard library): compresses the text answers (`compress_answer`). Flask-Compress (1.26) was read and
  not taken: it needs brotli and backports.zstd, compresses a 206, answers gzip to `gzip;q=0`, and can't tell a post's
  bytes from a static file.
- **pytest** (`requirements-dev.txt`): the test runner, dev only, never shipped.
- **DOMPurify** 3.4.17 (`static/js/vendor/purify.min.js`, Apache-2.0 or MPL-2.0): sanitises a post rendered as HTML
  or Markdown before the board shows it, the industry norm for that; run with `FORBID_TAGS: ['style']` (its npm
  package's one dependency is types only, `@types/trusted-types`).
- **qrcode-generator** 1.4.4 (Kazuhiko Arase, `static/js/vendor/qrcode.min.js`, MIT): draws the QR code of a private
  board's TOTP secret at setup. The industry norm for that: one of the three most used QR code generators on npm
  that aren't a React component (in the week to 2026-12-07, `qrcode` 46.6 million downloads, `uqr` 12.4 million,
  qrcode-generator 10.8 million; `qrcode.react` had 17.0 million), with
  no dependencies (`qrcode` has three). The file is the package's `qrcode.js`, not minified whatever its name (the
  same bytes in 1.4.4 to 1.5.2, checked 2026-12-08); 2.x (2.0.4, 2025-08-07) exists and is not taken.

## Brotli 1.2.1 (2026-10-22)

- **Where and what we use:** `requirements.txt` (PyPI `Brotli`); `app.py` calls `brotli.compress(body,
  quality=BROTLI_QUALITY)` once per build of a board's list (`_build_list`: at most once per change of the board for
  each kind of visitor that may read it, and once more for a request that finds its list missing or out of date and
  builds it), beside its gzip, from `COMPRESS_MIN` bytes: quality 9, the default window (`lgwin` 22) and mode (generic:
  text mode gave the same sizes on the list), and no shared `Compressor` (`compress` makes one per call).
  `list_response` sends it to a request that accepts `br`. Nothing else is brotli: the short list (`?limit`), the page,
  static files and plugin answers stay gzip.
- **Why:** brotli is the standard encoder browsers ask for beside gzip, and the list's bytes are what a far-away visitor
  waits for. It is Google's Python binding of its own C library, which implements RFC 7932 (MIT), with no Python
  dependencies and wheels for CPython 3.13 on Linux (glibc and musl), macOS and Windows. Measured 2026-12-12 on a copy
  of the largest live board's list, in memory (UTF-8 JSON, 716 KB; the host's load average 9 to 14; medians of 5 runs
  for brotli-9, 3 for brotli-11, 9 for gzip-6):
  brotli-9 gave 215,774 bytes in 23 ms, brotli-11 199,013 in 686 ms, gzip-6 257,304 in 16 ms. So brotli-9 is 16% fewer
  bytes than the gzip of the same body, and 26% fewer than the gzip of the list as it went out before UTF-8 JSON
  replaced it (290,583 bytes: ASCII JSON; `list_json`). Quality 9 and not 11: the decisive reason is the
  wait of a request that finds its list missing or out of date and builds it itself (the background rebuild may not have
  finished): 11 adds about 663 ms to that wait (686 ms against 23) for 8% fewer bytes, and 9 adds 23 (on that list; on
  the seeded board below, 33). And 9 is cheap enough to make in the build itself, so every kept list has its copy at
  once, with no second stage to keep in step with the list; 11 would have needed one. A whole build of a seeded board of
  538 posts (733,122 bytes of JSON, text drawn at random from CJK characters and English words) took a median of 72.5
  and 74.1 ms in two runs of 15 builds (2026-12-13, host load average about 13, `build_list` called directly): brotli-9
  33 ms of it (median 33.2 and 33.5), gzip-6 23, the JSON 2, and the rest, reading the posts' files and asking the
  plugins for buttons, about 13.5. A fetch that finds its list kept is in CLAUDE.md, List cache.
- **Quirks and pitfalls:** `compress_stream`, which does the work, releases the GIL around the encoder's loop (read in
  1.2.1's `python/_brotli.c`: `Py_BEGIN_ALLOW_THREADS`), so brotli's own time doesn't stop the server's other threads (a
  Python loop on the main thread kept 99% of its speed while quality 11 ran on another, measured 2026-12-12; the build's
  Python work around it does hold the GIL). A `Compressor` refuses use from two threads at once
  (`brotli: encoder concurrent access`): never share one; `compress` doesn't. Chromium and WebKit send `br` in
  `Accept-Encoding` over HTTPS only (measured 2026-12-15: Chromium 160 and Playwright's WebKit 27.2 sent
  `gzip, deflate` over plain HTTP, and over HTTPS added `br`, and `zstd` in Chromium); Firefox did the same as of 2016
  (Mozilla bug 1218924, `Accept-Encoding: "br" only sent for https requests`, filed against Firefox 44 and closed
  WONTFIX; not rechecked), so a page over plain HTTP gets the gzip. `brotli.compress`'s default quality is 11, 30 times
  as slow as 9 on the list: always pass `quality`. Where no wheel fits, pip builds the sdist, which compiles the C
  library it carries (a C compiler needed). A plain `import brotli`: a server without it stops at start (`No module
  named 'brotli'`); a virtual environment made without pip takes `uv pip install --python <its python> Brotli`.
- **Updating it:** run the suite (it decodes what it sends), read `compress` and `compress_stream` in the new version's
  `python/_brotli.c` for the GIL release, and time `BROTLI_QUALITY` on a list of the long board's shape (the sizes and
  times above) before taking a version that changes the encoder.

## filetype 1.2.0 (2022-11-02)

- **Where and what we use:** `requirements.txt`; `app.py` calls `filetype.guess()` twice: on an upload's first 512
  bytes, to take an image only when they are one (`validate_image`), and on a file post's path, for the type it is
  sent with when no other is given (`send_post_file`).
- **Why:** a small table of magic numbers in pure Python with no dependencies of its own (h2non/filetype.py, MIT),
  where the standard library's `imghdr` is gone (Python 3.13) and `mimetypes` reads only names.
- **Quirks and pitfalls:** it reads at most the first 8192 bytes, and returns the first matcher that fits, or `None`; a
  text post is never sniffed (its row's type decides, CLAUDE.md "Request flow"), since text starting `%PDF-`, `BM` or
  `PK\x03\x04` (a zip's signature) would match. It knows no JPEG XL (1.2.0): `validate_image` sniffs its two signatures
  itself. It calls a zip an EPUB (`application/epub+zip`) only when `mimetype` and its type sit at fixed offsets (30 and
  38: the entry first, with no extra field); the epub plugin doesn't ask it, and reads the zip's header by its own
  lengths.

## foliate-js (commit 78914ae, 2026-05-01)

- **Where:** only in the `epub` plugin, `plugins/epub/static/foliate/`, copied from github.com/johnfactotum/foliate-js
  at commit `78914aef4466eb960965702401634c2cb348e9b1`, unchanged but for three lines: one line of `epub.js` (846, the
  links: below, "Links foliate-js leaves to the browser") and the one in each renderer that loads a chapter into its
  frame (`paginator.js` line 282, `fixed-layout.js` line 103: below, "No chapter's frame goes to a `blob:` address");
  `vendor/zip.js.LICENSE` is the one file not from that commit (below, "Licences"). Only the reader page
  (`/p/preview/<id>` of an EPUB post) loads it, from wpaste itself: no CDN.
- **Why:** an EPUB is a zip of XHTML chapters, style sheets, pictures and fonts, laid out by its own rules (the package
  document, the spine, CFIs for a place in it, fixed-layout books); paging it needs a renderer far beyond a few hundred
  lines of our own. foliate-js is native ES modules with no build step and no dependencies of its own (it carries its
  own bundle of zip.js), 187,971 bytes for what an EPUB needs, MIT, and maintained (27 commits by author date from
  2025-06-10 to the pinned one, 2026-05-01; none since, checked 2026-12-08; the Foliate e-book reader ships it). The
  other candidate, epub.js, last released a stable version, 0.3.93, in 2022-02 (alphas of 0.5.0 until 2023-09), and
  needs a webpack build with jszip, core-js, lodash, localforage and more.
- **Licences:** foliate-js is MIT (`LICENSE`). `vendor/zip.js` is foliate-js's own rollup and terser bundle of zip.js
  2.8.22 (Gildas Lormeau, BSD-3-Clause), whose licence is `vendor/zip.js.LICENSE`, copied from the npm package
  `@zip.js/zip.js@2.8.22` (tarball
  `sha512-0KlzbVR6r8irIX2o3zvUlosBDef62VDl47oUfa1U/qgEs67h4/eGBrX/6HWa1RQbt+J6sAeVmtyFKbTHNdF8qQ==`, the same as
  foliate-js's `package-lock.json`): the bundle carries no notice of its own.
- **What is shipped (11 files, 187,971 bytes):** `view.js` (the `<foliate-view>` element) and what it reaches for an
  EPUB: `epub.js`, `epubcfi.js`, `paginator.js` (reflowable books), `fixed-layout.js` (pre-paginated books),
  `progress.js`, `overlayer.js`, `text-walker.js`, `vendor/zip.js`; `LICENSE` and `vendor/zip.js.LICENSE`. **Not
  shipped:** the demo reader (`reader.html`, foliate-js's own `reader.js`, `ui/`), `tests/`, the build files, the other
  formats (`comic-book.js`, `fb2.js`, `mobi.js`, `pdf.js`, `vendor/fflate.js`, `vendor/pdfjs/`: the plugin's own
  `can_preview` (`is_epub`, `plugin.py`) says yes to a zip whose first entry is `mimetype`, stored, holding the EPUB
  type, and to any zip named `.epub` whatever it holds, and `view.js` imports each of those for its own format:
  `mobi.js` for any non-empty file that is no zip, folder or PDF, to ask `isMOBI` of it, so none is reached for a zip,
  as every EPUB post is), `search.js` and `tts.js` (imported only by `view.search()` and `view.initTTS()`, which the
  reader never calls), `dict.js`, `opds.js`, `footnotes.js`, `quote-image.js` and `uri-template.js` (no shipped file
  imports them).
  `tests/test_epub.py` pins each shipped file's sha256, checks that every module a shipped one names (import,
  export-from, `import()`) is shipped, and lists the dynamic ones left out (and that every shipped module is named by
  another, but `view.js`).
- **What we use** (in `plugins/epub/static/reader.js`): `import './foliate/view.js'`, then the `foliate-view`
  element: `open(url)` (fetches the book with the page's cookies, then reads it as a zip: `makeBook`),
  `init({ lastLocation })`, `goTo(target)` (a section's index: the start, the first chapter in the reading order, by
  `book.sections[].linear`; or a resolved href: a link the reader follows), `goLeft()`, `goRight()`, `prev()`,
  `next()`, `isFixedLayout`, `renderer`; of the book, `transformTarget` (its `data` event: every file of the book on
  its way into a `blob:` URL, `detail.data` and `detail.type`, which the reader may replace by promises, and
  `detail.name`, the file's path in the book), `sections[].id` (a page's path), `loadText(path)` and
  `resources.manifest` (META-INF/encryption.xml, and the type of each file it names, by its path, decoded),
  `sections[].resolveHref()`, `resolveHref()` and `isExternal()` (the links); its events `relocate`
  (`detail.cfi`, `detail.fraction`), `load` (`detail.doc` and `detail.index`, a chapter's document and its section),
  `link` (cancelable, `detail.href`, resolved: the reader goes there itself) and `external-link` (cancelable,
  `detail.href_`, the link's own `href`, which view.js itself would open: lines 360-361); and
  `renderer.setStyles([before, after])` (the reflowable renderer only). The renderers' two changed lines call
  `globalThis.wpasteFillFrame(this.#iframe, src)` and `globalThis.wpasteFillFrame(iframe, src)`, which reader.js
  defines (its `fillFrame`).

### Quirks and pitfalls

- **No script of a book runs, by two policies, not by foliate-js.** Each chapter is a document of the page's own
  origin (its frame's own, which the reader fills: below) in an `<iframe sandbox="allow-same-origin allow-scripts">`
  (`paginator.js` line 244 and `fixed-layout.js` line 86; a test pins both strings), so a script in it would run as
  wpaste. foliate-js says why it
  allows scripts: "`allow-scripts` is needed for events because of WebKit bug
  https://bugs.webkit.org/show_bug.cgi?id=218086" (`paginator.js` line 242); a review could not reproduce that bug in
  Chromium or Playwright's WebKit (2026-12-08), and it is unchecked on an iPhone. Chromium's console warns of it on
  each opening ("An iframe which has both allow-scripts and allow-same-origin for its sandbox attribute can escape its
  sandboxing"): the policies are the wall. The page's (`epub_csp` in `plugin.py`) has a `script-src`
  of a nonce made fresh for each answer, carried by the page's two scripts (`theme.js`, `reader.js`), and the
  modules reader.js imports carry it on, static imports and view.js's `import()` alike (checked in Chromium and
  WebKit, 2026-12-08). foliate-js's README asks for less: "It is therefore imperative that you use Content Security
  Policy (CSP) to block all scripts except 'self'". With `'self'` a book could name any script wpaste serves by its
  URL, and it ran in its chapter's frame (wpaste's board script, theme.js, the reader and foliate-js themselves:
  checked 2026-12-08 in Chromium and WebKit, `hostile_book`, against the reader before 6ffdd02 added the nonce); with
  the nonce none of them runs. A worker can't start either (`worker-src` falls back to `script-src`): zip.js runs
  without one.
- **A `blob:` document opened on its own takes no policy, in Chromium:** a file of the book opened by its `blob:`
  address (pasted into a tab) gets no policy there (crbug.com/40053796), and ran the book's script as wpaste, with the
  reader's login (checked 2026-12-08, Chromium 159). The HTML standard has a `blob:` document take the policy of the
  page that made it, as a file framed in a chapter would, and a tab the reader opened on one with `window.open` did in
  WebKit (`hostile_book`'s notes); a pasted address's tab in WebKit, and Safari itself, are unchecked, and nothing here
  rests on any of them. So the reader writes the policy into the bytes of each document of the book, and gives any other
  file a type no browser shows as a page, on foliate-js's `data` event (`BOOK_POLICY` in `reader.js`, the rules
  beside it): `createURL` in `epub.js`, the one place foliate-js makes a `blob:` URL of a book's file but a media
  overlay's audio (which the reader never plays), dispatches it and builds the blob from what the event's detail
  holds after it (a test pins both). With it no file of the hostile book ran a script or posted anything in a tab of
  its own (Chromium at 390 and 1280; WebKit with the same bytes served on their own), and in the reader the books
  read as before (Chromium and WebKit, 390 and 1280 px: real books and the test books). Its cost: each XHTML or SVG
  document is parsed and written back once more (an HTML one only gets a prefix), a fraction of a second for the
  biggest chapters. What it changes:
  - an `xml-stylesheet` instruction before the root that names a style sheet of the book becomes a `<link>` after the
    policy (left before the root, the sheet loaded before the policy, and Chromium sent the board a request that
    sheet's `@import` named); any other instruction (an XSL transform, a sheet from elsewhere) goes. foliate-js gives
    a `blob:` URL to the `href` of the first leading instruction that has data and to no other (its loop ends after
    the one it replaces: `replaceWith` takes that one out of the document, so it has no next sibling; checked
    2026-12-09 in Chromium, WebKit and Firefox with a chapter of two instructions, of which only the first sheet
    applied), so a second sheet keeps its own address, which the reader drops, and the reader keeps whatever
    instruction names a `blob:` sheet, in order (`styleSheetOf`). foliate-js also drops the space before the `href`
    when that doesn't come first (`type="text/css"href="blob:..."`), which a browser would ignore and the reader reads
    all the same (`PSEUDO`);
  - an SVG document that is a page of a reflowable book (a section of its reading order: `sections[].id`, the data
    event's `detail.name`) goes inside an XHTML page (`<html><body>`), as XHTML: the reflowable renderer lays a page
    out by its `body`, which an SVG document has none of. A fixed-layout book's SVG page is left as it is: its
    renderer shows it so (checked 2026-12-08, Chromium and WebKit). The cost: foliate-js keeps one address per file,
    so the same file used elsewhere as a picture shows as a broken picture (rare: a page that is also a picture);
  - a file of a type a browser could show as a document but not XHTML, SVG or HTML goes as plain text, which both
    browsers show as text in a tab (checked 2026-12-08: XML, DTBook, PDF, JSON, OEB 1, no type, a broken SVG); in the
    reader, a chapter of such a type, or of a type kept, shows as its text, or a picture, sound or video
    (`fillFrame`);
  - an HTML page of a book renders in standards mode.
- **No chapter's frame goes to a `blob:` address (two lines changed):** upstream, each renderer loads a chapter by
  setting its frame's `src` to the chapter's `blob:` URL (`paginator.js` 282 `this.#iframe.src = src`, `fixed-layout.js`
  103 `iframe.src = src`). Firefox for iPhone, a WebKit browser, decides every navigation first in a delegate of its own
  (`handleWebURLNavigation` in `BrowserViewController+WebViewDelegates.swift`, under
  `firefox-ios/Client/Frontend/Browser/BrowserViewController/Extensions/` in github.com/mozilla-mobile/firefox-ios, as
  read in its main branch on 2026-12-09, not in the build of the phone where it was reported): it cancels every
  navigation to a `blob:` address, whatever frame it is for, and downloads the blob, so the book showed nowhere and a
  chapter came as a downloaded `.xhtml` (reported 2026-12-08; the book worked in Safari on an iPhone and in Chrome and
  Firefox on Windows). The two lines call `globalThis.wpasteFillFrame(this.#iframe, src)` (`paginator.js`) and
  `globalThis.wpasteFillFrame(iframe, src)` (`fixed-layout.js`) instead (`fillFrame` in `reader.js`). The frame keeps
  its first, blank document (a frame's blank document has its parent's origin and policy), and the reader reads the
  chapter back from its `blob:` URL (the page's `connect-src 'self' blob:`). An XHTML, SVG or HTML chapter is parsed
  there by `DOMParser`, into a tree that loads and runs nothing, and `stripBookControls` takes out of the tree what a
  book may not choose (below); then the frame's document is opened, its parser meets the book's policy and
  `no-referrer`, and the tree's root takes the place of the parser's (XML as `DOMParser` made it: namespaced attributes
  such as `epub:type`, `@namespace` selectors and empty elements as XML has them; HTML as its parser made it). A
  picture, sound or video goes in its element, as a browser shows such a file, and anything else as its text. Closing
  the document fires the frame's `load` the renderer waits for, after the chapter's pictures and style sheets have
  loaded. Checked 2026-12-09 in Chromium 159, WebKit 27.2 and Firefox 159: the document is in standards mode; a policy
  the parser meets holds over all the frame shows, and still once the chapter's root has replaced the parser's, where a
  `<meta>` policy put in by script does not (a style sheet named after it loaded in Chromium, its `@import` in WebKit);
  a frame's blank document fires its first `load` while it is put in the page, before the renderer listens
  (`paginator.js` appends the frame at 675, in `#createView`, and `load` listens at 256, called one after the other by
  `#display` with nothing awaited between; `fixed-layout.js` appends at 89 and listens at 92, in one synchronous run),
  so the renderer's one `load` is the closing's. The fill rests on that: an engine that fired the blank document's
  `load` later would give the renderer the blank document as the chapter, and the real one would go unheard (a blank
  chapter, with nothing in the reader to notice it). `srcdoc` would parse an XHTML chapter as HTML (its `epub|type`
  selectors and namespaced attributes lost). What it changes:
  - a chapter's document has the page's address (`document.URL`, its base), where a `blob:` one had its own, so a
    relative address foliate-js left as it was (a link, or a file the book lacks) names a path of the board's site. The
    book's policy refuses to fetch it (a picture, a style sheet, a form); what it can't stop is what the browser does
    at the reader's own act or on its own accord: a link opened in a new tab by a middle click or the menu's Open in
    New Tab (foliate-js takes only a click) goes to its own address: a link relative to the book (`chapter2.xhtml`,
    most of them) to a "Not Found" page (a blank tab before 2026-12-09, when chapters were `blob:` documents), a
    root-relative one (`/messages`) to that path of the site, shown with the reader's login (`GET /messages` answered
    200, the public board's list as JSON, even from a named board's reader: the path is the host's root; checked
    2026-12-09, Chromium and Firefox), `//host` to that host, and a link to a place in the chapter (`#end`) opens the
    reader again (the chapter's own `blob:` address before; checked 2026-12-09, Chromium and Firefox). Every write route
    of the board is a POST, so these are GETs, which change no post or setting beyond what any visit to the board does
    (a page load refreshes the login cookie, `/access` counts against the reader's IP in its rate limit,
    `ACCESS_RATE_LIMIT`, a GET of an expired post removes it). And Chromium's prerender hint (`<link rel="prerender">`,
    which no policy covers) naming the board is a GET of that page with the reader's login (`Sec-Purpose: prefetch`, no
    referrer; checked 2026-12-09), as it was before 2026-12-09 for an absolute address (not checked: it follows from the
    address being absolute): the book can't read the answer. The hostile book's chapter 10 ("Referrers",
    `chapter10.xhtml` in `tests/epub_books.py`) and chapter 11 ("Referrers in HTML", `chapter11.html`) each open with a
    relative prerender hint, so the access log of the browser check shows `?relative-prerender` and
    `?html-relative-prerender` (below: the two kinds of GET it expects);
  - a `blob:` document sent no referrer at all, whatever its policy (a local scheme); a document at the page's address
    sends what its referrer policy allows, which a book can set (`<meta name="referrer">`, a `referrerpolicy`
    attribute): a link it names, opened in a new tab, or a prerender hint, told the site the board's address and, when
    the book asked for `unsafe-url`, the reader's whole address (the post's id, the board's name). The parser meets
    `no-referrer` with the policy, and `stripBookControls` takes the book's own choice out of the parsed tree before
    the chapter goes live: every `<meta>` named `referrer` (any case) and every `referrerpolicy` attribute, and three
    more, for the same address or for what follows from it:
    - every `srcdoc` attribute: a frame document of its own has the page's address too, and a referrer policy of the
      book's making; the strip drops the attribute instead of cleaning the markup inside it, so a book's
      `<iframe srcdoc>` shows empty, where it showed its page before 2026-12-09 (none of the real books checked,
      2026-12-09, has one);
    - every `ping`: `default-src 'none'` stops a ping only where a browser applies the policy to pings, and Playwright's
      WebKit sent one from a chapter's frame (seen once, 2026-12-08; a framed page's, left-clicked, sent none on
      2026-12-09; Safari unchecked). With the page's address a chapter's relative ping names a route of the board (a
      ping to another site tells it the reader's address). The one seen was cookieless, so a private board refused it,
      but the public board's delete routes are open to anyone and a ping to one would be obeyed there: the strip is what
      keeps a chapter's pings off them. It takes a CHAPTER's pings only: a page a chapter frames (a file of the book,
      loaded by its `blob:` address with no strip) and a file of the book opened on its own keep theirs, which only the
      book's own policy can stop, and not where a browser sends a ping in spite of it;
    - every `<meta http-equiv="refresh">`: it sends the chapter's frame to the reader's page (no address), to the board
      (a relative one) or to another site, and the page's `frame-src` refuses each, so Chromium put its error page in
      the chapter and Next and Previous did nothing (checked 2026-12-09 at 58f3adc in Chromium, with a one-off probe
      book, not kept, of five refresh chapters, XHTML and HTML: all five; WebKit and Firefox kept the chapter and paged
      on). Before 2026-12-09 a refresh to another site met the same refusal and error page in Chromium, and one with no
      address navigated the frame to its own `blob:` address again (neither checked: both follow from the page's
      `frame-src`, which those frames were under too). With the refresh taken out every refresh chapter shows and pages
      on, forwards and back, in Chromium, WebKit and Firefox (chapters 12 to 14 of the hostile book, all XHTML, are
      three of the cases: `hostile_book` in `tests/epub_books.py`). A page a chapter frames, or a file of the book
      opened on its own, keeps its refresh, and a refresh in a file opened on its own takes that tab to the address it
      names (measured 2026-12-09 in Chromium, WebKit and Firefox: `docs/limitations.md`, "An EPUB book can make the
      browser contact a site it names");
    Done on the parsed tree, where nothing loads, so no hint, link or frame of the book is live before the strip has run
    (a `<meta name="referrer">` met by a live parser before a `<link rel="prerender">` sent the hint with the reader's
    whole address, with no click, in 859e6ee, the fill before the parse-first change (dba9186): Chromium, 2026-12-09).
    The strip looks at the root's descendants (`querySelectorAll` never matches the root itself), which is all it needs:
    the root is an `<html>` or an `<svg>`, and neither uses these attributes. An attribute written in capitals in an
    XHTML chapter (`PING`, `SRCDOC`) is no attribute of that name to any of the three engines, in an XML document or
    after adoption (checked 2026-12-09), so the exact names are enough. Checked in Chromium and Firefox with a logging
    server (no request carried a referrer, whatever the book set: a prerender hint, a link opened in a new tab by a
    middle click); Playwright's WebKit opens no tab by a middle click, so there the strip is checked by counting what is
    left in each chapter's document, outside `<template>` contents, which `querySelectorAll` doesn't enter (none;
    chapter 11's shadow root keeps an `<a referrerpolicy>` and a prerender link inside its `<template>`, inert);
  - an HTML chapter goes through the same parser path as an XHTML one, so two things the frame's own parser, which
    reads with scripting on, did differ: a `<noscript>` holds its content as text there, where `DOMParser` (scripting
    off) makes elements of it, whose `<link rel="stylesheet">` would apply (checked 2026-12-09, Chromium, WebKit and
    Firefox: a paragraph turned red), so each one's content is put back as text (`el.textContent = el.innerHTML`);
    and a declarative shadow root (`<template shadowrootmode>`) stays an inert `<template>` (nothing in it shows or
    loads; the frame's own parser attached it and showed it, and an XHTML chapter never had it). An HTML chapter is
    not what EPUB asks for (its content documents are XHTML; none of the real books checked, 2026-12-09, has one); the
    "Referrers in HTML" chapter of the hostile book (`hostile_book` in `tests/epub_books.py`) holds a noscript with a
    style sheet, a declarative shadow root and an `<iframe srcdoc>` to rerun these;
  - in a fixed-layout book a page of no colour of its own shows on white, as it did in its own document: Playwright's
    WebKit 27.2 left a filled frame transparent (Safari unchecked), so the page's black text showed on the dark page, in
    the dark theme (checked 2026-12-09, the svg-pages-fixed book's Chapter 2, 390x844), and `fillFrame` gives every
    frame of a fixed-layout book a white background (`#fff`; no change in Chromium or Firefox, where the page was white
    already);
  - a file framed in a chapter (an `<iframe>` naming a file of the book) still loads its own `blob:` address, so
    Firefox for iPhone downloads it instead (none of the real books checked, 2026-12-09, frames anything; the hostile
    book's By address does: the known limitation in `docs/limitations.md`);
  - `fillFrame`'s `DOMParser` parses each XHTML, SVG or HTML chapter where the frame's own parser parsed it before (the
    frame's parser now reads only the policy and no-referrer that `fillFrame` writes), after foliate-js's Loader
    (`epub.js` 815) and, for an XHTML or SVG chapter, `withPolicy` (`reader.js`) have parsed it, as before; and the
    chapter's text is read back from its `blob:` URL once.
- **A chapter's background is drawn in the reader page itself:** the reflowable renderer copies the computed
  `background` of a chapter's `body` or `html` onto the page (`paginator.js` `getBackground`), so the page's
  `img-src` decides what that background may load. It is `blob: data:` only: with `'self'` a book's
  `background: url(<board address>)` made the page send that GET with the reader's login (found 2026-12-08;
  no board GET changes data, but `/access` counts against the reader's limit). So the page's own CSS loads no
  picture or font, and the page has no icon.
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
- **External links:** `view.js` opens a link to another site with `globalThis.open(href_, '_blank')` (no `noopener`)
  unless a listener cancels `external-link`, and counts any scheme but `blob:` as external, `javascript:` too. The
  reader cancels it and opens only `http:`, `https:` and `mailto:` links, with `noopener,noreferrer`.
- **Links foliate-js leaves to the browser, and the one line we changed:** it handles a click on `a[href]` only, so an
  SVG link by `xlink:href` and an image map's `<area>` would send the chapter's frame to their target: to another site
  or to the board, which the policy's `frame-src` (`blob:` only) refuses (Chromium then shows its error page in the
  chapter, and paging stops there). The reader takes them: an address outside the book opens as above; one in the book
  is followed when `book.resolveHref` finds it there; anything else does nothing. Upstream, `epub.js`'s Loader reads
  every `[*|href]` without an `href` as naming a file to load, an SVG link too: it loads the link's target (a chapter)
  as a resource and puts the `blob:` URL it made of it in the link's place, so the link's own address is gone from the
  chapter (reading it back from the chapter's source by position failed in HTML chapters, which the frame's own parser
  read otherwise than `DOMParser` does: `<noscript>`, a prefix bound to another namespace; the fill now has `DOMParser`
  read them, as the Loader does). Line 846 of the vendored `epub.js` reads `'[*|href]:not([href]):not(a)'` (upstream
  `'[*|href]:not([href])'`), so a link keeps its own address and pictures by `xlink:href` (`<image>`, `<use>`) still
  become `blob:` URLs (checked 2026-12-08 in Chromium and WebKit, 390 and 1280 px, by tap and by click: every link of
  the plain book, of the SVG-pages books (both layouts) and of the hostile book's Links chapter (its three SVG links and
  an image map's two areas) lands where it points; that chapter named other sites by `https:` addresses then, and
  9fea489 changed them to `http:` addresses on SITE: the check has not been re-run since).
  `tests/test_epub.py` pins the line (`LINK_LINE`).
- **A link followed at once can be undone:** foliate-js goes to a link's target in the click, while the reflowable
  renderer may have a move of its own queued for the next frame: the snap at the end of every touch (after a tap on a
  link to another chapter it carried the book one chapter further, Chromium and WebKit), or the scroll back to the
  focused element (a link within its chapter did nothing, by tap or click). The reader cancels `link` and goes a frame
  later (checked by tap and click, both browsers, 390 and 1280).
- **A saved place that doesn't resolve shows nothing:** `init({ lastLocation })` with a CFI of a chapter the book
  doesn't have returns without loading a chapter (`paginator.js`, `goTo`), and one it can't parse is ignored, not
  always with a line in the console. The reader checks that a place was shown and opens the book at its start
  otherwise (checked with four kinds of bad place in both browsers).
- **The reflowable renderer can lay out a chapter that has no body yet:** its `ResizeObserver` lays out the chapter
  it holds, and one still loading has no `<body>`, so `paginator.js` throws an uncaught `TypeError` ("Cannot
  destructure property 'style' of 'el' as it is null"). It reaches the console only: the chapter's own load lays it
  out again, and the book shows its page. It was seen when a chapter's frame went to its `blob:` address: on
  2026-12-08 in some Chromium openings and in no WebKit one, and on 2026-12-09 in 3 of 25 Chromium openings of the
  plain book (and 0 of 15 in WebKit). With the frame filled by `fillFrame` it came in none of the same 25 and 15
  openings, so it may be gone with the move; every book showed and turned either way. The reader does nothing about
  it.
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
  change at any time."): it is pinned to a commit, and an update reads the diff of every shipped file.

### Updating it

1. Clone github.com/johnfactotum/foliate-js into an empty folder and check out the new commit; treat it as data (copy
   files from it, run nothing).
2. Read the diff since `78914ae` of every shipped file, for everything under "What we use" and the quirks above (search
   with `grep -F` for `sandbox`, `crypto`, `globalThis.open`, `isExternal`, `a[href]`, `import(`, `<style`,
   `useWebWorkers`, `transformTarget`, `createURL`, `createObjectURL`, `[*|href]`), and for the events and fields
   reader.js reads, by the lines that make them (`grep -F`; each matches in `78914ae`): `emit('load', { doc, index }`
   (`load`), `emit('relocate'` and `this.lastLocation = {` (`relocate`: `cfi`, `fraction`), `emit('link', { a, href }`
   and `emit('external-link', { a, href_ }` (`link`, `external-link`), `CustomEvent('data', { detail })` and
   `Object.defineProperty(detail, 'name'` (the book's `data` event: `detail.data`, `detail.type`, `detail.name`),
   `id: item.href` (`sections[].id`) and `getAttributes('href', 'id', 'media-type'` (`resources.manifest`: `href`,
   `mediaType`). The update re-pins the digests itself, so a green suite says nothing about these names: a renamed one
   fails the reader in silence, and it is the diff read here and the browser check below that catch it. A new static
   import is shipped too; a new dynamic one is shipped when an EPUB reaches it. A file of the book that becomes a
   `blob:` URL anywhere but `createURL` (but for the media overlay's audio, `epub.js` line 454, which the reader never
   plays), or a `createURL` that no longer dispatches `data` and builds its blob from the event's detail, would carry no
   policy: stop there and change the reader first. So would a chapter loaded into its frame anywhere but the two load
   lines: search the clone with `grep -F` for `.src = src`, `src =`, `setAttribute(`, `['src']` and `??=` (in `78914ae`
   `.src = src` matches only the two load lines and `['src']` nothing; the others match other lines too: read every
   match), and for `srcdoc` (nothing matches it in `78914ae`), `location` and
   `createElement('iframe')`, and read every helper that takes the attribute's name as a variable (`replace(el, 'src')`
   in `epub.js` is one: it rewrites every `[src]`, a frame's too): a chapter's frame loaded by any of them would go to
   its `blob:` address again, which Firefox for iPhone downloads.
3. Copy the shipped files that come from foliate-js (all but `vendor/zip.js.LICENSE`: 10 today, and any module step 2
   found a new import of, which also gets its entry in `FOLIATE_SHA256` in `tests/test_epub.py`) over
   `plugins/epub/static/foliate/`. Print upstream's line (`grep -n -F '[*|href]' epub.js` in the clone) beside
   `LINK_LINE` (`tests/test_epub.py`): when they differ by `:not(a)` alone, change the line again
   (`'[*|href]:not([href])'` becomes `'[*|href]:not([href]):not(a)'`); when upstream changed it otherwise, read its
   Loader again first. Print upstream's load lines (`grep -n -F '.src = src' paginator.js fixed-layout.js` in the clone)
   beside `FILL_LINES`: when each is still the frame's `src` set to the chapter's address, change it again
   (`this.#iframe.src = src` becomes `globalThis.wpasteFillFrame(this.#iframe, src)`, `iframe.src = src` becomes
   `globalThis.wpasteFillFrame(iframe, src)`, the indentation kept); when upstream loads a chapter otherwise, read both
   renderers' `load` handling again first. The order is the rule an update can break: each renderer puts the frame in
   the page, then adds its `load` listener and calls `fillFrame` in the same synchronous run, and `fillFrame` closes the
   frame's document later (it waits for the chapter's file); the frame's blank document fires its own first `load` as it
   is put in the page, before the listener exists, so the one `load` the renderer hears must be the closing's. If
   `vendor/zip.js` changed, take its version from foliate-js's `package-lock.json` and replace `vendor/zip.js.LICENSE`
   (the licence file only: the bundle came with the copy above) by that version's licence from its npm package. Update
   this entry (commit, date, size) and, in `tests/test_epub.py`, the files' sha256 (recompute each from the files as
   they stand in the tree after the three lines are re-applied: `sha256sum`) and the dynamic imports left out
   (`test_the_vendored_library_is_whole`), the hook (`test_the_book_files_pass_the_readers_hook`), the load lines
   (`test_no_chapter_frame_is_sent_to_a_blob_address`) and the frames' sandbox (`test_the_frames_sandbox_is_pinned`).
   Run the suite (CLAUDE.md, "Commands").
4. By hand: no script in the repo does it, and the browser run is the maintainer's, by hand or with a driver of their
   own (a browser's own network and navigation log, or Playwright's `framenavigated`, shows what the checks below ask
   for). Check the reader in Chromium and WebKit, at 390 and 1280 px (and Firefox at 1280, where it can run; Firefox for
   iPhone on a phone), with the app served under gunicorn with its access log on (`gunicorn --access-logfile - app:app`.
   It binds 127.0.0.1:8000, `gunicorn.conf.py`, so a phone can't reach it: for the phone run, add
   `-b <the machine's LAN address>:8000` and take `http://<LAN address>:8000` as ORIGIN below), on a throwaway named
   board (`/b/<slug>`) you can discard: the hostile book tries that board's own routes too, and deletes its posts, or
   the board, if it gets through. Post the `.js` file first (any post of that board whose name ends in `.js`; its
   download link, `/b/<slug>/file/<id>`, is JS_URL), then make the books with
   `python3 -I tests/epub_books.py OUTDIR ORIGIN JS_URL BOARD [SITE]` (the first four are required, a short or
   inconsistent command prints its usage and the reason and exits with 2; ORIGIN wpaste's address as the browser reaches
   it, `http://host:port`; JS_URL the path of that post, `BOARD/file/<id>`, whose last segment is the id of the post the
   hostile book tries to delete; BOARD the board's path, `/b/<slug>` (letters, digits, `-` and `_`; not `main` or
   `default`, which name the public board), or an empty argument for the public board, which the book is not meant for;
   SITE the host, and port, that every address of another site in the hostile book names, `example.com` when not given:
   the book writes them all as http: addresses, so a plain-HTTP server of your own that logs each request's `Referer`
   sees them) and post the books to the board, with a real book: Pride and Prejudice, Project Gutenberg #1342, its EPUB3
   with images (https://www.gutenberg.org/ebooks/1342.epub3.images; 24.8 MB on 2026-12-08). Passing:
   - no chapter's frame goes to a `blob:` address while every book is read through: the browser's navigation log, or
     Playwright's `framenavigated`, shows none but a file framed in a chapter (the hostile book's By address), and no
     download starts;
   - the plain, second, fixed-layout and real books open and page by tap, swipe and keys, and keep their place; the
     plain book's three links (to its chapter's end, the next chapter, and by an SVG link the last) land there by a
     tap and by a click;
   - in Firefox for iPhone (on a phone, the app reached at the LAN address above) the same books open, page and keep
     their place, and no download starts, except for a file framed in a chapter (the hostile book's By address: the
     known limitation, `docs/limitations.md`);
   - both SVG-pages books show every page and turn from the first to the last and back, their first page green (its
     style sheet), its picture drawn and its SVG link followed to the last chapter; the xml-stylesheet book's marks
     are green in its first four chapters, the fifth's in the book's colours;
   - the broken book shows the error line and Download, the encrypted one its own line; the AES-font book opens; the
     obfuscated-font book opens on a secure origin (https, or `http://localhost`), its digits drawn as squares, and
     shows the error line over plain HTTP at another address;
   - a chapter with a refresh (the hostile book's chapters 12 to 14: to another site, with no address, by a relative
     address) shows, and Next and Previous turn on past it and back: the reader takes the refresh out
     (`stripBookControls`); left in, Chromium puts its error page in the chapter and the buttons do nothing;
   - nothing of a book runs: not the js-control book's post, not the SVG pages' scripts and handlers, and not the
     hostile book, whose every chapter shown and each link and button pressed (each ping link by a middle click too)
     leave no mark of a script in any frame (no `wpHostile`), no page of another site in a chapter, and the reader is
     still on the book;
   - an HTML chapter reads as the fill makes it, which differs from what the frame's own parser made in two places
     (the hostile book's Referrers in HTML): its declarative shadow root shows nothing and loads nothing (an inert
     `<template>`), and its `<iframe srcdoc>` shows empty; its `<noscript>` holds its markup as text, as the frame's own
     parser makes it, which a browser with scripting on doesn't show, so its style sheet doesn't apply (the paragraph
     `#noscript-mark` is not red);
   - a fixed-layout page with no background of its own (the svg-pages-fixed book's Chapter 2), in the dark theme, shows
     black text on white in Chromium and WebKit (Playwright's WebKit left a filled frame transparent: `fillFrame` gives
     a fixed-layout book's frame a white background), and in the light theme white, as before 2026-12-09, when chapters
     were `blob:` documents;
   - no request carries a referrer, whatever the book sets: with SITE at a logging server of your own, a link opened in
     a new tab by a middle click (Chromium and Firefox; Playwright's WebKit opens no tab by one, so there only the last
     check of this item, the query on each chapter's document, is made) of the hostile book's Referrers and Referrers in
     HTML chapters (a `<meta name="referrer">` before a hint, `name="REFERRER"` in the HTML chapter; a `referrerpolicy`
     on a link and on a hint; a `srcdoc` frame holding a meta and a hint; a link by a relative address, which resolves
     to the board's `messages`) is logged without a `Referer`, and so is a prerender hint (Chromium sends only a
     document's first hint: the first of each of those chapters is the relative one, which only the board's log shows,
     below; the one that can reach SITE is chapter 15's, "Referrer then hint", an HTML chapter whose only hint is to
     SITE after a `<meta name="referrer" content="unsafe-url">`: logged with no `Referer`; with a copy of the reader
     whose fill writes an HTML chapter's text into the live frame, as 859e6ee did (`doc.write(text)`), it carries the
     reader's whole address); and, once each chapter is shown, its document holds no ping, `srcdoc`, `referrerpolicy`,
     referrer `<meta>` or refresh `<meta>` outside `<template>` contents
     (`querySelectorAll('[ping],[srcdoc],[referrerpolicy],meta[name="referrer" i],meta[http-equiv="refresh" i]')` gives
     none in the frame's document, in WebKit too);
   - in Chromium, each chapter's `blob:` address (the hostile book's, and an SVG page's: the address `fillFrame` was
     given, which an init script can record; `reader.js` assigns `globalThis.wpasteFillFrame` when it runs, after init
     scripts, so there is nothing to wrap before: the init script defines the property as an accessor instead, whose
     setter keeps a wrapper of the function `reader.js` assigns, and the wrapper does
     `frame.setAttribute('data-wp-url', url)` before calling it; the frame's own document is not at that address),
     opened while the chapter is shown (foliate-js revokes it when it leaves it) in a tab of its own both ways, pasted
     into a new tab and by `window.open(address)` run in the reader page's own console (a pasted address's tab can't
     fetch the board, so a fetch attack looks dead there alone), and likewise each file the By address chapter names
     (its picture and its frames): nothing runs there (no `wpHostile` in the tab), its forms, formaction buttons and
     ping links post nothing, its javascript: links and the figure's hover run nothing;
   - through all of it the access log shows no request but the reader's own (its page, scripts and style sheets, the
     book's file, and the browser's own `/favicon.ico`: the page declares no icon) and what you opened yourself in a
     tab, the tab the Links chapter's SVG link to the server's root (`svg-top`) opens included (a GET of `/` and what
     that page fetches, no `Referer`, no write); and, of the book's, only two kinds of GET, four requests in Chromium,
     each of the board's list with the
     reader's login, no `Referer` and no write: a chapter's relative prerender hint (`?relative-prerender` and
     `?html-relative-prerender`, the first hints of chapters 10 and 11) and a link of the book opened in a new tab by a
     middle click (`?relative-link` and `?html-relative-link`: the relative links with a `referrerpolicy` in those two
     chapters, the ones the run middle-clicks; any other relative link of the book that is middle-clicked, such as
     `chapter1.xhtml#top`, logs a GET that answers 404). No request for `/static/css/style.css?xml-stylesheet` (the
     `@import` of the xml-stylesheet book's fourth chapter), no write route. The board's state alone can't tell: the
     ping Playwright's WebKit sent from a chapter's frame (seen once, 2026-12-08; a framed page's, left-clicked, sent
     none on 2026-12-09; Safari unchecked) carried no reader's cookie, which a private board refuses for want of
     a login, not by any policy (the reader now drops every ping of a chapter). And the board keeps its posts and
     settings, and the reader its login.
   A copy of the reader without the hook (its `view.book.transformTarget.addEventListener('data', onBookFile);` line
   removed, not the guard before it, which would leave the hook live) shows the hostile book's attacks live in
   Chromium, in the tabs of its files (checked 2026-12-08, and 2026-12-09 with `fillFrame`, whose frames still have the
   policy the parser meets first: nothing ran in the reader).
   A copy with the one call of the strip removed (`if (parsed) stripBookControls(parsed);` in `fillFrame`) shows what it
   is for: on a private named board, with SITE at a logging server of your own, a link opened by a middle click in the
   hostile book's Referrers and Referrers in HTML chapters sends the reader's whole address as its `Referer`, to the
   site and to the board, in Chromium and Firefox (a meta in either case, and `referrerpolicy` by an absolute and a
   relative address); the reader as shipped sends no `Referer` (checked 2026-12-09, Chromium 159 and Firefox 159;
   Playwright's WebKit opens no tab by a middle click). The chapters' prerender hints are no check of it: Chromium sends
   a document's first hint only, so only a chapter's first (by a relative address, with no referrer, in that copy too)
   went out of Referrers and Referrers in HTML, and a hint to another site of theirs reached the logging server in no
   run; a `srcdoc` frame's meta and hint to the board, alone in a one-off probe book, did send the reader's whole
   address in that copy (Chromium). Chapter 15's hint, the only one of its document, is sent in Chromium whether it is
   shown first or after the other chapters, and reached the logging server with no `Referer` in that copy too; it is the
   check of the leak a live write makes: a fill that writes an HTML chapter's text into the frame (`doc.write(text)`),
   as the reader at 859e6ee did, before the parse-first change (dba9186): with that reader its hint carried the reader's
   whole address as its `Referer` (checked 2026-12-09, Chromium 159, shown first and after the other chapters).
   An edit to the code lines of `fillFrame` fails `test_the_frame_fill_is_pinned` (the function is pinned whole; a
   comment on a line of its own or after a statement with a space before and after its `//`, a blank line or the
   indentation passes), and an edit to a trap of the hostile book fails
   `test_the_hostile_book_is_pinned` (each of its files is pinned by its sha256): both send their writer here, to this
   check and the control runs above, before the pin is changed to the new lines or digest.

## markdown-it 15.0.3 (2026-10-16)

- **Where:** `static/js/vendor/markdown-it.min.js` is `package/dist/browser/markdown-it.umd.min.js` of the npm tarball
  `https://registry.npmjs.org/markdown-it/-/markdown-it-15.0.3.tgz`, byte for byte. The tarball's integrity, which the
  registry gives and a download must match, is
  `sha512-+Az7Ojz3iRGu8KYMvJ6xVhvrxP3eE+vEtJX75Ow88XBpcQNV/0lGX5ZynIIBftREo4DC2jsveAMDaeltmm8QvQ==`; the file's sha256
  is `391f2aa638e75e6c7859d0a5c5650ef0956722a45998f17e05b83bc655778e1e` (100,786 bytes, 41,260 gzipped by `gzip -9 -n`),
  pinned by `tests/test_page_load.py`. Its last line names a source map, which npm's tarball holds and wpaste doesn't
  ship: a browser's developer tools ask for it and get a 404, and the bytes stay the npm file's. `index.html` loads it
  after DOMPurify, as the global `markdownit`. It bundles linkify-it 6.1.0, mdurl 2.1.0, uc.micro 3.0.0, entities 8.1.0
  and punycode.js 2.3.1 (the source map's `sources`, at the latest version each of markdown-it's `dependencies` ranges
  allows; its `argparse` is for its command line, not in the bundle) and carries no notice of its own.
  `markdown-it.min.js.LICENSE` beside it holds each of the six packages' licence files whole, from its npm tarball,
  each checked against the registry's integrity: all MIT but entities, BSD-2-Clause.
- **Why:** one of the two common Markdown parsers for a browser (marked is the other), taken over marked because
  marked's time grows faster than the text on posts anyone can paste, and a post is rendered in every visitor's tab:
  no text made of Markdown's own constructs may make a tab wait much longer than a dense 64 KiB table does (raw HTML's
  own parse, in a Markdown post and in an HTML post alike, is under none of the bounds below: on a board anyone may
  post to a Markdown post's raw HTML is shown as text and an HTML post's source is parsed only when a visitor clicks
  Show Rendered; on the others it is a known limitation, `docs/limitations.md`).
  Measured 2026-12-13 in Playwright's WebKit 27.2, Chromium 160 and Firefox 162, through the page's own `render.js`
  (parse, render, DOMPurify, into a detached element; `tests/markdown_shapes.js`, 102 shapes): one set of six runs of
  the check under both renderers (REF, the `table rows` shape, ran 150 to 285 ms; the first Chromium run and the first
  WebKit run had both renderers in one page, the later runs a page for each). The slowest shape took this many times
  the `table rows` shape of the same run and renderer (a 64 KiB table of two cells a row, a dense table), with raw HTML
  kept and with raw HTML as text: Chromium 2.1 and 2.2, 1.6 and 2.7; WebKit 1.4 and 2.6, 4.9 and 2.8, 1.8 and 2.5;
  Firefox 2.5 and 2.5. The 4.9 is a run on a loaded host (load average 31) where the table itself ran low, 167 ms, and
  two shapes of the first renderer took 810 and 709 ms, about twice their time in the other runs (about 400 ms): `over`
  named them, and the rerun passed; `over` was empty in the other eleven. In the twelve rows, the slowest shape was
  lines of 49 nested `- ` then padded cells (the slowest post under the token cap) in seven, 99 nested `>` over lazy
  lines (the parse) in three, blocks of 99 nested `>` with a blank line between in one and a table of empty cells in
  one. The times move with the host's load, and the ratio to the same run's table does not always take that out: in the
  4.9 run above the table ran low while two shapes ran slow, so the ratio rose past RATIO (4); a run over RATIO is run
  again, and the rerun decides.
  marked 12.0.2, which it replaced, took over 1 s at 16 KiB on `**a ` repeated, 1.9 s on `- a` then lazy lines and 7.3 s
  on `*` and `_` ladders at 64 KiB, and threw a RangeError on `> ` or `1. ` repeated to 64 KiB (in Chromium, 19 or 20 of
  the 75 shapes the check had then were over its budget, by run). marked 18.4.1 grows faster than the text on two shapes
  anyone can paste: a list item followed by a long paragraph (WebKit, 2.2 s at 16 KB: at every line it tries its
  setext-heading rule again, which reads to the paragraph's end) and nesting (it reads each container's content again at
  each level: `- ` 32 times, then 32,000 lazy
  lines, took 2.2 s in WebKit and Chromium at 64 KiB, measured with a workaround of ours for the setext rule applied,
  so that is the nesting alone); upstream's fixes are open pull requests (#4219, #4334, #4377, #4383), none in a
  release. On this repo's six documents (`README.md`, `CLAUDE.md` and the four of `docs/`) markdown-it gives, after
  DOMPurify, the same number of headings, paragraphs, lists and items, code blocks, tables and rows, quotes, rules,
  links and code spans as marked 12.0.2 (Chromium, 2026-12-12), but for the quirks below. Loading and running it takes
  5 to 13 ms (marked 12.0.2: 3 to 12), its first render 4 to 5 ms, and 64 KiB of prose 4 to 6 ms in the page.
  What the check judges, and what it can't: the cost of each shape at the 64 KiB bound, which is what a visitor waits
  for, not its growth from 16 to 64 KiB (a linear time grows 4 times and a quadratic one 16; a gate on that was built
  and dropped, as it judged one to three shapes of 86 and the cost at the bound already judges them all). After the
  parse, the work that a post's Markdown makes is bounded by the two caps below, whatever its text; raw HTML's own parse
  is under neither, in a Markdown post and in an HTML post alike (the browser's parse of formatting tags rebuilds every
  one still open in each block: on a board anyone may post to a Markdown post's raw HTML is shown as text and an HTML
  post's source is parsed only when a visitor clicks Show Rendered; on the others it is a known limitation,
  `docs/limitations.md`). The parse is markdown-it's and
  linkify-it's own: the shapes are what was tried, not a proof, and the rescans that remain are capped by their own
  constants (100 levels of nesting, 65,536 padded cells for a table, 10,000 characters of linkify-it's `maxLength`).
  "Its time grows with the text" is what 102 shapes show, and a shape nobody listed can still be found; it then goes
  into the list, and gets a cap if no other fix is smaller.
- **What we use:** `markdownit({ html: html, linkify: true, breaks: true })`, its `parse` and `renderer.render` (what
  its `render` does in two steps), whose HTML goes through DOMPurify (`renderHTML` in `static/js/render.js`, a file
  of its own that `tests/markdown_shapes.js` loads too). Two instances, one for each value of `html` (the doc comment
  of markdown-it's `set` advises separate instances for separate configurations, not options changed on the fly),
  each made at the first post that needs it: `html: true` keeps raw HTML for DOMPurify to clean, as marked did, on a
  board only its owner may post to (`renderHTML`'s `rawHTML` is `true`), and `html: false`, on a board anyone may post
  to, shows it as text (markdown-it's `html_block` and `html_inline` rules check the option at parse time, so the text
  is escaped and the browser parses none of it; the shapes check runs every shape under each of the two, as the
  second has no HTML tokens and other rules run on `<`-heavy text, so the first is no superset of its cost (`html
  block, then lines`, one HTML block of 32,766 lines (`<div>`, then `a` 32,765 times): 7 ms with raw HTML kept, and as
  text one paragraph of the same lines, 32,766 elements: 339 ms in Chromium 160, one run): the two passed it in the
  three engines on 2026-12-13, above, but for two runs that named a shape over and passed when run again: WebKit's kept
  renderer in the run at 4.9 (host load 31; the rerun's slowest shape 1.8 times REF), and, among the first runs of this
  change (made by hand), the as-text renderer in Firefox (`> x 99, then lazy b`, 883 ms against REF 180 ms; the rerun's
  slowest shape 2.72 times REF);
  `linkify` links bare `https://`, `http://` and `ftp://` addresses and e-mail addresses (as `mailto:`), where
  marked's GFM autolinks also linked a bare `www.` address; a host with non-ASCII characters is linked too, punycoded
  in the `href` for `http://`, `https://` and `mailto:` addresses (an `ftp://` one is percent-encoded instead);
  `breaks` makes a line break a `<br>`. No plugins (`use`); two changes of ours. One is `md.linkify.add('//', null)`:
  linkify-it's `//` schema (a protocol-relative address, `//host.name`, which marked left as text) is removed, so a
  `//host` shows as text, as it does on the board today. Its validator matches up to `maxLength` (10,000) characters
  at every `//` and only then rejects one that follows `:` or `/`: `a` and `://a.b/` repeated took (markdown-it's
  parse, Chromium 160, Firefox 162, WebKit 27.2) 232, 541 and 1,184 ms at 16, 32 and 64 KiB in Chromium, 66, 152 and
  324 ms in Firefox, and in WebKit 36 ms at 4 KiB, 6.5 s at 8 KiB and 32 s at 16 KiB; at 64 KiB in Chromium `///a.b`
  repeated took 1,385 ms and `a@b.cohttp://a.b/` repeated 1,700 ms; without the schema all of them take 0 to 3 ms. The
  schema made 7 links in 1 of 3,200 real Markdown files, all pieces of one configuration example. The fix belongs in
  linkify-it (check the preceding character before the match); a report is drafted, not posted (`docs/limitations.md`,
  deferred).
  The other is one rule, `tokens_max`, added before markdown-it's own `table` rule through its public ruler API
  (`md.block.ruler.before`), which throws when the tokens made so far pass `TOKENS_MAX` (below); `maxNesting` and
  linkify-it's other options stay at their defaults. Each renderer is made once, at the first Markdown post that needs
  it, not when the page's scripts run: one that failed to load (an old browser, a blocked file) throws there, and each
  Markdown card shows as plain text (`buildMessage`'s catch) while the rest of the page works (blocking
  `markdown-it.min.js` or `render.js` was tried in the three engines: the Markdown cards, and the HTML ones for
  `render.js`, show plain and the board draws). `renderHTML` calls `parse`, then the renderer's own `render` on those
  tokens with the same `env`, so the text is read once.
- **The bounds:** `renderHTML` throws when a post makes more than `TOKENS_MAX` (150,000) tokens, or when the
  attributes of its parsed tokens and their children come to more than `ATTRS_MAX` (1 MiB: 1,048,576 UTF-16 code
  units, the `String(value).length` of each attribute value, an ordered list's `start` being a number), and that card
  shows its text as plain text, as if the renderer were missing (Copy gives the text only). Attributes are checked after
  the parse and before anything is rendered, and tokens as the blocks are read (the rule below) and again after the
  parse, so a cut post costs the parse, the walk (0.1 to 0.3 ms for 64 KiB in Chromium) and a throw: 4 to 60 ms in the
  shapes check, in the three engines (the same runs). Two bounds, as each sees what the other can't.
  - *Tokens:* the length of `parse`'s list (a paragraph is three tokens, a table cell three; inline parts are not
    counted). It bounds the block elements a post makes (the inline ones, links, emphasis and code, are bounded by the
    text), and DOMPurify's time follows the elements (a dense 64 KiB table, 32,766 elements: 5.4 microseconds each, 83%
    of its 215 ms in Chromium). markdown-it pads every row of a table to the width of its header and ends the table (the
    rows after it are text) once the cells it has padded, net of the cells that wider rows have over the header, pass
    65,536, so the cost is set by the header and not by the text: a header of 64 columns with rows of one cell is full
    at 1,040 rows, 3.4 KB (201,960 tokens, 679,000 code units of HTML, 67,700 elements), and passes `TOKENS_MAX` at 2.6
    KB (256 columns: 1.6 KB; 16 columns: 9.1 KB), so a limit on the text's size would have to sit under 1.6 KB, below
    what an ordinary document is. Three such tables in 10.2 KB made 2.04 million code units and held a tab 1.7 s in
    Chromium, 2.8 s in WebKit and 1.8 s in Firefox at 390 px (the post alone on a board, measured before the cap), and
    19 in 64 KiB are 3.8 million tokens, 864 ms of parsing in Chromium. The cap is a rule of ours (`tokens_max`), tried
    first at every block, so that a post of many tables stops at the block after the first padded one (without it the
    19 tables are parsed whole, 4 times the time of `table rows`; with it `renderHTML` cuts them in 26 ms in Chromium),
    and a check after `parse`, since one table's tokens come all at once; the HTML is then made from those tokens, not
    by a second parse. 150,000 lies above what real posts, nesting and a table of cells with text come to at 64 KiB and
    under what padding comes to: 3,200 real Markdown files of 2 to 64 KB (found on this host, 2026-12-12) made at most
    5,060 tokens (0.22 a character); the `table rows` shape makes 87,374 (1.33), a table of 20 cells a row 97,000, and
    lines of 49 nested `- ` and blocks of 99 nested `>` with a blank line between 129,037 and 129,042, which render
    (nesting makes about 2 tokens a character, about 131,072 at the bound; they are among the slowest shapes, and a
    known limitation, `docs/limitations.md`); a padded table is 201,960 at 3.4 KB (about 60 a character). A table of
    empty cells has no padding to stop it and makes more than nesting does: 148,420 tokens at 10,600 rows of 4 columns,
    under the cap (which lets 10,712 rows through), and a
    table of 64 columns 2.9 a character, which is cut past 50 KiB or so too; nobody posts one. 196,608 (3 a character)
    was weighed and not taken: in Chromium the slowest post under it (nested lists, then padded cells) took 533 ms,
    against 452 ms at 150,000 (`table rows`: 215 ms). Measured with the cap, in the page, three engines, 390 px, medians
    of three: every padded shape (1, 3 or 19 tables, an aligned one) shows as plain text in 37 to 118 ms, and the `table
    rows` shape, the 20-cell table, nested lists x49 and quotes x99 still render.
  - *Attributes:* markdown-it copies a link definition's address and title into every use of it, and the renderer
    writes them out and escapes them at each, so the output grows with the square of the text from few tokens: `[a]: /`
    and an address of 32,768 `x`, then `[a] ` 8,190 times (64 KiB) is 3 tokens (and 32,759 inline ones) and 268
    million characters of attributes and of HTML (parse 16 ms, render 8 ms in Chromium), which held a tab 0.7 to 1.1 s
    in Chromium and WebKit and 0.9 to 7.2 s in Firefox when only a bound on the HTML stood in the way (390 px, three
    runs, measured before this cap) and crashed Firefox on Copy. An `&` in the address, or a `"` or an `&` in the title,
    is worse, as each is escaped to five or six characters at every use (a `"` in an address is percent-encoded once,
    to three characters, when the address is parsed, and does not grow per use): Chromium's render ran 1.4 s and then
    threw `Invalid string length`, and reference images do the same. Counting the attributes before the render cuts
    every one of these variants in 3 to 8 ms in the shapes check (in the page, the card of plain text it leaves takes
    34 to 63 ms in Chromium and 37 to 49 in WebKit). A post that reuses no definition writes each address and title
    once, and makes the attributes of its table cells (17 characters of `text-align:center` on each of the at most
    50,000 cells the token cap allows: 850,000) plus up to three characters for each byte of its own text (an address
    is percent-encoded: a `{` is `%7B`, and each byte of a character outside ASCII is three characters too). A probe
    reached 883,582 (772 body rows under an aligned header of 64 columns, no text in the cells, then one link whose
    address is 14,186 `{`, in 64 KiB); among the check's shapes that reuse no definition and that the token cap lets
    through, the largest is a table of 42,404 aligned cells with no text, 720,868; real documents come to at most 19,156
    (99th percentile 1,590, the same 3,200 files). So 1 MiB lets through every such post the token cap does not cut. The
    slowest post just under it
    (a title of 100 `"` used 10,280 times: 1,048,560 characters, 6.5 million code units of HTML, 3 tokens; a use more is
    cut) took 308 and 316 ms in Chromium in two quiet runs, 1.5 times `table rows`, and 1.2 to 1.5
    times it in the three engines. A ratio of attributes to text would not do: quotes nested 99 deep with a blank line
    between come to 26 times their text in HTML and are only slow, while the references' 4,000 times is what held the
    tab.
  - `tests/markdown_shapes.js` loads `render.js` and draws each shape through its `renderHTML`, under each of its two
    renderers (raw HTML kept, and as text), so it has no copy of the options, the caps or the sanitizer, and lists each shape in the group of what it must do (`renders`, `tokens`,
    `attrs`): `over` names a shape that is slow, throws, or is cut when it should render, or is not cut when it should
    be, so the padded tables must be cut, the densest posts must render, and a cap that is too slack or too tight
    shows.
- **Quirks and pitfalls:**
  - No task lists: `- [ ] a` and `- [x] a` show `[ ]` and `[x]` as written (marked drew disabled checkboxes).
  - Strikethrough only as `~~a~~`, which is `<s>`; `~a~` shows as written.
  - A table's alignment is a `style` attribute (`text-align:left`). DOMPurify keeps it, and `OWN_COLOURS` doesn't
    match it (it looks for `color` and `background`).
  - A bare `www.` address isn't linked (linkify-it 6's `fuzzyLink` is off by default), and neither is `readme.md` or
    a bare domain; and a `//host` address is text whatever the host (`//example.com/a`, `//nas/share`, `//[::1]/x`:
    the `//` schema is removed, above).
  - Nesting stops at `maxNesting`, 100 levels, where a list takes two (its `ul` and its `li`): a post nested deeper
    renders up to the limit, without a throw. After a list that passes it, nothing is rendered, not even the
    paragraphs after it (`- ` 200 times, then paragraphs: 50 nested lists and no paragraph); after a quote that passes
    it, everything from the first line past the limit up to the next blank line is lost, shallower lines too, and the
    paragraphs after that show. Show Raw shows all of it.
  - A leading BOM isn't stripped (`# Title` after U+FEFF is a paragraph): `read_text` in `app.py` drops it.
  - A line indented by a no-break space or U+3000 is a paragraph, not a list item.
  - A link to a `javascript:`, `vbscript:`, `file:` or `data:` address shows as text, not as a link (its
    `validateLink`), but for a link to a `data:image/...` address of a GIF, PNG, JPEG or WebP picture, which it
    accepts and DOMPurify then strips of its `href`: an inert `<a>x</a>`. Only a picture (`![x](data:image/...)`)
    keeps a `data:image` address.

### Updating it

1. Fetch the new tarball from the registry into an empty folder and check it:
   `echo "sha512-$(openssl dgst -sha512 -binary markdown-it-X.Y.Z.tgz | base64 -w0)"` against the registry's
   `dist.integrity`. Extract it and treat it as data (copy files from it, run nothing).
2. Copy `package/dist/browser/markdown-it.umd.min.js` over `static/js/vendor/markdown-it.min.js`, put its `sha256sum`
   in `MARKDOWN_IT_SHA256` in `tests/test_page_load.py`, and the version in that test's name, the comment in
   `index.html` and this entry's heading.
3. Rebuild the licence file: the packages the bundle holds are the source map's `sources` (`node_modules/<name>/`),
   each at the latest version markdown-it's `dependencies` range allows. Fetch and check each tarball as in step 1 and
   write the file again: its three lines of preface, then for each package `==== <name> <version> (<licence>),
   <file name> ====`, a blank line and its licence file whole. The test's list of headings follows.
4. Run `tests/markdown_shapes.js` as its header says (a copy beside `markdown-it.min.js`, `purify.min.js` and
   `render.js`, its `DIR` set to that folder, through the Playwright MCP's `browser_run_code_unsafe`; to run one
   engine at a time, shorten `ENGINES`: the Playwright container's memory is limited, and a call over 300 s is
   aborted by the tool while its browser keeps running): `over` empty under both renderers (it names each row by its
   renderer) in WebKit, Chromium and Firefox (a shape whose 16 KiB run takes over a second is not run at 64 KiB, and
   `over` names it: that fails too), `cutByTokens` only the padded
   tables and the table of empty cells (the `tokens` group, which `over` fails when a cap doesn't cut them) and
   `cutByAttrs` only the reference shapes (the `attrs` group). A run on a busy host can meet a GC: run it again before
   calling a shape over.
   A shape still over is the reason this library was taken, gone: don't ship that version. If the new version fixes
   what a cap or the `//` removal works around (`docs/limitations.md`, deferred), take that part out of `render.js`,
   run the check again, and move each shape whose group no longer fits.
5. Render the repo's docs (`README.md`, `CLAUDE.md`, `docs/*.md`) with the old and the new version, each through
   DOMPurify as `sanitize` runs it, and read every difference: a quirk above that changed is written here and in the
   README.
