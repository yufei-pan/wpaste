# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

wpaste is a Flask web clipboard for sharing text, HTML, images, video, and arbitrary files between machines via the browser. No database — state lives in TSVZ-backed indexes plus files on disk. The default/root board is anonymous and public (as it always was); additionally, users can open named **private boards** gated by TOTP (no usernames/passwords). Authored by Yufei Pan.

## Commands

```bash
# Development (auto-reload, debug)
pip install -r requirements.txt
flask run            # or: python app.py  (runs app.run(debug=True))

# Production
pip install gunicorn
gunicorn app:app

# Tests
pip install -r requirements-dev.txt
pytest
```

Tests live in `tests/` and use Flask's test client. `tests/conftest.py` imports `app` from a throwaway working directory with its own `wpaste.config.json` (app.py opens its data files at import, relative to the cwd), holds `_sweeper_started` so no background sweep runs (tests call `sweep()` directly), and resets the default board, rate limiter and retention globals per test. `new_board(client, perm)` creates a board and leaves `client` logged in. Browser behaviour (scripts.js) has no automated tests.

`TSVZ` (>= 3.39) and `pyotp` are pip dependencies; the local `TSVZ.py`, `mainIndex.tsv`, `messages/`, `boards/`, `boards.nsv`, and `.wpaste_secret` are gitignored. (`itsdangerous` ships with Flask.) Frontend libraries (DOMPurify, marked, qrcode-generator) are vendored in `static/js/vendor/` and served locally — there is no CDN.

## Architecture

Backend is `app.py` (routing, default board, config, admin CLI) + `boards.py` (private-board registry, `BoardState`, TOTP, sessions, rate limiter, `canonical_slug`, the `can()` permission matrix). Frontend is `templates/index.html` + `static/js/scripts.js` + `static/css/style.css`.

### Storage model
- **`mainIndex`** is a `TSVZ.TSVZed` (dict-like, TSV-backed, async writes) keyed by an 8-char random id. Header columns: `id, unix_time, path, type, filename`. It backs the **default/root board** and is wrapped by `default_board = BoardState(None, mainIndex, BASE_DIR)`.
- **Gotcha:** the stored value list *includes the key as element `[0]`*. So a row is `[id, unix_time, path, type, filename]` and code reads `mainIndex[id][1]`=unix_time, `[2]`=path, `[3]`=type, `[4]`=filename — even though writes assign only the 4 trailing columns. The board registry follows the same offset (see below). Preserve it.
- Default-board files: `messages/<YYYY-MM-DD>/<id>.<ext>`. `type` ∈ `text|image|video|file`.
- **Named boards** are isolated per directory: index `boards/<slug>/index.tsv` (same header), files `boards/<slug>/<YYYY-MM-DD>/<id>.<ext>`. Lazily loaded into `Boards._states[slug]`.
- **Board registry** `boards.nsv` is a `TSVZ.TSVZed` (null-separated) keyed by canonical slug. Header `[slug, secret, perm, retention, tokens, created, display]`; `retention=''` means inherit site default; `tokens` is comma-joined session tokens, newest last.

