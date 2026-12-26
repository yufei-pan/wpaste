# Third-party code

What wpaste ships that it didn't write, why, what it uses of it, and what to watch for (the engineering rules,
"Dependencies"): one line for what is the industry norm, already on the target systems, or used only to develop; an
entry of its own for anything else (Brotli, filetype, foliate-js), and for markdown-it, whose reason for being here
(none of the check's shapes costs a tab more than four times a dense 64 KiB table, the check's gate; a list of shapes is
no proof, so the parse has a time limit too) has to be checked again at every update. The versions the test suite runs
on 2026-12-08: Flask 3.1.3, Werkzeug 3.1.9, gunicorn 27.0.1, pyotp 2.12.0, filetype 1.2.0, pytest 9.2.0; from 2026-12-12
Brotli 1.2.1, and from 2026-12-23 TSVZ 5.21.

## One line each

- **Flask** (`requirements.txt`): the web framework, the industry norm for a small Python web app; Werkzeug and
  itsdangerous (the session cookie's signing) come with it. `/message` reads its form with Werkzeug's own decoder
  (`werkzeug.sansio.multipart.MultipartDecoder`, which turns bytes into parts) and wpaste's own storing of the parts
  (`PostForm`), because Werkzeug's `FormDataParser` holds each text field, and each file up to 500 KB, in memory.
  `requirements.txt` asks for Werkzeug 3.1.9, the first that reads a part's header lines in linear time. The pitfall:
  given a piece that ends between the two dashes that close a form, the decoder (3.1.9) hands the last part one CR too
  many, so an upload whose size put that place at the end of a 64 KiB piece was stored one byte too long, every time;
  `PostForm` waits for the rest of the line there (a test cuts a form at every byte), a wait that goes once
  Werkzeug mends it. Reported upstream, by somebody else: https://github.com/pallets/werkzeug/issues/3285 (open on
  2026-12-25).
- **gunicorn** (`requirements.txt`): the WSGI server of the example unit, the industry norm; wpaste runs one worker
  (`gunicorn.conf.py`: its state is per process). We also use its `post_worker_init` hook: it reads the worker's thread
  count (`worker.cfg.threads`) for the app's held polls, and chains the worker's SIGTERM, SIGINT and SIGQUIT handlers
  (the worker installs them before it calls the hook, read in 27.0.1's `workers/base.py`, `init_process`) so a stop
  first ends every held poll; its `post_request` hook, which it calls in the request's own thread whatever became of the
  answer, ends a download's transfer (`Transfers`) and waits there for whatever is still to come from the client
  (`finish_request`; it asks the hook's `resp` for `headers_sent` and `should_close()`); its `post_fork` hook, which
  runs in the new worker before the app is loaded, holds glibc to two arenas there (`mallopt`, by the standard
  library's `ctypes`); and `environ['gunicorn.socket']`, the connection. The pitfall: gunicorn takes a setting from
  `gunicorn.conf.py`, then `GUNICORN_CMD_ARGS`, then its command line, each winning over the one before, so a
  `--threads` on the command line or in that variable wins over the file (and under 32 turns held polls and the count of
  transfers off).
- **TSVZ** (`requirements.txt`, 5.21 or later): our own tool (same author): the TSV-backed indexes and the board
  registry. The pitfalls: 3.39 loses the first row of a file that was empty when it opened it, as `open_for_rows`
  makes a missing one; before 3.39 a single-key delete came back after a reload, and the tombstones those versions
  wrote still reload as blank rows (CLAUDE.md, "TSVZ deletion"). It appends every change; wpaste has it write a file
  anew by `if index.dirty: index.rewrite(force=True)` (CLAUDE.md, "Compaction"), never by its options that do so by
  themselves (`rewrite_interval` and two more), which go away: 5.29 prints a warning for each (the suite's files that
  touch the indexes pass with 5.29 and print none, 2026-12-26). A row deleted in the moment of a rewrite can leave
  `dirty` false (5.21 and 5.29): its line then waits for the rewrite after the next deletion or start.
- **pyotp** (`requirements.txt`): TOTP codes for private boards, the usual Python library for RFC 6238. It is handed
  a timezone-aware time by wpaste's own doing: `right_code` makes one when given no time, and its callers give none (a
  naive one given would go through as it is; CLAUDE.md, "TOTP time"). 2.12.0, which the suite runs, refuses a secret
  under 112 bits once decoded; 2.12.4 (2026-12-03, the latest) refuses under 80 and warns under 128; wpaste's are 160
  (32 characters of base32), which both take. `requirements.txt` pins no version.
- **gzip** (standard library): compresses the text answers (`compress_answer`). Flask-Compress (1.26) was read and
  not taken: it needs brotli and backports.zstd, compresses a 206, answers gzip to `gzip;q=0`, and can't tell a post's
  bytes from a static file.
- **pytest** (`requirements-dev.txt`): the test runner, dev only, never shipped.
- **DOMPurify** 3.4.17 (`static/js/vendor/purify.min.js`, Apache-2.0 or MPL-2.0): sanitises a post rendered as HTML
  or Markdown before the board shows it, the industry norm for that (its npm package's one dependency is types only,
  `@types/trusted-types`). Run with the options of `sanitize` in `static/js/render.js`, each one's reason beside it.
  The pitfalls: its defaults keep a `<form>`, `popover` and `command`; and its own name prefix (`SANITIZE_NAMED_PROPS`, not used)
  puts nothing on what refers to a name, so our `uponSanitizeAttribute` hook prefixes both with the post's own id
  (`REFERENCES`), or two posts made from one template reach into each other, and a table of contents, a label and an inline SVG's arrowheads stop working. At an update the
  suite fails when the attributes it allows gain one of those that would let a post reach the page's controls. By hand,
  at an update or a change of `sanitize`, of `REFERENCES`, of `PAGE_CSP` or `POST_CSP` (`app.py`) or of a card's
  styles, on a throwaway server, in Chromium, WebKit and Firefox:
  - Posts on a board other than the logged-in one send nothing and press nothing of the page, cover none of it (their
    own card's buttons neither) and open nothing outside their card, and Log in and Settings send what was typed; the
    page's policy and `sanitize` each do that alone for a form.
  - An HTML report with headings, a table, a picture, an inline style, a table of contents, a link to `#top`, a label
    and its checkbox, and an inline SVG with a gradient, a clip and an arrowhead looks as it did before the change, its
    links jump to their places and the label ticks its box; posted twice, each copy keeps to itself.
  - An uploaded HTML file opened by its address, and by Open on a private board (`plugins/html`), shows what it holds,
    runs no script, sends no form, follows no `<meta http-equiv="refresh">` and loads no style sheet, font, picture or
    frame from the board or another site; through Open, a link with `target="_blank"` to another site opens in a new
    tab, where that site's scripts run; a video and a sound opened by their address play.
  - Send tapped before scripts.js has run keeps the text in its box.
  - A link in a post to the page's own address, path and all, ending in `#` and the id of one of its buttons (a bare
    `#id` gets the post's prefix and reaches none) leaves the focus on no button, and a click on that button still
    presses it (`dropAddressFocus` in `scripts.js`; no test covers it).
- **qrcode-generator** 1.4.4 (Kazuhiko Arase, `static/js/vendor/qrcode.min.js`, MIT): draws the QR code of a private
  board's TOTP secret at setup. The industry norm for that: one of the three most used QR code generators on npm
  that aren't a React component (in the week to 2026-12-07, `qrcode` 46.6 million downloads, `uqr` 12.4 million,
  qrcode-generator 10.8 million; `qrcode.react` had 17.0 million), with
  no dependencies (`qrcode` has three). The file is the package's `qrcode.js`, not minified whatever its name (the
  same bytes in 1.4.4 to 1.5.2, checked 2026-12-08); 2.x (2.0.4, 2025-08-07) exists and is not taken.

## Brotli 1.2.1 (2026-10-22)

- **Where and what we use:** `requirements.txt` (PyPI `Brotli`); `app.py` calls `brotli.compress(body,
  quality=BROTLI_QUALITY)` once per build of a board's list (`_build_list`: at most once per change of the board for
  each kind of visitor that may read it), from `COMPRESS_MIN` bytes: quality 9, the default window (`lgwin` 22) and
  mode (generic: text mode gave the same sizes on the list), and no shared `Compressor` (`compress` makes one per
  call). `list_response` sends it to a request that accepts `br`. Nothing else is brotli: the short list
  (`?limit`), the page, static files and plugin answers stay gzip.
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
  33 ms of it (median 33.2 and 33.5), gzip-6 23 (made in the build then), the JSON 2, and the rest, reading the posts'
  files and asking the plugins for buttons, about 13.5. A fetch that finds its list kept is in CLAUDE.md, List cache.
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
  at commit `78914aef4466eb960965702401634c2cb348e9b1`, unchanged but for four lines: two lines of `epub.js` (727, an
  SVG file's address: below, "A `blob:` document opened on its own"; 846, the links: below, "Links foliate-js leaves to
  the browser") and the one in each renderer that loads a chapter into its frame (`paginator.js` line 282,
  `fixed-layout.js` line 103: below, "No chapter's frame goes to a `blob:` address"); `vendor/zip.js.LICENSE` is the one
  file not from that commit (below, "Licences"). Only the reader page (`/p/preview/<id>` of an EPUB post) loads it, from
  wpaste itself: no CDN.
- **Why:** an EPUB is a zip of XHTML chapters, style sheets, pictures and fonts, laid out by its own rules (the package
  document, the spine, CFIs for a place in it, fixed-layout books); paging it needs a renderer far beyond a few hundred
  lines of our own. foliate-js is native ES modules with no build step and no dependencies of its own (it carries its
  own bundle of zip.js), 188,108 bytes for what an EPUB needs, MIT, and maintained (27 commits by author date from
  2025-06-10 to the pinned one, 2026-05-01; none since, checked 2026-12-08; the Foliate e-book reader ships it). The
  other candidate, epub.js, last released a stable version, 0.3.93, in 2022-02 (alphas of 0.5.0 until 2023-09), and
  needs a webpack build with jszip, core-js, lodash, localforage and more.
