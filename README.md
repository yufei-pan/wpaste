A simple web paste application.

install via

```bash
pip install -r requirements.txt
flask run
```

If you want a more production server,
I use gunicorn:
```bash
pip install gunicorn
gunicorn app:app
```

> **Note:** wpaste must run as a **single worker** — its live-update timestamp
> and the message index live in process memory, so multiple workers would not
> see each other's messages and could corrupt the index. The bundled
> `gunicorn.conf.py` (auto-loaded when you run `gunicorn app:app` from this
> directory) pins `workers = 1` and uses threads for concurrency.

To run the tests:

```bash
pip install -r requirements-dev.txt
pytest
```

## Configuration

Defaults work out of the box. To override them, copy
`wpaste.config.example.json` to one of the following (first match wins):

```
./wpaste.config.json
~/.wpaste.config.json
~/.config/wpaste/wpaste.config.json
/etc/wpaste.config.json
```

Configurable keys: `BASE_DIR`, `INDEX_FILE`, `INDEX_REWRITE_INTERVAL`,
`RETENTION_TIME`, `MAX_CONTENT_LENGTH`, `HOST`, `PORT`, `DEBUG`, plus the private-board keys `BOARDS_DIR`, `REGISTRY_FILE`,
`SECRET_KEY`, `MAX_SESSIONS`, `PREFER_SECURE_COOKIES`, `TOTP_MAX_FAILURES`,
`TOTP_BOARD_MAX_FAILURES`, `TOTP_LOCKOUT_TIME`, `ACCESS_RATE_LIMIT`,
`ACCESS_RATE_WINDOW`, `TRUSTED_PROXY_HOPS`. Sizes accept bytes or strings like
`"16GB"`/`"100MB"`; durations accept seconds or strings like `"4h"`/`"30m"`
(neither can be negative — `0`, not `-1`, means "never"). The
default upload limit (`MAX_CONTENT_LENGTH`) is 16GB; a single text message can
be up to 64MB. Set `RETENTION_TIME` to `0` to disable auto-deletion of
messages. Retention is enforced by a background sweep every minute, so it also
applies to boards nobody opens.

> **Behind a reverse proxy?** Set `TRUSTED_PROXY_HOPS` to the number of proxies
> in front of wpaste (e.g. `1` for a single nginx). Otherwise every visitor
> looks like the proxy's IP and shares one rate-limit/lockout bucket.

## Private boards

Open a private board by typing a name into the box in the top bar. Boards are
protected by a **TOTP** authenticator code — no usernames, no passwords.

- **New name** → a setup screen shows a QR code, an `otpauth://` link (tap it to
  add the board on the same phone), and the secret. Scan it, enter the code, and
  you're in. **Save the secret — it is the only backup.** Lose it and the board
  is gone forever. The secret is the 32 upper-case base32 characters the page
  offers (32 characters of A-Z and 2-7); setup refuses any other form with a 400.
  A board's display name is stored at most 64 characters long (a longer one is cut).
- **Existing board** → if it's private you're asked for a code; if it allows
  public reading you just see it.
- A board owner (anyone holding the code) can set the board's **permission**
  level and **retention** from *Settings*:

  | Level | Public can… | Code required to… |
  |---|---|---|
  | Private | nothing | read, post, delete |
  | Read-only | read | post, delete |
  | Append | read, post | delete |
  | Public | read, post, delete | change settings / delete board |

  Sessions: the last `MAX_SESSIONS` (default 7) logins per board stay valid; a
  newer login silently evicts the oldest device. A login lasts 31 days from the
  last page load, so a tab left open that long without a reload must log in again
  (see `docs/limitations.md`).

### curl / headless

The front page renders as plain text for `curl`/`wget`. Scripts authenticate by
passing a live code in an `X-TOTP` header (stateless — it does not consume a
session slot):

```bash
curl https://host/                                   # public board, plain text
curl https://host/b/myboard                          # a readable board
curl -H 'X-TOTP: 123456' https://host/b/myboard      # private board, headless
curl -H 'X-TOTP: 123456' -d 'message=hi' https://host/b/myboard/message
curl -H 'X-TOTP: 123456' -F 'text=@notes.md' https://host/b/myboard/message
```