### Request flow
Every message route exists twice via Flask `defaults=`: a bare path for the default board (`slug=None`) and a `/b/<slug>/...` path for named boards. `resolve(slug, action)` is the choke point: it canonicalizes the slug, 404s unknown boards, computes `authed` (`board_authed`), enforces the `can(perm, action, authed)` matrix, and returns `(BoardState, perm, authed)` — aborting `401 {auth_required:true}` when a code is needed. Handlers operate on the returned `state.index` / `state.base_dir` and call `state.bump()`.
- `POST /message` (or `/b/<slug>/message`) — `message` text + multipart `text`/`image`/`video`/`file` (each `getlist`-ed). Images sniffed via `filetype.guess`; one the sniffer can't confirm (e.g. SVG) is stored as a `file` rather than refused. Requires `post` permission. Flask's per-field form cap is raised to 64 MB (`MAX_FORM_MEMORY_SIZE`) so large pasted text fits.
  - A pasted `message` is stored as `<id>.txt` with the filename `<id>.txt`; that name is how the page knows it's a paste.
  - Each `text` part is a text **file** that keeps its name: stored as `<id><ext>` (`.txt` when the name has none), type `text`, the sent name in the filename column. A part that isn't UTF-8, holds a NUL byte (valid UTF-8, but binary), or is over `TEXT_POST_MAX` (the paste bound, since `/messages` inlines every text post), is stored as a `file`, byte for byte, never refused or garbled.
  - A POST that stores nothing (a blank `message`, a `text` value that is not a file part, a part with no file name) answers `400 {"success": false, "error": "nothing to post"}`, never success. The page shows "Nothing to send".
  - Text is written and read as UTF-8 whatever the locale. Reads go through `read_text()` (`errors='replace'`, so one bad old file can't break the listing), which also drops one leading BOM: marked doesn't strip U+FEFF, so `# Title` after one would show literally. `/messages` and the curl view use it; `/text/<id>` sends the exact bytes.
- `GET /messages` — live messages newest-first (text inlined; media → URL, prefixed `/b/<slug>` for named boards). Also returns `board, perm, authed, display, retention` (`board_fields`). Requires `read`. Listing goes through `live_rows(state)`, which also purges stale rows (older than the board's resolved retention — `0` = never — or blank) and rows whose file is gone; the curl view and the sweep use the same function.
- `GET /image|/video|/file|/text/<id>` (and `/b/<slug>/...`) — one `get_file` handler; **read-permission gated**, path confined to `state.base_dir` (both `realpath`ed — `send_file` would otherwise resolve a relative path against the code folder, not the cwd the data lives in), and an expired message 404s (and is purged). A **text** post is always sent as `text/plain; charset=utf-8` (the row's type decides, never a sniff of its bytes: text starting `%PDF-`, `BM` or `PK` would otherwise be served as a PDF, image or zip); other types are sniffed by `filetype`, then by name. The name goes into `Content-Disposition` with every control character (C0, DEL, C1) replaced by `_` (`safe_name`, `CONTROL_CHARS`; names printed to a terminal use `terminal_name`, the category rule, which keeps spaces): gunicorn refuses a header value holding ESC, BEL or DEL, which made every download of such a post a 500 (the page can store such a name, and the listing still shows it as stored). Every file is sent with `X-Content-Type-Options: nosniff` and, except PDFs, `Content-Security-Policy: sandbox`, so an uploaded HTML/SVG page opened directly can't run script as wpaste. `app.url_map.redirect_defaults = False` stops Werkzeug 308-redirecting the default-board rules to one another.
- `POST /delete/<id>`, `POST /delete_all` — require `delete`.
- **Board lifecycle:** `GET /b/<slug>/access` (rate-limited; returns `action ∈ {open, setup, login}`, plus a candidate `secret`+`otpauth` for setup), `POST /b/<slug>/setup`, `/login`, `/logout`, `/settings` (admin), `/delete_board` (admin).
  - Setup takes a secret of the form `new_secret()` makes, 32 characters of A-Z and 2-7 (`valid_secret_form`); any other is a `400 "Invalid secret: use 32 characters of A-Z and 2-7."`. Only the form is checked: any 32 such characters pass, not only the candidate `/access` offered.
  - Setup is the only place a display name comes in, and anyone can call it, so `Boards.create` stores it through `clean_display`: stripped and cut to `DISPLAY_MAX` (64, canonical_slug's maxlen) characters, the slug when nothing is left. The page sends the slug as the name. Setup's reply and `/access` give the stored value. The row is rewritten on every login and a form field may be 64 MiB, so an uncapped name grew the registry past what a client reads at once.
  - Successful setups and logins are not throttled (a known limitation, `docs/limitations.md`).
- **The page** (`/`, `/b/<slug>`) carries the same `board_fields` in `data-board-state` on `body` (JSON, by `tojson` in a single-quoted attribute), so its first paint already shows the right board strip, compose box, Delete all and Settings: `scripts.js` takes it through `takeBoardState`, as it takes each `/messages` answer, and draws the board UI as soon as it runs. The page counts as logged in by its session alone (`session_authed`), never by a code in its URL: its polls carry only the cookie, and `board_authed` would count a wrong code in the URL against the board. A board that doesn't exist gets no state, and the page treats it as private, as before. The page still renders for a locked or missing board.
- **curl:** front page (`/`, `/b/<slug>`) renders plain text when the UA looks like curl/wget (`wants_plaintext`). Headless auth = a live code in the `X-TOTP` header (or `totp` param); stateless, does not consume a session slot. Everything it prints from outside goes through `terminal_text`, the one rule: each character of Unicode category Cc, Cf, Cs, Zl or Zp becomes `_` (controls, format characters such as U+202E, lone surrogates, line and paragraph separators), except the three text-shaping Cf characters in `TEXT_SHAPING` (U+200C and U+200D, the joiners of emoji sequences and of Persian or Indic text, and the soft hyphen U+00AD), which no terminal acts on; every space (Zs) stays, as do Co and Cn. `terminal_name` is `terminal_text` for a file post's name or a board's display name; a text post's body goes through it with newline and tab kept. `/text/<id>` sends the stored bytes. The wpaste command in another repo keeps a copy of the rule, compared with this one by its tests.

### Delete semantics (`delete_file_on_disk`)
Deletion (manual or retention) removes the file with `os.remove`; there is no undo. Before 2026-11-11 it renamed files to `<path>.deleted` (soft delete, governed by the now-removed `RETENTION_SIZE`/`DELETED_RETENTION_TIME`) — see `docs/lessons-full.md`.

### Background sweep
`sweep()` runs every 60s in one daemon thread, started by the first request (`start_sweeper`, so the debug reloader's parent and the admin CLI never sweep). It calls `live_rows` on the default board and every registered board — so retention holds on boards nobody opens.

### Private boards & auth (`boards.py`)
- **Reserved names:** `RESERVED_SLUGS` (`default`, `main`) fold to `None` in `canonical_slug` (and to `''` in the page's `canonicalizeSlug`), so no private board can take a name that clients use for the public board.
- **Permission ladder** (`can()`): `private` < `read` < `append` < `public`. New named boards default to `private`; the default/root board is `public`. "Owner" == any holder of a valid session — TOTP is the only credential, so `admin` actions (settings/delete-board) just require `authed`.
- **TOTP time:** `verify_code` always hands pyotp a timezone-aware time (UTC now, or the `now` it is given). Given none, pyotp before 2.12 counts from naive local time through `time.mktime`, which in the hour repeated when daylight saving ends reads an hour early, so every valid code (the phone's too) was refused for that hour.
- **Sessions:** Flask's signed `session` cookie holds `{slug: token}`. The registry keeps the last `MAX_SESSIONS` (default 7) tokens per board in a `deque(maxlen=...)`; a new login evicts the oldest. `board_authed` is valid-token-OR-live-TOTP, cached per request on `flask.g`.
- **TSVZ deletion:** requires TSVZ >= 3.39, where a single-key `del` survives a reload. Tombstones written by 3.38 and older (`<sep>` fillers) still reload as blank rows in existing index files; `_stale()` treats a blank row as stale, and purging it writes a proper tombstone.
- `Boards.state()` loads a board's index under the registry lock (one TSVZ writer per file) and returns `None` for an unregistered slug, so a request racing a board deletion 404s instead of recreating its directory.
- **Admin CLI:** `python app.py admin <list|remove-board|regen-totp>`, run while the service is stopped (it mutates files the running process caches). It first `chdir`s to the app's folder (where the server runs and relative config paths resolve), so it works from any directory. `list` prints a display name through `terminal_name`, like the curl view. `regen-totp` is the only lost-secret recovery.

### Live updates
There is no websocket/SSE. Each board has its own `BoardState.last_update` (ns), bumped on every mutation. The client (`scripts.js`) polls the board-scoped `GET /last-update` every 5s and re-fetches `/messages` on change. A `401` (private, not authed) stops the poll and shows the locked panel. `renderMessages` updates the list by message id (adds new, removes gone), so a playing video or a Show Raw toggle survives other posts.

### Client rendering & clipboard
- A **named** text post (a `text` upload, so its filename isn't `<id>.txt`) is shown by its name, and the name shows above it: `.md`/`.markdown` render as Markdown, `.html`/`.htm` as HTML, everything else as plain text (`detectTextMode(content, message)`).
- A **paste** is guessed from its content: HTML only if it starts with `<` and every parsed element is a known HTML element; Markdown (`breaks: true`) only on a strong sign (fence, `[link](url)`, table separator, `**bold**`) or two weak ones with no code hints (shebang, lines ending `;{}`, YAML keys). Everything else is plain. DOMPurify runs with `FORBID_TAGS: ['style']` so a message can't restyle the page.
- **Wide content** wraps or scrolls inside its message; the page itself never scrolls sideways. From 900px the message column is `minmax(0, 1fr)`, so no post sets its width. `.content-container` wraps long words (`overflow-wrap: break-word`, every kind of text post) and scrolls sideways what can't wrap (a wide table, a fixed-width image or SVG): the scroll is on that padded box, not the post, so margins collapse as before and focus rings aren't cut off. A download button's file name wraps (`anywhere`). In dark, an `own-colours` card scrolls on its own, so its light background goes with a wide table.
- A `file` post named `.svg` also shows as an `<img>` (a browser runs no script in an SVG loaded as an image), above its download link.
- Copy (button and Ctrl+C with nothing selected) always puts the message's **original** text as `text/plain`, plus the rendering as `text/html` while rendered. Text goes through `copyFormats()` (`execCommand('copy')` + our own copy-event data), which works over plain HTTP; only image copy needs `navigator.clipboard` (falls back to the image link).
- Paste or drop makes one message: the files if any (routed by MIME to `image`/`video`/`file`), otherwise the plain text.
- **Theme:** every colour is a variable on `:root` in `style.css`, and `:root[data-theme="dark"]` redefines them. Three exceptions: the live pulse's `@keyframes` repeats `--live` as `rgba(37, 192, 101, …)` (`--live` is the same in both schemes), the QR box stays white, and in dark an image gets a white backdrop and the light palette's ink (`#1d232e`, for a broken image's alt text). The theme is one rule: the choice stored in `localStorage['wpaste-theme']` (`light`/`dark`), else the device's `prefers-color-scheme`. The inline head script in `index.html` applies it before the stylesheet loads; `applyTheme()` in `scripts.js` applies it again at load, on the device's `change` event, on the `storage` event (another tab stored or cleared a choice), and on `pageshow` (a page back from the back/forward cache runs no script again and may have missed a `storage` event). A click on the top-bar switch flips what is showing and stores it; a click that lands on the device's own scheme removes the stored choice (automatic again). With storage blocked nothing is stored, so a click lasts until the device changes or the page reloads or comes back from the back/forward cache. A rendered post that sets its own colours (an inline style with `color` or `background`, a `color` or `bgcolor` attribute, or an inline SVG: `OWN_COLOURS`) gets the class `own-colours`, which shares the light palette's block: in dark it shows on a light card, as in light.

### Config
- `DEFAULT_CONFIG` (top of `app.py`) holds the defaults; `load_config()` overlays the first JSON file found in `CONFIG_SEARCH_PATHS` (`./wpaste.config.json`, `~/.wpaste.config.json`, `~/.config/wpaste/wpaste.config.json`, `/etc/wpaste.config.json`). Only keys present in `DEFAULT_CONFIG` are honored. `wpaste.config.example.json` is the committed template; `wpaste.config.json` is gitignored.
- `parse_size` accepts bytes or `"16GB"`/`"100MB"` strings; `parse_duration` accepts seconds or `"4h"`/`"30m"` strings. Both raise `ValueError` on negative or non-finite values (a negative retention would purge everything; `0` means never). Applied to `MAX_CONTENT_LENGTH` (size), `RETENTION_TIME` (duration), and a board's retention in Settings.
- Core keys: `BASE_DIR`, `INDEX_FILE`, `INDEX_REWRITE_INTERVAL`, `RETENTION_TIME` (4h; `0` disables purge), `MAX_CONTENT_LENGTH` (16GB upload cap), `HOST`/`PORT`/`DEBUG`.
- Private-board keys: `BOARDS_DIR`, `REGISTRY_FILE`, `SECRET_KEY` (cookie signing; blank → generated to `.wpaste_secret` atomically at `0o600`; a too-permissive existing file is refused and regenerated), `MAX_SESSIONS` (7), `PREFER_SECURE_COOKIES` (also makes `index.html` hop plain-HTTP default-port visitors to HTTPS client-side — browsers drop a `Secure` cookie set over HTTP, so a login there never sticks), `ACCESS_RATE_LIMIT`/`ACCESS_RATE_WINDOW` (existence-lookup throttle).
- TOTP lockout keys: `TOTP_MAX_FAILURES` (per IP) **and** `TOTP_BOARD_MAX_FAILURES` (per board across all IPs — so XFF/IP rotation can't reset it) within `TOTP_LOCKOUT_TIME`.
- `TRUSTED_PROXY_HOPS` (default 0): number of trusted reverse proxies. When >0 the app wraps `wsgi_app` in Werkzeug `ProxyFix(x_for=hops)` so `request.remote_addr` (which `get_client_ip()` returns) is the real client. Behind a proxy with hops left at 0, every client collapses to the proxy IP and shares one rate-limit/lockout bucket. Never hand-parse `X-Forwarded-For` (its client-facing end is spoofable).
- Headless TOTP auth (`board_authed`) reads the code only from the `X-TOTP` header or `?totp=` query — **never** the form body, so a denied POST isn't forced to buffer its body first.
- `version` string at module top is the canonical version.

### Deployment constraint
- **Single worker only.** Per-board `last_update`, `mainIndex`, the board registry, the in-memory `RateLimiter`, the lazily-loaded `BoardState`s, and the sweep thread are all per-process state, so multiple gunicorn workers would diverge and could corrupt the TSVZ files. `gunicorn.conf.py` (auto-loaded by `gunicorn app:app`) pins `workers = 1` and uses threads. Concurrent paths iterate over `list(index)` snapshots; registry mutations are guarded by a lock in `Boards`.

## Conventions
- `print` is monkey-patched to `functools.partial(print, flush=True)` for unbuffered logging.
- Known limitations and deferred work: `docs/limitations.md`. Lessons behind API changes: `docs/lessons.md` (full story in `docs/lessons-full.md`).
- This repo is a subproject of `/mnt/klein/work`; see that parent `CLAUDE.md` for sibling projects (notably `TSVZ`).