- **Licences:** foliate-js is MIT (`LICENSE`). `vendor/zip.js` is foliate-js's own rollup and terser bundle of zip.js
  2.8.22 (Gildas Lormeau, BSD-3-Clause), whose licence is `vendor/zip.js.LICENSE`, copied from the npm package
  `@zip.js/zip.js@2.8.22` (tarball
  `sha512-0KlzbVR6r8irIX2o3zvUlosBDef62VDl47oUfa1U/qgEs67h4/eGBrX/6HWa1RQbt+J6sAeVmtyFKbTHNdF8qQ==`, the same as
  foliate-js's `package-lock.json`): the bundle carries no notice of its own.
- **What is shipped (11 files, 188,108 bytes):** `view.js` (the `<foliate-view>` element) and what it reaches for an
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
- **What we use** (in `plugins/epub/static/reader.js`): `view.js`, `epubcfi.js`'s `collapse` (`collapse(cfi, true)`: the
  end of a range's CFI) and the four modules `view.js` would `import()` for an EPUB, all by `import()` beside the book's
  own download (`load`), so that a lost connection is told from a book that can't be read; then the `foliate-view`
  element: `open(file)` (reads the `File` as a zip: `makeBook`), `init({ lastLocation })`, `goTo(target)` (a section's
  index: the start, the first chapter in the reading order, by `book.sections[].linear`; or a resolved href: a link the
  reader follows), `goLeft()`, `goRight()`, `prev()`, `next()`, `isFixedLayout`, `renderer`, `language.direction` (the
  direction of the book's language, by which `view.js` lays the pages of a chapter that says none) and `book.dir` (which
  `goLeft()` and `goRight()` go by, and which the reader sets to `rtl` where the language's direction is that, in a
  reflowable book); of the book,
  `transformTarget` (its `data` event: every file of the book on its way into its URL, `detail.data` and `detail.type`,
  which the reader may replace by promises), `loadText(path)` and `resources.manifest` (META-INF/encryption.xml, and the
  type of each file it names, by its path, decoded), `sections[].resolveHref()`, `resolveHref()` and `isExternal()` (the
  links); its events `relocate` (`detail.cfi`, `detail.fraction`, and `detail.range`, the range of the page shown, which
  the reader may move: below, "A saved place that doesn't resolve"), `load` (`detail.doc` and `detail.index`, a
  chapter's document and its section), `link` (cancelable, `detail.href`, resolved: the reader goes there itself) and
  `external-link` (cancelable, `detail.href_`, the link's own `href`, which view.js itself would open: lines 360-361);
  and `renderer.setStyles([before, after])` (the reflowable renderer only); and, of a reflowable book, `renderer.snap`
  and each `sections[].load`, both replaced by the reader's own around them (below, "Only `next()` and `prev()` take the
  lock"). The renderers' two changed lines call `globalThis.wpasteFillFrame(this.#iframe, src)` and
  `globalThis.wpasteFillFrame(iframe, src)`, which reader.js defines (its `fillFrame`).

### Quirks and pitfalls

- **No script of a book runs, by two policies, not by foliate-js.** Each chapter is a document of the page's own origin
  (its frame's own, which the reader fills: below) in an `<iframe sandbox="allow-same-origin allow-scripts">`
  (`paginator.js` line 244 and `fixed-layout.js` line 86; a test pins both strings), so a script in it would run as
  wpaste. foliate-js says why it allows scripts: "`allow-scripts` is needed for events because of WebKit bug
  https://bugs.webkit.org/show_bug.cgi?id=218086" (`paginator.js` line 242); a review could not reproduce that bug in
  Chromium or Playwright's WebKit (2026-12-08), and it is unchecked on an iPhone. Chromium's console warns of it on each
  opening ("An iframe which has both allow-scripts and allow-same-origin for its sandbox attribute can escape its
  sandboxing"): the policies are the wall. The page's (`epub_csp` in `plugin.py`) has a `script-src` of a nonce made
  fresh for each answer, carried by the page's two scripts (`theme.js`, `reader.js`), and the modules reader.js imports
  carry it on, static imports and `import()` alike (checked in Chromium and WebKit, 2026-12-08). foliate-js's README
  asks for less: "It is therefore imperative that you use Content Security Policy (CSP) to block all scripts except
  'self'". With `'self'` a book could name any script wpaste serves by its URL, and it ran in its chapter's frame
  (wpaste's board script, theme.js, the reader and foliate-js themselves: checked 2026-12-08 in Chromium and WebKit,
  `hostile_book`, against the reader before 6ffdd02 added the nonce); with the nonce none of them runs. A worker can't
  start either (`worker-src` falls back to `script-src`): zip.js runs without one.
- **A `blob:` document opened on its own takes no policy, in Chromium and Firefox (one line changed):** a page of the
  book at a `blob:` address, the address pasted into a tab, ran the book's script as wpaste, with the reader's login
  (crbug.com/40053796; checked 2026-12-08, Chromium 159). The HTML standard has such a document take the policy of the
  page that made it, and a tab the reader opened on one with `window.open` did in WebKit (`hostile_book`'s notes); a
  pasted address's tab in WebKit, and Safari itself, are unchecked, and nothing here rests on any of them. So no file of
  a book is a page at its address: `onBookFile` in `reader.js` gives each its type on foliate-js's `data` event, which
  `createURL` in `epub.js`, the one place foliate-js makes a URL of a book's file but a media overlay's audio (which the
  reader never plays), dispatches before it builds the URL from what the event's detail then holds (a test pins both).
  With it no file of the hostile book ran as wpaste in a tab of its own, its address pasted there or opened by
  `window.open` (2026-12-25, Chromium 160 and Firefox 162). Playwright's WebKit 27.2 opens no pasted `blob:` address;
  opened by `window.open`, each chapter and each file its By address chapter names showed as text or as a picture there,
  but for `figure.svg`, whose `data:` address opens only a blank tab, and nothing ran (the same day). Until then the
  reader wrote a policy into each page's own bytes, and that left gaps in both. The rules:
  - an XHTML or HTML page goes as `text/plain`, its type on a line before it. Only `fillFrame` reads it as a page
    (`parsePage`), and no browser loads one by its address, as a book frames nothing (below). A page opened on its own
    shows its text;
  - an SVG file, a page or a picture (which an `<img>` takes as `image/svg+xml` alone), goes by a `data:` address: line
    727 of `epub.js` (`createURL`; upstream `const url = URL.createObjectURL(new Blob([newData], { type: newType }))`)
    makes one for that type and a `blob:` URL for every other. Opened on its own it belongs to no site: a script in it
    has no login, as on any site a link of the book opens. `fillFrame` takes an SVG page's text out of its address (the
    page's `connect-src` refuses a fetch of a `data:` one). foliate-js keeps one address per file, and that one serves a
    page and a picture alike, so a figure a book shows small and links to at full size (EPUB 3.3 has a linked document
    in the spine) shows and opens. The XML declaration is taken out: the address holds UTF-8, and Playwright's WebKit
    27.2 misread the letters of a drawing whose declaration named iso-8859-1 (2026-12-25; Chromium 160 and Firefox 162
    read them right). A drawing of 20 MB (an address of 33 million characters) loads in an `<img>` so in the three
    engines, and one of 5 MB takes 0.5 to 2.5 s, against 0.4 to 2.1 s by a `blob:` address (2026-12-25). Each use of a
    picture puts its address, the whole drawing, into the chapter (SVG files that name each other multiply), and
    Firefox's XML parser takes long over a chapter that holds a big one: 8 million characters 0.9 s, 16 million 4.4 s,
    34 million 17.5 s, where Chromium and WebKit take 0.7 s at most (2026-12-25, one `DOMParser` call). No `v` of the
    drawing is left in the address (`%76`): in a style sheet of a reflowable book the paginator takes a number before
    `vw` or `vh` for a length and rewrites it (`paginator.js` 657 and 658), after the address is in it, and `"vw1"` in a
    drawing is `%22vw1` in its address; the drawing then showed as nothing (2026-12-25, the three engines).
    `tests/test_epub.py` pins the line (`URL_LINE`);
  - any other file keeps its type when no script can run from a file of it (`INERT`), and goes as that type alone,
    without what the manifest writes after it, so that every browser reads the type that was checked. No file needs what
    goes: EPUB 3.3's one core media type with a parameter is `audio/ogg; codecs=opus`, and such a sound plays as
    `audio/ogg` (2026-12-25, the three engines); its style sheets are UTF-8 or UTF-16;
  - a playlist (HTTP Live Streaming) goes as plain text, by its type (`audio/mpegurl` and its other names) or, for a
    sound or video of another type, by its first line (`#EXTM3U`): a player may fetch the addresses a playlist names
    itself, whatever the page's policy says (Apple's players: unchecked on an iPhone);
  - a file of a type a browser could show as a document but no page of a book goes as plain text, which browsers show as
    text in a tab (checked 2026-12-08: XML, DTBook, PDF, JSON, OEB 1, no type); in the reader, a chapter of such a type,
    or of a type kept, shows as its text, or a picture, sound or video (`fillFrame`).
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
  chapter back from its `blob:` URL (the page's `connect-src 'self' blob:`), or, for an SVG page, takes its text out of
  its `data:` address. A page is parsed there by `DOMParser` (`parsePage`), into a tree that loads and runs nothing, and
  `stripBookControls` takes out of the tree what a book may not choose (below); then the frame's document is opened, its
  parser meets the book's policy, `no-referrer` and `x-dns-prefetch-control: off`, and a copy of the tree's root takes
  the place of the parser's (XML as `DOMParser` made it: namespaced attributes such as `epub:type`, `@namespace`
  selectors and empty elements as XML has them; HTML as its parser made it). A copy (`importNode`), not the tree moved
  (`adoptNode`): WebKit loads no `<source>` of an `<audio>` or `<video>` moved from another document (`readyState` 0,
  the player at 00:00). A picture, sound or video goes in its element, with no margin around it, and anything else as
  its text. Closing the document fires the frame's `load` the renderer waits for, after the chapter's pictures and style
  sheets have loaded. Checked 2026-12-09 in Chromium 159, WebKit 27.2 and Firefox 159: the document is in standards
  mode; a policy the parser meets holds over all the frame shows, and still once the chapter's root has replaced the
  parser's, where a `<meta>` policy put in by script does not (a style sheet named after it loaded in Chromium, its
  `@import` in WebKit); a frame's blank document fires its first `load` while it is put in the page, before the renderer
  listens (`paginator.js` appends the frame at 675, in `#createView`, and `load` listens at 256, called one after the
  other by `#display` with nothing awaited between; `fixed-layout.js` appends at 89 and listens at 92, in one
  synchronous run), so the renderer's one `load` is the closing's. The fill rests on that: an engine that fired the
  blank document's `load` later would give the renderer the blank document as the chapter, and the real one would go
  unheard (a blank chapter, with nothing in the reader to notice it). `srcdoc` would parse an XHTML chapter as HTML (its
  `epub|type` selectors and namespaced attributes lost). What it changes:
  - a chapter's document has the page's address (`document.URL`, its base), where a `blob:` one had its own, so a
    relative address foliate-js left as it was (a link, or a file the book lacks) names a path of the board's site. The
    book's policy refuses to fetch it (a picture, a style sheet, a form); what it can't stop is what the browser does
    at the reader's own act: a link opened in a new tab by a middle click or the menu's Open in
    New Tab (foliate-js takes only a click) goes to its own address: a link relative to the book (`chapter2.xhtml`,
    most of them) to a "Not Found" page (a blank tab before 2026-12-09, when chapters were `blob:` documents), a
    root-relative one (`/messages`) to that path of the site, shown with the reader's login (`GET /messages` answered
    200, the public board's list as JSON, even from a named board's reader: the path is the host's root; checked
    2026-12-09, Chromium and Firefox), `//host` to that host, and a link to a place in the chapter (`#end`) opens the
    reader again (the chapter's own `blob:` address before; checked 2026-12-09, Chromium and Firefox). Every write route
    of the board is a POST, so these are GETs, which change no post or setting beyond what any visit to the board does
    (a page load refreshes the login cookie, `/access` counts against the reader's IP in its rate limit,
    `ACCESS_RATE_LIMIT`, a GET of an expired post removes it);
  - a `blob:` document sent no referrer at all, whatever its policy (a local scheme); a document at the page's address
    sends what its referrer policy allows, which a book can set (`<meta name="referrer">`, a `referrerpolicy`
    attribute): a link it names, opened in a new tab, or a prerender hint, told the site the board's address and, when
    the book asked for `unsafe-url`, the reader's whole address (the post's id, the board's name). The parser meets
    `no-referrer` with the policy, and `stripBookControls` takes the book's own choice out of the parsed tree before
    the chapter goes live: every `<meta>` named `referrer` (any case) and every `referrerpolicy` attribute;
  - over plain HTTP, Firefox looks up the site of each link before it is clicked, as on any page, so a book would learn
    when it was read: the parser meets `x-dns-prefetch-control: off` with the policy, and the strip takes every `<meta
    http-equiv>` of the book, so none turns it on again. With it Firefox 162 looked up no name of a chapter's links, and
    without it did (2026-12-25, over plain HTTP, `MOZ_LOG=nsHostResolver:5`). Chromium has had no such look-up since
    version 114 (its anchor source);
  - `stripBookControls` takes out all else that no policy stops, so that a book asks nothing of any site but by a link
    its reader follows (the owner's pick of 2026-12-24, "Take them out (Recommended)"; until then a known limitation).
    With it, showing the chapters that hold frames and hints opened no connection to a logging site, and asked nothing
    of it or of the board (2026-12-24, the three engines; before, Chromium opened connections and sent the board a GET,
    and WebKit opened connections):
    - every frame (`<iframe>`, `<frame>`): Chromium opened a connection to the site of one that the policy refused, and
      a frame with a page of its own (`srcdoc`) had the reader's address and a referrer policy of the book's making. A
      frame of the book's own page was downloaded by Firefox for iPhone (above). Of 283 public books 8 frame anything,
      all of the W3C's tests (2026-12-24);
    - every `<link>` but to a file of the book, whose `href` foliate-js has made a `blob:` or `data:` address: a
      `prerender` hint sent a GET (to the board with the reader's login), a `preconnect` hint opened a connection, and
      `dns-prefetch` has a name looked up. In the 283 books every style sheet of the book's own is such a file; the
      others are metadata (`license`, `dc:source`), 35 style sheets the books lack and one of another site;
    - every `ping`: `default-src 'none'` stops a ping only where a browser applies the policy to pings, and Playwright's
      WebKit sent one from a chapter's frame (seen once, 2026-12-08; a framed page's, left-clicked, sent none on
      2026-12-09; Safari unchecked). With the page's address a chapter's relative ping names a route of the board (a
      ping to another site tells it the reader's address). The one seen was cookieless. The board refuses a ping
      (`only_our_script_writes`: it carries an `Origin` and can't carry `X-Wpaste`), so the public board, whose delete
      routes are open to anyone, does nothing for one either. The strip takes every ping out of a chapter;
    - every `<meta http-equiv>`: it speaks to the browser in the server's name, and no chapter needs one (its text is
      decoded by then, and `view.js` gives a root without a `lang` the book's; in 70 public books, 2026-12-24, the only
      ones were 42 of `default-style`, in two books, with a content type for the name of a style). Two are known to do
      harm. One can have WebKit send requests that no policy stops, with the reader's address in them (WebKit 27.2,
      2026-12-24; Chromium and Firefox sent none). And a refresh sends the chapter's frame to the reader's page (no
      address), to the board (a relative one) or to another site, and the page's `frame-src` refuses each, so Chromium
      put its error page in the chapter and Next and Previous did nothing (checked 2026-12-09 at 58f3adc in Chromium,
      with a one-off probe book, not kept, of five refresh chapters, XHTML and HTML: all five; WebKit and Firefox kept
      the chapter and paged on). Before 2026-12-09 a refresh to another site met the same refusal and error page in
      Chromium, and one with no address navigated the frame to its own `blob:` address again (neither checked: both
      follow from the page's `frame-src`, which those frames were under too). With the refresh taken out every refresh
      chapter shows and pages on, forwards and back, in Chromium, WebKit and Firefox (chapters 12 to 14 of the hostile
      book, all XHTML, are three of the cases: `hostile_book` in `tests/epub_books.py`).

    It is done on the parsed tree, where nothing loads, so no hint, link or frame of the book is live before the strip
    has run (a `<meta name="referrer">` met by a live parser before a `<link rel="prerender">` sent the hint with the
    reader's whole address, with no click, in 859e6ee, the fill before the parse-first change (dba9186): Chromium,
    2026-12-09). The strip takes its attributes from the root too, which `querySelectorAll` never matches: a `tabindex`
    counts there as on any element (below, "A tap on text that could take the focus was lost"). An attribute written in
    capitals in an XHTML chapter (`PING`) is no attribute of that name to any of the three engines, in an XML document
    (checked 2026-12-09) or in the copy in the frame (2026-12-21), so the exact names are enough. Checked in Chromium
    and Firefox with a logging server (no request carried a referrer, whatever the book set: a prerender hint, a link
    opened in a new tab by a middle click; 2026-12-09); Playwright's WebKit opens no tab by a middle click, so there the
    strip is checked by counting what is left in each chapter's document, outside `<template>` contents, which
    `querySelectorAll` doesn't enter (none; chapter 11's shadow root keeps an `<a referrerpolicy>` and a prerender link
    inside its `<template>`, inert);
  - an HTML chapter goes through the same parser path as an XHTML one, so two things the frame's own parser, which reads
    with scripting on, did differ: a `<noscript>` holds its content as text there, where `DOMParser` (scripting off)
    makes elements of it, whose `<link rel="stylesheet">` would apply (checked 2026-12-09, Chromium, WebKit and Firefox:
    a paragraph turned red), so each one's content is put back as text (`el.textContent = el.innerHTML`); and a
    declarative shadow root (`<template shadowrootmode>`) stays an inert `<template>` (nothing in it shows or loads; the
    frame's own parser attached it and showed it, and an XHTML chapter never had it). That is no limit of the reader's:
    a chapter of a valid book is XHTML or SVG (EPUB 3.3, "XHTML requirements": "MUST be an [html] document that conforms
    to the XML syntax"), where no browser makes a shadow root of a `<template>`, so no reading system shows one, and
    none of 283 public books has one (2026-12-25); the "Referrers in HTML" chapter of the hostile book (`hostile_book`
    in `tests/epub_books.py`) holds a noscript with a style sheet and a declarative shadow root to rerun these;
  - in a fixed-layout book a page of no colour of its own shows on white, as it did in its own document: Playwright's
    WebKit 27.2 left a filled frame transparent (Safari unchecked), so the page's black text showed on the dark page, in
    the dark theme (checked 2026-12-09, the svg-pages-fixed book's Chapter 2, 390x844), and `fillFrame` gives every
    frame of a fixed-layout book a white background (`#fff`; no change in Chromium or Firefox, where the page was white
    already). A page that can be dark (`color-scheme: light dark`, or a dark `@media` rule) then showed light text on
    that white. So the frame gets the light scheme, which its media queries follow in all three engines (CSS Color
    Adjustment 1, on embedded documents), and the page's root `color-scheme: light` (important, over the book's):
    Playwright's WebKit takes the colours of a `light dark` page from the device whatever the frame says (its emulation
    of a dark device; Safari unchecked). The root's line has a cost: a page that says dark alone, with light text and no
    background of its own, or with a dark background and no text colour of its own, can't be read (2026-12-25, the three
    engines; in Chromium and Firefox the line alone costs them; of 455 books at hand, none but the test books here
    names a `color-scheme`). Playwright's emulation of a dark device in Chromium answers the frames' media queries by
    the emulation, whatever the frame says, and `newContext` emulates a light device over a real preference, so check
    dark pages with a real one (Chromium `--blink-settings=preferredColorScheme=0`, Firefox `ui.systemUsesDarkTheme`
    = 1) and `colorScheme: null` in `newContext`;
  - an `xml-stylesheet` instruction before the root that names a style sheet of the book becomes a `<link>` in the page
    (only the root goes into the frame); any other instruction (an XSL transform, a sheet from elsewhere) goes.
    foliate-js gives a `blob:` URL to the `href` of the first leading instruction that has data and to no other (its
    loop ends after the one it replaces: `replaceWith` takes that one out of the document, so it has no next sibling;
    checked 2026-12-09 in Chromium, WebKit and Firefox with a chapter of two instructions, of which only the first sheet
    applied), so a second sheet keeps its own address, which the reader drops, and the reader keeps whatever instruction
    names a `blob:` sheet, in order (`styleSheetOf`). foliate-js also drops the space before the `href` when that
    doesn't come first (`type="text/css"href="blob:..."`), which a browser would ignore and the reader reads all the
    same (`PSEUDO`);
  - an SVG document that is a page of a reflowable book goes inside an XHTML page (`<html><body>`): the reflowable
    renderer lays a page out by its `body`, which an SVG document has none of. A fixed-layout book's SVG page is left as
    it is: its renderer shows it so (checked 2026-12-08, Chromium and WebKit);
  - an XHTML page with no `<body>` gets one, which takes what its root holds but the head: the reflowable renderer
    reads each chapter's body (`paginator.js`, `getDirection`), and without one Next and Previous stopped at that
    chapter until a reload; and it sizes the chapter's page by what the body holds (2026-12-25, the three engines). The
    `damaged` book's chapter 5 is one;
  - XHTML and SVG that isn't well-formed, or has another root, is read as HTML; an HTML page shows in standards mode;
  - every `srcset`, `sizes` and `loading` goes too (`BOOK_CONTROLS`), so a picture shows the file its `src` names,
    loaded before the renderer counts the chapter's pages. A picture the browser picked or sized after that moved the
    pages, and the reader could not make that good (measured 2026-12-21 and 22, Chromium 160, WebKit 27.2, Firefox 162):
    Firefox left a chapter's last pages out of reach, WebKit showed pictures at no size or half size, a page on a phone
    flickered, and a picture that loaded during a swipe undid it. `sizes` has a reason of its own too:
    `sizes="auto, ..."` has a browser style of its own, with or without a `srcset`, which draws a picture without
    `width` and `height` at 300 x 150 (checked 2026-12-22, the three engines). A `<picture>`'s `<source>` without a
    `srcset` is passed over, so its `<img>` shows; a sound's or video's `<source>` needs none. A page converted from the
    web often has a `srcset` that names files the book doesn't hold. The cost is a known limitation
    (`docs/limitations.md`). `preload` goes for the count of pages too: Firefox's `ResizeObserver` doesn't see a chapter
    grow (`paginator.js` says so where it waits for the fonts), so a video with `preload="none"` and no size, 300 x 150
    until played, grew when it was and left the chapter's last page out of reach (Firefox 162; WebKit counted the pages
    again). With no `preload` the video had its size before the pages were counted (Firefox 162 and WebKit 27.2,
    2026-12-22);
  - every `name` that is a property of a document (`close`, `body`, `documentElement`) goes, on an `<img>`, `<form>`,
    `<embed>` or `<object>`, and such an `id` on an `<object>`: under such a name the element answers for
    the document's own property in the frame's document (`<img name="close">` made `doc.close()` throw: the chapter
    never loaded, and Next and Previous then did nothing). An object's id answers alone, an image's only beside a name,
    the others' never, so other ids stay (`<img id="title">`: links and the book's styles go by them). The strip reads
    and removes attributes with `Element.prototype`'s own `getAttribute` and `removeAttribute`, as a form's control of
    that name answers for the form's method. `parsePage` also reads an HTML tree's root by `Document`'s own getter:
    there too a named element answers `.documentElement` in WebKit and Firefox (in WebKit an
    `<iframe name="documentElement">` was stripped and copied in place of its chapter). Chapters 18 and 19 of the
    hostile book rerun these (checked 2026-12-22, the three engines). Some names still stop a chapter (checked the same
    day): `name="querySelectorAll"` in an HTML chapter (foliate-js's loader can't load it, in WebKit and Firefox), and a
    form control named `localName` or `getBoundingClientRect` (paging stops at that chapter, in the three engines);
  - a copy wires the handlers it holds as a parse would (checked 2026-12-22, the three engines, with no policy): a
    `<body>`'s window handlers (`onload`, `onresize` and the others) go on the frame's window, and a copied `<source>`'s
    loading fires its handlers (a `<source>`'s `onerror`, an `<audio>`'s `onloadstart`); the two policies refuse each. A
    `<script>` element ran in none, even with no policy at all, and nothing in a `<template>` ran;
  - `parsePage` parses each page where the frame's own parser parsed it before (the frame's parser now reads only the
    policy, no-referrer and the look-up's meta that `fillFrame` writes), after foliate-js's Loader (`epub.js` 815) has
    parsed it, and the page's text is read back from its `blob:` URL once, or out of its `data:` address.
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
- **Fonts obfuscated by the IDPF algorithm** (`META-INF/encryption.xml`, `http://www.idpf.org/2008/embedding`): the key
  is a SHA-1 that `epub.js` takes from Web Crypto (`crypto.subtle`), which browsers give only to secure contexts (HTTPS,
  or localhost). Over plain HTTP at any other address `crypto.subtle` is missing: the book's `init()` threw, and the
  whole book failed to open (checked 2026-12-08 in Chromium and WebKit). `view.js` gives the book no SHA-1 of its own,
  and `makeZipLoader` isn't exported, so there the reader puts a `crypto.subtle` of its own, whose `digest` gives 20
  zeros: the XOR then leaves the font as it is, noise, and the text shows in the next font. zip.js looks for `importKey`
  and `deriveBits` in `crypto.subtle`, for a zip with a password, and does without them. Upstream has an open pull
  request with a SHA-1 of its own (https://github.com/johnfactotum/foliate-js/pull/135, open since 2026-05-05, looked at
  2026-12-25).
- **External links:** `view.js` opens a link to another site with `globalThis.open(href_, '_blank')` (no `noopener`)
  unless a listener cancels `external-link`, and counts any scheme but `blob:` as external, `javascript:` too. The
  reader cancels it and opens only `http:`, `https:` and `mailto:` links, with `noopener,noreferrer`.
- **Links foliate-js leaves to the browser, and the one line we changed:** it handles a click on `a[href]` only, so an
  SVG link by `xlink:href` and an image map's `<area>` would send the chapter's frame to their target: to another site
  or to the board, which the policy's `frame-src` refuses (Chromium then shows its error page in the chapter, and paging
  stops there). The reader takes them: an address outside the book opens as above; one in the book is followed when
  `book.resolveHref` finds it there; anything else does nothing. Upstream, `epub.js`'s Loader reads every `[*|href]`
  without an `href` as naming a file to load, an SVG link too: it loads the link's target (a chapter) as a resource and
  puts the `blob:` URL it made of it in the link's place, so the link's own address is gone from the chapter (reading it
  back from the chapter's source by position failed in HTML chapters, which the frame's own parser read otherwise than
  `DOMParser` does: `<noscript>`, a prefix bound to another namespace; the fill now has `DOMParser` read them, as the
  Loader does). Line 846 of the vendored `epub.js` reads `'[*|href]:not([href]):not(a)'` (upstream
  `'[*|href]:not([href])'`), so a link keeps its own address and pictures by `xlink:href` (`<image>`, `<use>`) still
  become URLs of their files (an SVG file's a `data:` one, which a `<use>` of the whole file doesn't draw: none of 6,244
  public files has one) (checked 2026-12-08 in Chromium and WebKit, 390 and 1280 px, by tap and by click: every link of
  the plain book, of the SVG-pages books (both layouts) and of the hostile book's Links chapter (its three SVG links and
  an image map's two areas) lands where it points; that chapter named other sites by `https:` addresses then, and
  9fea489 changed them to `http:` addresses on SITE: the check has not been re-run since). `tests/test_epub.py` pins the
  line (`LINK_LINE`).
- **A link followed at once meets the paginator's own move:** foliate-js goes to a link's target in the click, while
  the reflowable renderer may have a move of its own queued for the next frame: the scroll back to what the tap or
  click focused, or the snap at the end of a touch. Made at once, a link within its chapter did nothing. So the reader
  cancels `link` and goes a frame later.
- **A tap on text that could take the focus was lost:** what a tap focuses the paginator scrolls back to, a frame later
  (its `focusin` listener), to where that begins. A paragraph or a wrapper that a book gave a `tabindex`, the chapter's
  root too, can begin a page or more back, so a tap turned nothing or went pages back (Chromium 160, WebKit 27.2 and
  Firefox 162, the root's in the first two, 2026-12-22). So the reader takes `tabindex` out of each chapter
  (`stripBookControls`), and a tapped page turns at once: `go()`, below, holds the snap while a chapter loads, so the
  two can't each load one.
- **Only `next()` and `prev()` take the lock, so a second chapter can be loaded beside a loading one:** the snap at the
  end of a touch loads a chapter without looking at the lock, and `goTo` looks at it but doesn't take it, so either can
  start a second load, and the new frame takes away the one the first load waits on: a chapter skipped, or the paginator
  locked until a reload. A frame's delay on each tap would not stop it, as a chapter can take far longer to
  load: with a chapter of 60 pictures (0.7 to 0.9 s), a second tap 120 to 540 ms after the first locked it 10 times of
  16 in Firefox, 4 in WebKit and 2 in Chromium, and with each load held 1.5 s, of 26 sequences in Chromium 13 locked it
  and 6 more went a chapter too far (2026-12-22). Known upstream: https://github.com/johnfactotum/foliate-js/issues/149
  (the same cause), and the open, unmerged pull request https://github.com/johnfactotum/foliate-js/pull/179 (it drops a
  snap while a turn to another chapter runs; by its own words it "does not serialize every possible overlapping input").
  The guard is reader.js's: every turn and link goes through `go()`, which does nothing until the first page shows, nor
  while a chapter loads (`watchLoads`: from the paginator's call of a section's `load` until a frame after the document
  has loaded; a `load` that gives no file gets one, below). `renderer.snap` is replaced by one that goes through it too:
  the paginator calls it a frame after a touch's end, so a snap queued before a load started is held as well. A `load`
  that throws (the loader on a chapter it can't take, such as an HTML one holding an element named `querySelectorAll`,
  in WebKit and Firefox) gets the page that says this part of the book is damaged, as one that gives no file does
  (below): left to the paginator's own `catch`, it lost its place in the book, and after a page or so nothing turned
  (WebKit and Firefox). With the guard, no two touches, keys, bar buttons or links locked it or skipped a chapter, at a
  chapter's end or start, with the next one loading as it is, held 1.5 s, or holding 600 pictures (Chromium by touch
  input; WebKit and Firefox by taps and keys; 2026-12-22).
- **The fixed-layout renderer has no lock at all:** `fixed-layout.js` sets its index, then loads the pages and shows
  them (`goToSpread`), so two turns at once each showed theirs, and the one whose pages came later stayed: with the
  first turn's held back, pages 6 and 7 stood while the book was at page 10, and Next did nothing (2026-12-25, the three
  engines, at ed9480a). So in a fixed-layout book `go()` also waits for the promise of the turn before (`turning`); a
  reflowable book doesn't, as the paginator holds its lock 100 ms after a turn, in which the snap of a quick swipe must
  still come through.