The plain-text view is for a terminal, so it replaces what a terminal acts on with `_`, in names and in text bodies
alike: control characters (ESC, BEL and the rest), format characters such as U+202E (which flips the text after it)
and U+200B, lone surrogates, and the line and paragraph separators. Three characters that shape ordinary text stay
(the zero-width joiner of emoji such as a woman technologist, the zero-width non-joiner of Persian and Indic text, and
the soft hyphen), and so do spaces of every kind. The flags of England, Scotland and Wales are built from invisible tag
characters, which are replaced, so they show with `_` after the black flag (a known limitation). Newlines and tabs in a text body stay too. `/text/<id>` still sends the stored bytes as they are.

A text file sent as a `text` part keeps its name, and the page shows it by
that name: `.md` as Markdown, `.html` as HTML, anything else (code, logs) as
plain text. A file that isn't UTF-8 (or holds a NUL byte), or is bigger than a
pasted message may be, is kept as a download instead. Pasted text (`message`) is
shown by what it looks like. The other upload parts are `image`, `video` and
`file`. A POST that stores nothing (a blank message, a `text` value that is not
a file, a part with no file name) answers `400 {"success": false, "error":
"nothing to post"}`.

The names `default` and `main` are reserved for the public board, so no private
board can take them. **Upgrading?** A board already named `main` can no longer be
opened after the upgrade.

Only wrong codes and `/access` lookups are rate-limited: successful setups and
logins are not yet (see `docs/limitations.md`).

### Admin (server operator)

There is no admin *account* — administration is done from the server shell while
the service is **stopped** (it edits the same files the running process caches).
The commands work from any directory: they use the data in wpaste's own folder,
where the server runs.

```bash
python app.py admin list                  # list boards (names shown as the curl view shows them, see above)
python app.py admin remove-board <name>   # delete a board and its data
python app.py admin regen-totp <name>     # new secret (logs everyone out); prints QR/secret
```

`regen-totp` is the only recovery path for a lost secret — and means a server
operator can take over any board (they can already read every file on disk).

### A note on deletion / disk usage

Deleting a message, by hand or by retention, removes its file from disk. There
is no undo.

**Upgrading from an older version?** Older versions renamed deleted files to
`<name>.deleted` and kept them (forever, or for `DELETED_RETENTION_TIME`).
`RETENTION_SIZE` and `DELETED_RETENTION_TIME` are gone; a config that still sets
them loads fine. Nothing reads the old `.deleted` files; remove them with:

```bash
find messages/ boards/ -name '*.deleted' -delete   # your BASE_DIR and BOARDS_DIR
```

Uploaded files are served with `Content-Security-Policy: sandbox` (PDFs
excepted), so an uploaded HTML or SVG page can be viewed but never runs script
as wpaste. A post whose type would be JavaScript (`.js`, `.mjs`) is sent as
plain text, so no upload can run as a script on wpaste's pages.

## Features

![The public board](etc/screenshot-board.png)

- Text, Markdown, HTML, images, videos, and any other files — several at once
- Text files keep their name and show by it (`.md` as Markdown, code as plain text); SVG files show inline
- Paste (<kbd>Ctrl/⌘</kbd>+<kbd>V</kbd>) or drag and drop anywhere on the page, or pick files
- *Copy* gives back exactly the text that was pasted; <kbd>Ctrl/⌘</kbd>+<kbd>C</kbd> with nothing selected copies the newest message
- Delete messages one at a time or all at once; messages expire on their own (`RETENTION_TIME`)
- Live updates across every open browser
- Light and dark themes: the page follows the device's setting, and the switch in the top bar picks one instead (remembered in that browser; switching back to the device's own scheme makes it automatic again). In dark, a post that sets its own colours shows on a light card
- Private boards protected by an authenticator-app code (TOTP)
- A plain-text view and headless posting for `curl`

![A private board's settings](etc/screenshot-private-board.png)

Storage uses [TSVZ](https://github.com/yufei-pan/TSVZ).