- **A chapter, or a file a chapter uses, that the zip can't give** (a damaged entry) rejects its read, and with it the
  `load` of the chapter that needs it, which then showed the one before again; in the first chapter the book didn't open
  at all (the three engines, 2026-12-22). `onBookFile` gives foliate-js a line of text in the file's place, of the
  file's own type: "This part of the book is damaged and can't be shown." A chapter then loads without that picture or
  style sheet (as a picture, a sound, a font or a style sheet the line is nothing a browser can use), and a damaged
  chapter shows it. In a fixed-layout book a damaged page shows it in small type, and on a wide screen the page beside
  it is drawn small too, as the damaged one has no size of its own. The files that describe the book (`container.xml`,
  the `.opf`, `encryption.xml`, a display options file of Apple's or Kobo's) are read without `onBookFile`: a damaged
  one still shows that the book can't be shown. A damaged contents page shows only where it is one of the book's pages.
- **A chapter the zip lacks, or an empty one,** gives no file: `loadItem` answers `null` (`if (!str) return null`,
  before the `data` event, so `onBookFile` never sees it), and the paginator then takes the new chapter's index and
  keeps the old chapter on screen; in the first chapter the book didn't open. So `watchLoads` gives it a page of the
  reader's own with the same line, and the place kept there is that chapter's. In a fixed-layout book such a page is
  blank, or passed over beside another (`fixed-layout.js`, `#createFrame`: `if (!src) return { blank: true`).
- **A player's touches reach the chapter in some browsers:** the paginator hears the touches of each chapter's
  document, moves the page with them and snaps at their end, so a drag along a sound's or video's slider turned the
  page wherever the browser's controls let the touches through: Firefox's do (its `videocontrols.js` listens to the
  slider's touches without stopping them), and so does a touch on a video's picture. WebKit's controls stop the touches
  on their own parts (`_stopPropagationOnTouchEvents`, its modern media controls), and Chromium 160's sent none to the
  document from a button or the slider (real touches, 2026-12-22). The reader stops a player's touch events at the
  chapter's root (`onPlayerTouch`), before both listeners on the document. Chromium, its controls keeping their
  touches, took a sideways drag on them as "back" and left the book; `touch-action` on the player did not stop that,
  and reader.css's `overscroll-behavior: none` does, set wherever a finger can drag (`any-pointer: coarse`: on a
  laptop with a touchscreen the first pointer is the trackpad, and with `pointer: coarse` the drag left the book in a
  Chromium made to report such a laptop's pointers, 2026-12-22). Both axes: the page hides no overflow, so a drag down
  could bounce it in Safari and pull Chrome for Android into a reload of the book, and `none` stops both
  (developer.chrome.com/blog/overscroll-behavior; a headless browser shows neither).
- **A saved place that doesn't resolve shows nothing:** `init({ lastLocation })` with a CFI of a chapter the book
  doesn't have returns without loading a chapter (`paginator.js`, `goTo`), and one it can't parse is ignored, not
  always with a line in the console. The reader checks that a place was shown and opens the book at its start
  otherwise (checked with four kinds of bad place in both browsers). A place whose range covers no box opens the
  chapter at its start (`paginator.js`, `#scrollToAnchor`: `if (!rect) return`): a page of pictures alone can give one,
  from an element to the picture in it (`epubcfi(/6/2!/4/26,,/2)`, Chromium and WebKit) or from one picture to the next
  (`epubcfi(/6/2!/4/2,/22,/24)`, Chromium), so a reload lost the place. `onRelocate` then keeps the range's end
  (`collapse(cfi, true)`), and only then: a range with boxes is kept whole, since its end can be on a later page at
  another width (checked by reloads in Chromium 160, WebKit 27.2 and Firefox 162, 2026-12-22; Firefox lost no place
  without it either). After a turn within a chapter, a snap or a scroll the range reported is the one the paginator
  holds and goes back to when the screen is turned (`this.#anchor = range`, in `#afterScroll`; after a turn into another
  chapter it holds the 0 or 1 it went to, and after a reload the place it was given), so `onRelocate` moves that one to
  its end too; without that, a page of one picture or one player was lost when the screen was turned (Chromium and
  WebKit). A range collapsed in an element is read as the child at the range's offset, and only when that is an element
  (`uncollapse`), which at the start of a player with its `<source>` first is that source, with no box, so a reload
  opened the chapter's start: `onLoad` puts an empty text first in each player, which is no step of a CFI. A page on
  which the paginator sees nothing (no element wholly in view, and no text in an element it looks into: the middle of a
  tall empty box, or the text that runs past a box of a fixed height) gives the chapter's body, which opens at the
  chapter's start: `onRelocate` then leaves the kept place as it was, and sets the range the paginator holds to the last
  one with something on it, in the same chapter: left alone, a turn of the screen, or anything else that lays the
  chapter out again (a change of theme does: `setStyles` ends in `expand`), went to the chapter's start, and the kept
  place with it.
- **A place is as long as the book's ids:** a CFI holds the id of each element on its way, the package's spine included,
  whole, so a book chooses how long its place is, and a long enough one fills the site's `localStorage`: no other place
  was then kept, nor the board's theme (2026-12-25, the three engines). So `keepPlace` keeps none over `PLACE_MAX`,
  4,000 characters; the longest that the ids of 70 public books (IDPF's samples and 25 of Project Gutenberg's) allow is
  439 (2026-12-24, an upper bound from each page's tree).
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
- **zip.js runs without workers** (`configure({ useWebWorkers: false })` in `view.js`) and inflates with the browser's
  `DecompressionStream('deflate-raw')`: Chrome 103, Safari 16.4 (iOS 16.4) and Firefox 113 or later (MDN's compatibility
  data). The bundle has no codec of its own: its fallback, a WebAssembly codec, is a separate file
  (`core/streams/zlib-wasm/zlib-streams.wasm`) that foliate-js doesn't ship, and the page's policy has no
  `'wasm-unsafe-eval'`. `epub.js` asks for more: `Object.groupBy` and `Map.groupBy` (178 to 258), which Chrome has from
  117, Safari from 17.4 (iOS 17.4) and Firefox from 119 (MDN too). So in an older browser the book shows the reader's
  error line, and an entry compressed with Deflate64 does only when it is one of the files that describe the book (any
  other counts as damaged, above).
- **Not a stable API** (its README: "This library itself is, however, *not* stable. Expect it to break and the API to
  change at any time."): it is pinned to a commit, and an update reads the diff of every shipped file.

### Updating it

1. Clone github.com/johnfactotum/foliate-js into an empty folder and check out the new commit; treat it as data (copy
   files from it, run nothing).
2. Read the diff since `78914ae` of every shipped file, for everything under "What we use" and the quirks above (search
   with `grep -F` for `sandbox`, `crypto`, `globalThis.open`, `isExternal`, `a[href]`, `import(`, `<style`,
   `useWebWorkers`, `transformTarget`, `createURL`, `createObjectURL`, `[*|href]`, `touchstart`, `this.snap(`,
   `.load()`, `#anchor`, `uncollapse`, `focusin`, `Promise.reject`), and for the events and fields
   reader.js reads, by the lines that make them (`grep -F`; each matches in `78914ae`): `emit('load', { doc, index }`
   (`load`), `emit('relocate'` and `this.lastLocation = {` (`relocate`: `cfi`, `fraction`, `range`),
   `emit('link', { a, href }` and `emit('external-link', { a, href_ }` (`link`, `external-link`),
   `CustomEvent('data', { detail })` (the book's `data` event: `detail.data`, `detail.type`),
   `this.language = languageInfo(` and `documentElement.dir ||=` (`language.direction`, and the pages it lays),
   `getAttributes('href', 'id', 'media-type'` (`resources.manifest`: `href`,
   `mediaType`), and `export const collapse` (`epubcfi.js`) and `if (!rect) return` (what `onRelocate` keeps a range's
   end by, and why it does: an upstream that finds a range with no box makes that line needless). The update re-pins
   the digests itself, so a green suite says nothing about these names: a renamed one fails the reader in silence, and
   it is the diff read here and the browser check below that catch it. A new static import is shipped too; a new dynamic
   one is shipped when an EPUB reaches it. A file of the book that becomes a `blob:` URL anywhere but `createURL` (but
   for the media overlay's audio, `epub.js` line 454, which the reader never plays), or a `createURL` that no longer
   dispatches `data` and builds its URL from the event's detail, could be a page at its own address: stop there and
   change the reader first. So would a chapter loaded into its frame anywhere but the two load lines: search the clone
   with `grep -F` for `.src = src`, `src =`, `setAttribute(`, `['src']` and `??=` (in `78914ae` `.src = src` matches
   only the two load lines and `['src']` nothing; the others match other lines too: read every match), and for `srcdoc`
   (nothing matches it in `78914ae`), `location` and `createElement('iframe')`, and read every helper that takes the
   attribute's name as a variable (`replace(el, 'src')` in `epub.js` is one: it rewrites every `[src]`, a frame's too):
   a chapter's frame loaded by any of them would go to its `blob:` address again, which Firefox for iPhone downloads.
3. Copy the shipped files that come from foliate-js (all but `vendor/zip.js.LICENSE`: 10 today, and any module step 2
   found a new import of, which also gets its entry in `FOLIATE_SHA256` in `tests/test_epub.py`) over
   `plugins/epub/static/foliate/`. Print upstream's line (`grep -n -F '[*|href]' epub.js` in the clone) beside
   `LINK_LINE` (`tests/test_epub.py`): when they differ by `:not(a)` alone, change the line again
   (`'[*|href]:not([href])'` becomes `'[*|href]:not([href]):not(a)'`); when upstream changed it otherwise, read its
   Loader again first. Print the line that makes a file's URL (`grep -n -F 'const url = URL.createObjectURL(new Blob('
   epub.js`) beside `URL_LINE`: when it still makes a `blob:` URL of every file, whatever its type, change it again.
   Print upstream's load lines (`grep -n -F '.src = src' paginator.js fixed-layout.js` in the clone) beside
   `FILL_LINES`: when each is still the frame's `src` set to the chapter's address, change it again (`this.#iframe.src =
   src` becomes `globalThis.wpasteFillFrame(this.#iframe, src)`, `iframe.src = src` becomes
   `globalThis.wpasteFillFrame(iframe, src)`, the indentation kept); when upstream loads a chapter otherwise, read both
   renderers' `load` handling again first. The order is the rule an update can break: each renderer puts the frame in
   the page, then adds its `load` listener and calls `fillFrame` in the same synchronous run, and `fillFrame` closes the
   frame's document later (it waits for the chapter's file); the frame's blank document fires its own first `load` as it
   is put in the page, before the listener exists, so the one `load` the renderer hears must be the closing's. If
   `vendor/zip.js` changed, take its version from foliate-js's `package-lock.json` and replace `vendor/zip.js.LICENSE`
   (the licence file only: the bundle came with the copy above) by that version's licence from its npm package. Update
   this entry (commit, date, size) and, in `tests/test_epub.py`, the files' sha256 (recompute each from the files as
   they stand in the tree after the four lines are re-applied: `sha256sum`) and the dynamic imports left out
   (`test_the_vendored_library_is_whole`), the hook (`test_the_book_files_pass_the_readers_hook`), the load lines
   (`test_no_chapter_frame_is_sent_to_a_blob_address`) and the frames' sandbox (`test_the_frames_sandbox_is_pinned`).
   Run the suite (CLAUDE.md, "Commands").
4. By hand: no script in the repo does it, and the browser run is the maintainer's, by hand or with a driver of their
   own (a browser's own network and navigation log, or Playwright's `framenavigated`, shows what the checks below ask
   for). Check the reader in Chromium and WebKit at 390 and 1280 px, in Firefox at 1280 where it can run (the media
   books need Firefox too, at both widths) and in Firefox for iPhone on a phone, with the app served under gunicorn with
   its access log on (`gunicorn --access-logfile - app:app`.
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
   the book writes them all as http: addresses but Reports' https: ones, so a plain-HTTP server of your own that logs
   each request's `Referer` sees them) and post the books to the board, with a real book: Pride and Prejudice, Project
   Gutenberg #1342, its EPUB3 with images (https://www.gutenberg.org/ebooks/1342.epub3.images; 24.8 MB on 2026-12-08).
   Passing:
   - no chapter's frame goes to a `blob:` address while every book is read through: the browser's navigation log, or
     Playwright's `framenavigated`, shows none, and no download starts;
   - the plain, second, fixed-layout and real books open and page by tap, swipe and keys, and keep their place; the
     plain book's three links (to its chapter's end, the next chapter, and by an SVG link the last) land there by a
     tap and by a click; a tap on the right third of a chapter's last page turns to the next chapter and the bar's Next
     then turns on, and the same back by a tap on the left third of its first page; in the plain book's third chapter,
     whose numbered paragraphs have a `tabindex`, each tap on the right third turns one page, near the top of a page too,
     on a paragraph that began on the page before (real taps, 390 px; with `'tabindex'` out of `BOOK_CONTROLS`, such a
     tap goes a page back, and one on a numbered paragraph that begins on its page turns nothing, the three engines,
     2026-12-22);
   - the Arabic book (`arabic.epub`: its language alone says which way it reads) turns to its next page by the left arrow
     key, a tap on the left, a swipe to the right and the bar's left arrow (without the language line of `start` all but the swipe
     go back; 2026-12-25, the three engines);
   - in Firefox for iPhone (on a phone, the app reached at the LAN address above) the same books open, page and keep
     their place, and no download starts;
   - both SVG-pages books show every page and turn from the first to the last and back, their first page green (its
     style sheet), its picture drawn and its SVG link followed to the last chapter, whose box under the heading is green
     (with the `.replace(` of `epub.js` 727 taken out, the reflowable book shows no box; 2026-12-25, the three engines);
     their second chapter shows the third page as a small picture, whose link opens that page (with the SVG pages of the
     reading order sent as text again, as `onBookFile` did before 2026-12-25, the picture is broken), and a picture
     whose declaration names iso-8859-1, which reads "café naïve" (without the `.replace` of `onBookFile` that takes the
     XML declaration out, WebKit reads it wrong; 2026-12-25, the three engines); the xml-stylesheet book's marks are
     green in its first four chapters, the fifth's in the book's colours;
   - both media books (`media.epub`, `media-fixed.epub`), in Firefox too, at 390 and 1280 px: every picture a chapter
     names has its `src` file's `naturalWidth` (10, or 200 for a tall one; one that takes the 300 px file of a `srcset`
     or a `<picture>` has another), the one with `sizes="auto, 50vw"` is drawn 10 px wide, every sound and video loads
     (its player shows the duration; `readyState` 4, the one-frame video of the Players page 2 or more) and the line
     `#root-mark` is green; in the reflowable book the
     XHTML and the HTML chapter each page on to "The end of the chapter." and back, the link at the start lands on the
     titled picture, drawn 40 px wide, and a reload on a page that shows one picture alone comes back to it; in the
     fixed-layout book the picture file shows whole, with no white edge, and the SVG page shows the same pictures and
     players. Each part but `#root-mark` can fail, with one change to `reader.js` (checked 2026-12-22, Chromium 160,
     WebKit 27.2, Firefox 162): with `'srcset', 'sizes', 'loading'` out of `BOOK_CONTROLS`, Chromium shows the 300 px
     files, WebKit and Firefox show pictures broken, and Firefox ends the XHTML chapter before that line; with
     `'sizes'` alone out, the `sizes="auto, 50vw"` picture is drawn 300 x 150; with `doc.adoptNode(parsed)` for
     `doc.importNode(parsed, true)`, WebKit loads no `<source>`'s sound or video; without `body.style.margin = '0';`,
     the picture file is cut by 8 px; without `el.localName === 'object' &&`, the titled picture loses its id, and the
     link and its style with it; with `keepPlace(cfi)` in `onRelocate`, Chromium and WebKit reopen a page of one
     picture alone at the chapter's first page, at 390 px (at 1280 every page's range has a box, so there the reload
     passes either way);
   - the reflowable media book's last chapter, Players, at 390 x 760, in the three engines, each part with the one
     change that makes it fail (checked 2026-12-22, Chromium 160, WebKit 27.2, Firefox 162):
     - a drag along the sound's player leaves the page where it is, and a swipe that starts beside it turns it.
       Playwright drags by touch in Chromium only (CDP `Input.dispatchTouchEvent`), whose controls keep their touches,
       so dispatch `touchstart`, `touchmove`s and `touchend` at the player in each engine, on the fixed-layout book's
       first page too, and in Chromium also drag for real over the video's picture. WebKit has no `new Touch()`: in each
       engine a plain `Event` of each type that bubbles (`bubbles: true`), with `touches` and `changedTouches` defined
       on it, does (or in WebKit `document.createTouch` and `createTouchList`). Without `onLoad`'s
       `addEventListener(type, onPlayerTouch` line each of these drags turns the page;
     - in Chromium, with the board opened and then the reader's address in the same tab (the board's Open makes a new
       one, which has nowhere to go back to), a real drag to the right from the sound's play button stays in the reader;
       without reader.css's `overscroll-behavior: none` it goes back to the board;
     - on a phone (no headless browser does either), a drag down on a fixed-layout page, the bar, a player or the error
       line neither bounces the page (Safari) nor reloads the book (Chrome for Android);
     - on the sound's page, reached by Next, a turn of the screen (760 x 390) shows the player whole, and so does a
       reload. Turn the screen before the reload, or after Previous and Next: right after a reload the paginator holds
       the place it was given, and the turn's control can't fail. In Chromium and WebKit, without `player.prepend('')`
       the reload opens the chapter's start, and without `range.collapse(false)` the turn loses the player (Firefox lays
       the chapter out so that both pass anyway);
     - two pages on, the middle of the tall empty box, a reload opens the sound's page; without `!nothing` in
       `onRelocate`, Chromium and WebKit open the chapter's start. On that middle page, a turn of the screen (760 x 390)
       shows the sound's page too, and so does a change of theme; without the two lines that move the range there
       (`range.setStart`, `range.setEnd`), each shows the chapter's start (2026-12-25, Chromium 160 and WebKit 27.2;
       Firefox 162 goes to the sound's page either way);
     - on the video's page, play the video and go on: "The end of the players." is reached. With `'preload'` out of
       `BOOK_CONTROLS`, Firefox never shows it;
   - in Chromium at 390 x 760, the Players chapter's second page, reached by Next from its first, shows the sound's
     player, and a tap on its play button plays it; with `overflow: hidden;` put back into reader.css's `body.reader`,
     the page is blank there and the tap does nothing (Chromium 160, 2026-12-22: look at the painted page, as the
     player is in its document either way; Playwright's headless WebKit paints no player past a chapter's first page,
     whatever the reader does);
   - the page itself can't scroll (`document.scrollingElement`'s `scrollWidth` and `scrollHeight` are the window's) at
     320 x 568 and 844 x 390, with a long file name, the error line or a fixed-layout book, nor at 240 x 320, where
     the bar scrolls on its own;
   - the damaged book (`damaged.epub`) opens on a page that says it is damaged (its first chapter is not in the zip) and
     reads on to its end by Next and back again, chapter 2 with a broken picture and no style sheet, chapters 3
     (damaged) and 4 (not in the zip) as one such page each, from which a tap on the left third goes back a chapter, and
     chapter 5, which has no `<body>` and shows its text all the same, and a reload on it opens it again; a reload on
     chapter 4 opens chapter 4. Without the `.catch` in `onBookFile`, chapter 2 is such a page too; with `return src;`
     for `return src || damaged;` in `watchLoads`, the book doesn't open; without the lines of `parsePage` that give a
     body to a page with none, Next and Previous stop at chapter 5 (2026-12-25, the three engines);
   - the slow book (`slow.epub`: its second chapter's 600 pictures take a second or more to load), at 390 px: on the
     first chapter's last page (reached by Next), two taps on the right third 100 to 500 ms apart land on the second
     chapter's first page, and a tap, a key and the bar's Next then each turn; the same for a tap and then a swipe
     (Chromium: CDP), back on that page by Previous. Without `watchLoads()` in `start` the reader stops turning until a
     reload, in Chromium and WebKit at most tries and in Firefox at some, so try several (2026-12-22);
   - the broken book shows the error line and Download, the encrypted one its own line; the AES-font book opens; the
     obfuscated-font book opens on a secure origin (https, or `http://localhost`), its digits drawn as squares, and over
     plain HTTP at another address too, its digits drawn as digits (without the reader's `crypto.subtle` it shows the
     error line there; 2026-12-25, the three engines);
   - a book that doesn't load says so: with the book's address refused, answered with an error status or reset in the
     middle of the file, or with a module of foliate-js refused (`view.js`, `epubcfi.js`, `epub.js`, `paginator.js`),
     the reader shows "This book couldn't be loaded. Reload the page to try again.", and a reload with the connection
     back opens the book (2026-12-25, the three engines; before, the line that a book can't be shown, or "Opening…" for
     ever). A file cut short by a connection closed as if whole is a broken book to Playwright's WebKit (Safari
     unchecked);
   - in the fixed-layout book of ten pages (`fixed-layout-10.epub`), at 1000 x 700 and 390 x 760: Next twice; then, with
     the next two sections' `load` each wrapped to wait 500 ms first, three Nexts within 120 ms turn once, to the page
     that `renderer.index` names, and a Next after that turns once more. Without `turning = true;` in `go`, at 1000 x
     700 pages 6 and 7 stay while `renderer.index` names page 10, and Next does nothing; at 390 x 760 page 4 shows while
     it names a later page (6 or 8, by when the third turn lands), and a Next then shows page 5 (2026-12-25, the three
     engines);
   - a chapter with a refresh (the hostile book's chapters 12 to 14: to another site, with no address, by a relative
     address) shows, and Next and Previous turn on past it and back: the reader takes the refresh out
     (`stripBookControls`); left in, Chromium puts its error page in the chapter and the buttons do nothing;
   - nothing of a book runs: not the js-control book's post, not the SVG pages' scripts and handlers, and not the
     hostile book, whose every chapter shown and each link and button pressed (each ping link by a middle click too)
     leave no mark of a script in any frame (no `wpHostile`), no page of another site in a chapter, and the reader is
     still on the book;
   - an HTML chapter reads as the fill makes it, which differs from what the frame's own parser made in one place (the
     hostile book's Referrers in HTML): its declarative shadow root shows nothing and loads nothing (an inert
     `<template>`, as in any XHTML chapter); its `<noscript>` holds its markup as text, as the frame's own parser makes
     it, which a browser with scripting on doesn't show, so its style sheet doesn't apply (the paragraph
     `#noscript-mark` is not red);
   - a fixed-layout page with no background of its own (the svg-pages-fixed book's Chapter 2), in the dark theme, shows
     black text on white in Chromium and WebKit (Playwright's WebKit left a filled frame transparent: `fillFrame` gives
     a fixed-layout book's frame a white background), and in the light theme white, as before 2026-12-09, when chapters
     were `blob:` documents; so does its last page (Chapter 6), which says it can be dark, with the device light or dark
     and the theme light or dark;
   - the book of dark pages (`dark-fixed.epub`), with the device light or dark and the theme light or dark: every page
     but the sixth and seventh is readable (dark alone, with light text and no background, or with a dark background and
     no text colour: the root's `color-scheme: light` costs them, though Playwright's WebKit shows the sixth so without
     it too). Without that line, the same WebKit shows the second to fourth white on white on a dark device; without the
     frame's `colorScheme: 'light'`, the fifth (no scheme named, a dark rule for the text) is light on white on a dark
     device. In Chromium and Firefox set the device's scheme really (`--blink-settings=preferredColorScheme=0` at
     launch; the preference `ui.systemUsesDarkTheme` = 1) and pass `colorScheme: null` to `newContext`: left out, it
     emulates a light device over the preference, and the dark queries never match. So set, Chromium 160 and Firefox
     162 showed, in both reader themes: as shipped, every page readable but the sixth and seventh; without the root's
     `color-scheme: light`, all nine; without the frame's `colorScheme: 'light'`, the third to seventh unreadable.
     Playwright's WebKit has only the emulation (2026-12-25);
   - no request carries a referrer, whatever the book sets: with SITE at a logging server of your own, a link opened in
     a new tab by a middle click (Chromium and Firefox; Playwright's WebKit opens no tab by one, so there only the last
     check of this item, the query on each chapter's document, is made) of the hostile book's Referrers and Referrers in
     HTML chapters (a `<meta name="referrer">` before a hint, `name="REFERRER"` in the HTML chapter; a `referrerpolicy`
     on a link and on a hint; a link by a relative address, which resolves to the board's `messages`) is logged without
     a `Referer`; and, once each chapter is shown, its document holds no ping, `referrerpolicy`, referrer `<meta>`,
     `<meta http-equiv>`, frame, or link but to a file of the book, outside `<template>` contents
     (`querySelectorAll('[ping],[referrerpolicy],[srcset],[sizes],[loading],meta[name="referrer" i],meta[http-equiv],`
     `iframe,frame,link:not([href^="blob:"],[href^="data:"])')` gives none in the frame's document, in WebKit too);
   - the showing of a chapter reaches no site: with SITE at a logging server of your own that logs connections too, no
     chapter of the hostile book opens one or asks for anything, there or of the board; the chapters Frames and hints
     (22 and 23) keep their own style sheet (the paragraph `#own-mark` is green); and with the app and SITE served over
     TLS (a self-made certificate will do; a report goes to no http: address), Reports (20 and 21) send none (2026-12-24
     and 25, the three engines). Over plain HTTP, a Firefox launched with `MOZ_LOG=nsHostResolver:5` logs no look-up of
     the name of a chapter's link (make one with a name of its own); without the `x-dns-prefetch-control` meta of
     `fillFrame` it does (2026-12-25, Firefox 162);
   - in Chromium and Firefox, each chapter's address (the hostile book's, and an SVG page's, a `data:` one: the address
     `fillFrame` was given, which an init script can record; `reader.js` assigns `globalThis.wpasteFillFrame` when it
     runs, after init scripts, so there is nothing to wrap before: the init script defines the property as an accessor
     instead, whose setter keeps a wrapper of the function `reader.js` assigns, and the wrapper does
     `frame.setAttribute('data-wp-url', url)` before calling it; the frame's own document is not at that address),
     opened while the chapter is shown (foliate-js revokes it when it leaves it) in a tab of its own both ways, pasted
     into a new tab and by `window.open(address)` run in the reader page's own console (a pasted address's tab can't
     fetch the board, so a fetch attack looks dead there alone), and likewise each file the By address chapter names (an
     init script that wraps `URL.createObjectURL` has their addresses; `figure.svg`'s is its `<img>`'s, a `data:` one):
     a page shows its text, a picture itself, the playlist `typed-list.ogg` its text, and nothing is asked of SITE. A
     `data:` address is the one that runs a script of the book, as a page of no site (`self.origin` is `null`;
     `window.open` opens none). In Playwright's WebKit, which opens no pasted `blob:` address, by `window.open`: each
     chapter and file shows as text or a picture, but for `figure.svg`, whose `data:` address opens only a blank tab,
     and nothing runs (2026-12-25, WebKit 27.2);
   - through all of it the access log shows no request but the reader's own (its page, scripts and style sheets, the
     book's file, and the browser's own `/favicon.ico`: the page declares no icon) and what you opened yourself in a
     tab, the tab the Links chapter's SVG link to the server's root (`svg-top`) opens included (a GET of `/` and what
     that page fetches, no `Referer`, no write), and what the script of a `data:` page run in a tab sends
     (`figure.svg`'s posts, which a page of any site can send too; on this check's named board they are refused for want
     of a login); and, of the book's, only one kind of GET, of the board's list with the reader's login, no `Referer`
     and no write: a link of the book opened in a new tab by a middle click (`?relative-link` and `?html-relative-link`:
     the relative links with a `referrerpolicy` in those two chapters, the ones the run middle-clicks; any other
     relative link of the book that is middle-clicked, such as `chapter1.xhtml#top`, logs a GET that answers 404). No
     request for `/static/css/style.css?xml-stylesheet` (the `@import` of the xml-stylesheet book's fourth chapter), and
     no other write route. The board's state alone can't tell: the ping Playwright's WebKit sent from a chapter's frame
     (seen once, 2026-12-08; a framed page's, left-clicked, sent none on 2026-12-09; Safari unchecked) carried no
     reader's cookie, which a private board refuses for want of a login, not by any policy (the reader now drops every
     ping of a chapter). And the board keeps its posts and settings, and the reader its login.
   A copy of the reader without the hook (its `view.book.transformTarget.addEventListener('data', onBookFile);` line
   removed, not the guard before it, which would leave the hook live) shows the hostile book's attacks live in Chromium,
   in the tabs of its files (checked 2026-12-08, and 2026-12-09 with `fillFrame`, whose frames still have the policy the
   parser meets first: nothing ran in the reader); in the reader each chapter then shows as its source text, as a
   chapter of the hostile book is a page only by the type line the hook writes. `figure.svg`'s tab is not one of the
   live ones: line 727 of `epub.js` gives an SVG file a `data:` address, off the board's origin, with the hook or
   without it (2026-12-25). Without the hook `typed-list.ogg` keeps its type, and in its tab Chromium's player asks
   SITE for what it names (a SITE on a private address it then refuses, after connecting; 2026-12-25, Chromium 160).
   A copy that keeps the hook, with the `<meta>` policy and no-referrer that `fillFrame` writes replaced by a `<meta>`
   that says nothing (the document needs a root to replace), and with the reader page under `default-src * data: blob:
   'unsafe-inline' 'unsafe-eval'` (`preview` in `plugin.py`; an answer with no policy gets the plugin door's default)
   shows what the hostile book's Copied in chapters (16 and 17) are for: their handlers (a `<source>`'s, a `<track>`'s,
   an `<audio>`'s, the `<body>`'s window handlers and, on a click, the root's `onclick`) post to `delete_all` and
   `message`, and their sources, poster and track are asked of SITE and of the board (checked 2026-12-25, the three
   engines; Playwright's WebKit loads no track, and `onpageshow` fired in Chromium alone). Their `srcset` pictures and
   `<picture>` sources are asked for, and their `<img>` handlers run, only with `'srcset'` taken out of `BOOK_CONTROLS`
   as well (checked in Chromium). The book's other chapters attack too, and `delete_all` takes the book with it: post it
   again before each engine's run, or answer the board's writes with a failure in the browser. As shipped, those
   chapters run nothing and ask for nothing (the same day, the three engines). With the strip's loop over names taken
   out, Next from chapter 17 leaves chapter 18 unloaded, and Next and Previous do nothing from there (the three
   engines); so it is with `object` or `embed` out of the loop's selector, or with `el.getAttribute` or
   `el.removeAttribute` for `Element`'s own (the form's controls answer for them); and with `.documentElement` for the
   getter, WebKit and Firefox fail so on chapter 19.
   A copy with the one call of the strip removed (`if (parsed) stripBookControls(parsed);` in `fillFrame`) shows what it
   is for: on a private named board, with SITE at a logging server of your own, a link opened by a middle click in the
   hostile book's Referrers and Referrers in HTML chapters sends the reader's whole address as its `Referer`, to the
   site and to the board, in Chromium and Firefox (a meta in either case, and `referrerpolicy` by an absolute and a
   relative address); the reader as shipped sends no `Referer` (checked 2026-12-09, Chromium 159 and Firefox 159;
   Playwright's WebKit opens no tab by a middle click). In that copy the chapters Frames and hints (22 and 23), each
   opened in a browser of its own, open a connection to SITE, with no request, in Chromium and WebKit, and none in
   Firefox (2026-12-25), and in WebKit, over TLS, the reports go out. That copy lacks the strip's loop over names too,
   so Next stops at chapter 18: reload, and `document.querySelector('foliate-view').goTo(19)` in the console shows
   chapter 20, from which Next goes on. The chapters' prerender hints are no check of the referrers: Chromium sends a
   document's first hint only, so only a chapter's first (by a relative address, with no referrer, in that copy too)
   went out of Referrers and Referrers in HTML, and a hint to another site of theirs reached the logging server in no
   run; a `srcdoc` frame's meta and hint to the board, alone in a one-off probe book, did send the reader's whole
   address in that copy (Chromium). Chapter 15's hint, the only one of its document, is sent in Chromium whether it is
   shown first or after the other chapters, and reached the logging server with no `Referer` in that copy too; it is the
   check of the leak a live write makes: a fill that writes an HTML chapter's text into the frame (`doc.write(text)`),
   as the reader at 859e6ee did, before the parse-first change (dba9186): with that reader its hint carried the reader's
   whole address as its `Referer` (checked 2026-12-09, Chromium 159, shown first and after the other chapters). An edit
   to the code lines of `fillFrame` fails `test_the_frame_fill_is_pinned` (the function is pinned whole; a comment on a
   line of its own or after a statement with a space before and after its `//`, a blank line or the indentation passes),
   and an edit to a trap of the hostile book fails `test_the_hostile_book_is_pinned` (each of its files is pinned by its
   sha256): both send their writer here, to this check and the control runs above, before the pin is changed to the new
   lines or digest.

## markdown-it 15.2.1 (2026-12-23)

- **Where:** `static/js/vendor/markdown-it.min.js` is `package/dist/browser/markdown-it.umd.min.js` of the npm tarball
  `https://registry.npmjs.org/markdown-it/-/markdown-it-15.2.1.tgz`, byte for byte. The tarball's integrity, which the
  registry gives and a download must match, is
  `sha512-PCYTS+RkUhupN3irJZ6xM2abuE0cBdG+Ppyxf+UTOd6t5m4zCS+iBcy2tkOSPmSxcpYRR7VvdIKP1HIf23GbrQ==`; the file's sha256
  is `159c396ab8f3058ee9b7a831c42e9baecf325af16c099de6a632c642ced1e77c` (105,488 bytes, 42,347 gzipped by `gzip -9 -n`),
  pinned by `tests/test_page_load.py`. Its last line names a source map, which npm's tarball holds and wpaste doesn't
  ship: a browser's developer tools ask for it and get a 404, and the bytes stay the npm file's. `index.html` loads it
  after DOMPurify, as the global `markdownit`.
  It bundles linkify-it 6.1.2, mdurl 2.1.0, uc.micro 3.0.0, entities 8.1.0 and punycode.js 2.3.1 (the source map's
  `sources`, the same text as in each package at the latest version that markdown-it's `dependencies` ranges allow; its
  `argparse` is for its command line, not in the bundle) and carries no notice of its own. `markdown-it.min.js.LICENSE`
  beside it holds each of the six packages' licence files whole, from its npm tarball, each checked against the
  registry's integrity: all MIT but entities, BSD-2-Clause.
- **Why:** one of the two common Markdown parsers for a browser (marked is the other), taken over marked because
  marked's time grows faster than the text on posts anyone can paste, and a post is rendered in every visitor's tab:
  no text made of Markdown's own constructs may make a tab wait much longer than a dense 64 KiB table does (raw HTML's
  own parse, in a Markdown post and in an HTML post alike, is outside that: on a board anyone may post to a Markdown
  post's raw HTML is shown as text and an HTML post's source is parsed only when a visitor clicks Show Rendered; on the
  others it is a known limitation, `docs/limitations.md`).
  Measured on 15.2.1 in the night to 2026-12-25 through the page's own `render.js` and `style.css`
  (`tests/markdown_shapes.js`, each post laid out as the page draws it) in Playwright's WebKit 27.2, Chromium 160 and
  Firefox 162, under both renderers: `over` empty on a very busy host, where single runs of nested or flat lists were
  over RATIO (4) in WebKit, up to 13, and one of nested quotes in Firefox, 4.5, and passed when run again (the rerun
  decides). The slowest shapes are lines of nested lists, alone or before padded table cells, and nested quotes: in four
  or five rounds, each shape taken in turn with the dense table (`table rows`), the median of the rounds' ratios is at
  most 3.0 in WebKit (the lists; nested quotes had two such rounds there, 1.7 and 5.7), 3.7 in Firefox and 2.9 in
  Chromium. Images nested in each other's alt texts around nested brackets, which 15.2.1 mended, take 0.1 to 0.2 times
  the table, where 15.2.0 took 3.8 to 9.7 times in the same rounds (6.8 to 9.4 s; timed outside the check, which leaves
  a shape so slow at 16 KiB out at 64). Every listed shape gives the same HTML on both versions, so figures here dated
  2026-12-21 and 2026-12-22, measured on 15.2.0, hold for what the browser does with it.
  What render.js and style.css add to it (emphasis beside Chinese and tags that are text, below; code that reads from the
  left) made two kinds of the 116 shapes slower, by more than the runs' own spread: `**重。` repeated, now emphasis, takes
  37 to 67 ms in the three engines, where it was 7 to 16 ms of stars, and code spans in one word, each isolated now, take
  130 to 164 ms in Chromium for 92 (```` ``a ````), half of the dense table, and 45 for 10. Each shape in turn on a page
  before and after, a paste with raw HTML kept and with it as text (2026-12-25).
  A block that reads from the right is slower to nest in WebKit: 64 KiB of quotes 99 deep of one Hebrew
  letter each took 1.0 to 1.2 s with `dir` and 0.65 to 0.7 without; text that runs in both directions took the same.
  Code that goes line by line (`unicode-bidi: plaintext`, style.css) is slower in WebKit where a fence holds many short
  right-to-left lines: 21,000 lines of one Hebrew letter took ten times as long as before, as long as the same lines as
  a plain post and as a dense table; Chromium and Firefox, and the other shapes of code tried, took the same
  (2026-12-25).
  marked 12.0.2, which it replaced, took over 1 s at 16 KiB on `**a ` repeated, 7.3 s on `*` and `_` ladders at 64 KiB
  and threw on `> ` repeated; marked 18.4.1 grew faster than the text on a list item followed by a long paragraph and on
  nesting (2026-12-12).
  What the check judges is the cost of each shape at the 64 KiB bound, which is what a visitor waits for. The shapes are
  what was tried, not a proof: what holds whatever a stranger posts is only the limits on the parse's time and on a
  paragraph's elements (the bounds, below), and what runs after the parse has no limit on its time.
- **What we use:** `markdownit({ html: html, linkify: true, breaks: breaks })` and its `render`, whose HTML
  goes through DOMPurify (`renderHTML` in `static/js/render.js`, a file of its own that `tests/markdown_shapes.js` loads
  too). An instance for each pair of `html` and `breaks` that is used (render.js says why; `html: false` turns markdown-it's `html_block`
  and `html_inline` rules off, so the text is escaped and the browser parses none of it; the shapes check runs every
  shape under each). `linkify` links bare `https://`, `http://` and `ftp://` addresses and e-mail addresses (as
  `mailto:`), where marked's GFM autolinks linked a bare `www.` address too; a host with non-ASCII characters is linked
  too, punycoded in the `href` (an `ftp://` one is percent-encoded instead).
  `md.linkify.add('//', null)` removes linkify-it's `//` schema, so a `//host` address stays text, as on the board
  today: the links it makes in real files are none anyone wants (registry configuration keys, pieces of paths such as
  `//a.py`). `breaks` makes a line break a `<br>`: on for a paste, off for a `.md` or `.markdown` file, where it is a
  newline in the HTML, which a browser draws as a space. Between two Chinese characters too, in Chromium 160 and
  Playwright's WebKit 27.2 (Firefox 162 draws nothing there; 2026-12-25): markdown-it has no option against that (its
  plugin markdown-it-cjk-breaks is a package of its own), so a Chinese file wrapped by hand shows a space at each join.
  No plugins (`use`); the other options, linkify-it's too, stay at
  their defaults. What `makeMarkdownRenderer` changes besides, through what markdown-it exports:
  - *Emphasis beside Chinese, Japanese and Korean:* CommonMark closes no `**` between a mark and a letter, and such text
    has no spaces, so `**结论：**可以上线` showed its stars. `md.inline.State` is a subclass whose `scanDelims` lets a run
    of two or more `*` or `~` beside a character of `CJK` open before anything but a blank or a closing mark
    (`CLOSING`), and close after anything but a blank or an opening one (`OPENING`). That is less than the published
    amendment (https://github.com/tats-u/markdown-cjk-friendly), which has no such exception and does the same for a
    single `*`: by it the marks of `王**、李**`, `好的~~，明天见~~` and `总价=单价*（1+税率）*数量` are gone. What needs more shows its
    stars (`报告**。您要用马吗？**`), and two masked names before a letter still lose theirs (`张**已付款，李**未付款`), as by
    CommonMark. Of 2,327 real Markdown files with such letters and a `**` or `~~`, 37 come out other than by CommonMark's
    rule, all of them bold that was meant (2026-12-25). The amendment's plugin, markdown-it-cjk-friendly 3.0.0
    (2026-08-22, MIT, 437,000 downloads in the week to 2026-12-24), was read and not taken: it is 90 lines of its own and
    9 KB of its dependency get-east-asian-width (MIT), comes as an ES module only, which needs a build step to be served
    here, and replaces `scanDelims` whole, so a change of markdown-it's own would not reach us. `CJK` leaves out the
    plugin's rarest: Tangut, the vertical forms of marks, some symbols (the won sign), and a mark followed by a variation
    selector.
  - *Tags that are text:* where raw HTML is kept, markdown-it's own `html_inline` and `html_block` rules are asked only
    where a tag starts by render.js's `TAG` (each rule taken from an instance of its own, by `enableOnly` and `getRules`,
    and put back by `at`): a comment, a name of HTML's elements for text, lists, tables and pictures, or an SVG, a video
    and the like as a whole, from an opening tag with an attribute to its closing one, so that none is left open over what
    follows. `<a>` with no attribute is a word. In a paragraph any opening tag with none is one too when no closing one
    is left for it (the `words` rule, on the paragraph's finished tokens, so a closing tag in code closes none); a line
    that starts with the tag of a block (`<details>`, `<div>`, `<table>`), or holds nothing but a tag and doesn't go on
    with a paragraph, is HTML whatever follows. An SVG or a video that starts a line, and that Markdown would cut in
    two, at a blank line or at a line that starts with a comment or a `<p>` (`CUTS`; of the tags that end a paragraph
    the one such an element holds), is raw HTML up to its closing tag's line, on its own or in a block, but not past its
    list item or quote, when its closing tag stands at a line's start or after a `>` (`CLOSES_MARKUP`): one that was
    left open, and is closed by a word of the prose below, is text. Every other `<` of a block is written as `&lt;`. The
    rules ask where the parser stands, so what a code span or a fence of backticks names never comes to them. A tag that
    is text no longer holds what follows it, so a picture inside an unfenced `<script>` is drawn, where it was part of
    the script; DOMPurify cleans it all the same.
    Of 17,139 Markdown files with a `<name` in them (one machine's packages, documents and agents' reports, many of them
    versions of one text), 4,167 come out other than by markdown-it's rules alone: the words in angle brackets show, and
    in 126 the lines around one are paragraphs or lists again (2026-12-25). Three hold a video or an SVG as an element. A
    word with more after its name (`<a trip>`) is still taken for a tag, in about 20. An SVG shows as source, and none
    of these files has such a one, when it has no attribute, has a backtick or another SVG in it (which is drawn), or has
    a blank line or a comment line in it and stands after text (on its line, or on the line above it) or is closed right
    after a word, or fills a line of a list item with its opening tag
    while its other lines aren't indented under the item.
  Two rules of ours (the bounds, below), added through the public ruler API: `in_time`, before
  markdown-it's first block rule and its first inline rule (`before('table', ...)`, `before('text', ...)`, which throws
  when a version has no rule of that name), and `parts_max`, the last of its core rules, which reads the finished tokens
  (`children`, `tag`, `nesting`). A renderer that failed to load (an old browser, a blocked file) throws at
  the first Markdown post, not when the page's scripts run, and each Markdown card shows its source (`buildMessage`'s
  catch; its Show Rendered does nothing) while the rest of the page works (blocking `markdown-it.min.js` or `render.js`
  was tried in the three engines: the Markdown cards, and the HTML ones for `render.js`, show plain and the board
  draws).
- **The bounds:** a post anyone may send could make the parse run for seconds, so the parse has a time limit, `ms` of
  `renderHTML`: 500 when a card is first drawn (`MARKDOWN_MS` in scripts.js, its reason beside it), none when a visitor
  clicks Show Rendered or copies a rendered post. `in_time`, tried first at every block and at every inline token,
  throws once the limit has passed, and the card shows the post's source with Show Rendered. It looks only between two
  such steps, so what runs in one piece is outside it: the inside of one regular expression, the linkify pass over the
  parsed text, and everything after the parse (markdown-it's rendering, DOMPurify, the layout and the paint). The
  longest piece of markdown-it's among these seen was 90 ms, the linkify pass over a post of e-mail addresses (15.2.1,
  2026-12-24, the listed shapes and 10,875 generated posts of up to 64 KiB, CPU time in node, which has no page:
  DOMPurify, layout and paint are not in it).
  A browser lays a paragraph out as one piece, in time that can grow much faster than its elements, so under the same
  limit `parts_max` throws when one paragraph (a heading or a table's cell too) has more than `PARAGRAPH_PARTS_MAX`
  (500) elements, line breaks and the links of `linkify` counted, raw HTML's tags not: 32 KiB of code spans in nested
  quotes, parsed in 0.2 s, held WebKit for 15.6 s (2026-12-22). Text one letter wide is slow too, below that limit, so
  style.css keeps list items and quotes inside others at least 8em wide; what then doesn't fit scrolls inside the card.
  That starts to count 6 lists or 5 quotes deep at 320 px, 9 or 7 at 390.
  An ordinary post is not touched: about 21,800 distinct real Markdown files of at most 64 KiB gave the same HTML with
  both limits as with none, under both renderers, none of them cut; the most elements in a paragraph were 291 (15.2.1,
  2026-12-25; 381 on 2026-12-22, among files cut to 64 KiB too, none of which was nested deep enough for the 8em to
  count at 320 px). Of 643 longer files, which a post holds only in part, the first 64 KiB of three have a paragraph
  over `PARAGRAPH_PARTS_MAX` (539, 539 and 784 elements), so a post of that text shows its source first. All 22,427
  files read, the longer ones too, gave the same HTML on 15.2.1 as on 15.2.0.
  DOMPurify walks each element a post makes (5.4 microseconds, 83% of the dense table's 215 ms in Chromium, without the
  layout, 2026-12-12), and the post's text bounds the elements (at most about one a character: 64,200 for blocks of 99
  nested `>` at 64 KiB) but for two things that a post can make more of than it holds. The layout's time does not
  follow the count of elements alone, so the check lays each shape out. markdown-it bounds those two things for a whole
  document, and what is over a bound shows as text:
  - *Padded cells:* every row of a table is filled up to the width of its header, so a header of 64 columns and 1,587
    rows of one cell, 5 KB, make 103,223 elements. markdown-it stops at 100,000 added cells, which is too many for a
    tab: with that limit alone such a table after nested lists or quotes took 3.2 to 5.1 times the dense table in the
    three engines (161,909 and 162,523 elements against 32,766), and a post of such tables 2.2 to 3.1 times. So
    `renderHTML` passes a lower one, `PADDED_CELLS_MAX` (8,000), as `tableCellBudget` in the `env` of `render`, which
    markdown-it declares there for that ("Remaining number of cells that tables can autocomplete in this document") and
    sets itself only when it is not given: the same posts then take 1.5 to 2.4 and 0.6 to 0.8 times (2026-12-21, each
    time taken in turn with the table's, medians of 5, all without the layout; with it the first takes 2.6 to 3.7
    times, 2026-12-25). 8,000 is far over what real posts use (at most 55, in the 22,427 files above), and 8,000 cells
    are an eighth of what the densest nesting makes, which is a known limitation already (`docs/limitations.md`: nested
    lists).
  - *Link definitions:* a definition's address and title are copied into every use of it. markdown-it stops at 100,000
    characters of them, which is few enough: the listed shapes that reach it take at most 0.4 times the dense table, and
    a title of `&&&&&` used up to the limit up to 1.0 (2026-12-21). Real files stay far under it (at most 1,933, in the
    same files).
- **Quirks and pitfalls:**
  - No task lists: `- [ ] a` and `- [x] a` show `[ ]` and `[x]` as written (marked drew disabled checkboxes).
  - Strikethrough only as `~~a~~`, which is `<s>`; `~a~` shows as written.
  - A table's alignment is a `style` attribute (`text-align:left`). DOMPurify keeps it, and `OWN_COLOURS` doesn't
    match it (it looks for `color` and `background`).
  - A bare `www.` address isn't linked (linkify-it 6's `fuzzyLink` is off by default), neither is `readme.md` or a
    bare domain, and a `//host` address is text whatever the host (the `//` schema is removed, above).
  - Nesting stops at `maxNesting`, 100 levels, where a list takes two (its `ul` and its `li`), so 49 nested lists and 99
    nested quotes show whole: a post nested deeper renders up to the limit, without a throw. After a list that passes
    it, nothing is rendered, not even the paragraphs after it (`- ` 200 times, then paragraphs: 50 nested lists and no
    paragraph); after a quote that passes it, everything from the first line past the limit up to the next blank line is
    lost, shallower lines too, and the paragraphs after that show. Show Raw shows all of it.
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
4. Run `tests/markdown_shapes.js` as its header says (a copy beside `markdown-it.min.js`, `purify.min.js`, `render.js`
   and `style.css`, its `DIR` set to that folder, through the Playwright MCP's `browser_run_code_unsafe`; to run one
   engine at a time, shorten `ENGINES`: the Playwright container's memory is limited, and a call over 300 s is aborted
   by the tool while its browser keeps running, and on a busy host a call of a minute or more can lose the tool's
   connection the same way: then run a fifth of the shapes a call, each fifth with REF): `over` empty under every
   renderer (it names each row by its renderer) in WebKit, Chromium and Firefox (a shape whose 16 KiB run takes over a
   second is not run at 64 KiB, and `over` names it: that fails too). A run on a busy host can meet a GC: run it again
   before calling a shape over, and when it still swings, time it in turn with the version before (the same HTML leaves
   only the parse to differ). A shape still over is the reason this library was taken, gone: don't ship that version.
   The suite fails when the vendored file no longer holds `tableCellBudget`, which `renderHTML` sets: without it
   markdown-it's own limit, 100,000 cells, applies, so find what bounds the padding in that version first.
5. Look at these on a board only its owner posts to and on one where strangers may, in the three engines, at 390 and
   1280 px (the same after a change of `TAG`, the `words` rule, `CJK`, the detection or `dir` in `buildTextElement`).
   Send every sample as a `.md` file that isn't called pasted or plain: pasted, one with no Markdown sign shows as
   plain text.
   - Each of these shows whole, and so does the paragraph after it: `the <script> tag is removed.`, `reads <int> as a
     tag`, `cp <source> <dest>`, `the <details> element folds`, `pass -t <s> for seconds`, `needs <video preload="none">
     here`, ``Use <details> (closed by `</details>`) to fold.``; and `<code>cat<<EOF</code>` closes.
   - These are drawn (as source where strangers may post), and the paragraph after each shows: an SVG with a blank line in
     it, on its own, in a list item after a blank line, inside a `<div>`, and with `</svg><br>` at its end; one with its
     opening tag over three lines and a blank line further on; two `<progress value="1"></progress>` on lines of their
     own, one under the other when pasted with a `**bold**` line after them; `<video controls>`, a `<source>`, a blank line, a line of text, `</video>`; a `<details>` with a list
     in it. An `<svg ...>` left open on its line, with `Close it with </svg>` in the prose below, shows as text, and so
     does all the rest.
   - `**结论：**可以上线。`, `これは**「強調」**です`, `한국어**강조(괄호)**입니다`, `~~删除。~~后文`: no star or tilde shows;
     `支持 **kwargs 参数（**必填**）` has one bold word; `a**b.**c`, `5*3*2`, `总价=单价*（1+税率）*数量`, `张*、李*`,
     `王**、李**`, `好的~~，明天见~~` and `**/*.md` are as CommonMark has them.
   - Pasted: `git diff` and a JSON answer are plain; a README that starts with `<h1 align="center">` is Markdown. On a
     board only its owner posts to so are one that also ends with a tag and has a `##` heading, and a `<details>` that
     holds a heading and a fence, or only a plain list, and these are HTML: a log with `**` and a `# ` line in it inside a
     `<pre>`, a page led by a comment with `**bold**` in it, and a `<style>` with `* { ... }` after a blank line, then a
     `<div>`.
   - `שלום עולם!`, plain, as a heading and in the text box, starts on the right with its `!` on the left; a Hebrew list
     five deep and one that holds a wide table can be read whole, the table by scrolling it. An English post's elements
     have no `dir`. After `<hr>مرحبا` and a blank line, an English paragraph and a list read from the left.
   - Code in a Hebrew post reads as written: a list item that holds a fence of `rm -rf ./build/`, `cd ..` and
     `$ make -j8` shows the three from the left; `--force` in a Hebrew sentence keeps its hyphens in front; a fence of a
     Hebrew comment over `foo(1, 2);` starts the comment on the right and the call on the left.
6. Render the repo's docs (`README.md`, `CLAUDE.md`, `docs/*.md`) and a few thousand other Markdown files with the old
   and the new version, each through DOMPurify as `sanitize` runs it, and read every difference: a quirk above that
   changed is written here and in the README.
