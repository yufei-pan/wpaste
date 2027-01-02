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

> **Note:** wpaste must run as a **single worker** — its live-update timestamp,
> each board's finished list and the message index live in process memory, so
> multiple workers would not see each other's messages and could corrupt the
> index. The bundled `gunicorn.conf.py` (auto-loaded when you run `gunicorn
> app:app` from this directory) pins `workers = 1` and uses threads for
> concurrency: 128 threads, up to 96 of them for uploads and downloads, which go
> at their client's pace, up to 24 for board polls held open (the `wait`
> parameter of `/last-update`), and 8 kept for every other request. A
> `--threads` on gunicorn's command line, or in `GUNICORN_CMD_ARGS`, wins over
> the file and is split the same way; under 32 the server holds no polls (pages
> poll every 5 s) and slow uploads can hold every thread. `flask run` holds no
> polls either. The
> example systemd unit (`wpaste.service.example`) also sets
> `CPUWeight=1000`, ten times the default weight (100): when the CPU is
> contended, wpaste gets ten times the share of a sibling at the default (the
> other services and containers under the same slice, in cgroup v2). Jobs in
> another slice, such as a login shell's, are not outranked.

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

A file that is there but can't be loaded (a stray comma, a mode the server's account can't read), or that holds a value
its key can't take, stops the start, and the log names the file and the key; with no file at all the server runs on the
defaults. An unknown key is ignored and logged, one that begins with `_` is a comment.

**The server's data** is `mainIndex.tsv`, `boards.nsv` (every board's secret), `.wpaste_secret` (what signs the logins),
`plugins.disabled`, `wpaste.config.json`, `messages/` and `boards/`, all in the folder it runs in unless the config says
otherwise. The account it runs as must own them and be able to make files in that folder (the server doesn't start when
it can't write `mainIndex.tsv` or `boards.nsv`, or can't read or make `.wpaste_secret`), and a backup needs all of them.

Configurable keys: `BASE_DIR`, `INDEX_FILE`, `INDEX_REWRITE_INTERVAL`,
`RETENTION_TIME`, `MAX_CONTENT_LENGTH`, `HOST`, `PORT`, `DEBUG`, plus the private-board keys `BOARDS_DIR`, `REGISTRY_FILE`,
`SECRET_KEY`, `MAX_SESSIONS`, `PREFER_SECURE_COOKIES`, `EMPTY_BOARD_LIFE` (Private boards),
`TOTP_BOARD_MAX_FAILURES`, `TRUSTED_PROXY_HOPS`. Sizes accept bytes or strings like
`"16GB"`/`"100MB"`; durations accept seconds or strings like `"4h"`/`"30m"`
(neither can be negative). `BASE_DIR` and `BOARDS_DIR` must be two folders, and `BASE_DIR` must not lie inside
`BOARDS_DIR` (deleting a board removes its folder); when you move one,
leave a link to it at the old path, as the posts stored before keep that path. `HOST`, `PORT` and `DEBUG` count only for
`python app.py`: gunicorn has its own. The
default upload limit (`MAX_CONTENT_LENGTH`) is 16GB; a single pasted message can
be up to 64 MiB (so can a whole `curl -d` body), one POST can hold 2,000 parts (files and fields together), and every
other request's body (a login, a setting, a plugin's action) up to 128 KiB and 100 fields; a larger one is a `413` (a
route that reads no body, a delete say, answers as it would). An upload is
written to a temp file in `BASE_DIR` or `BOARDS_DIR` first, then copied to its post, so that disk needs twice its size
for a moment; one that breaks off on the way is refused (`400`), and one that finds the disk full is a `507` that leaves
no half-written post (of several in one POST, those stored before it stay). A text
over 64 KiB (a paste, or a text file sent as text) is kept
as a file, shown by its name with Download and, when the text viewer reads its start
(see Plugins), Open (which shows it as plain text, or an HTML file on a private or
Read-only board as the page it is), so the board's list no longer
carries a new huge text; texts stored before keep showing whole. **Messages
are deleted after 4 hours** (`RETENTION_TIME`), on private boards too, until the config or the board's own Settings say otherwise; there `0` means
never. Retention is enforced by a background sweep every minute, so it also
applies to boards nobody opens. The lines that deleted posts leave in `mainIndex.tsv`, and in the `index.tsv` of each
board the sweep has open, are taken out when the server starts and then every `INDEX_REWRITE_INTERVAL` (20 hours; `0`
means never). `boards.nsv` is never written anew, as a crash in the middle of that could cost a board its secret: it
grows by a line a login, about 0.3 KB (how to make it small: `docs/limitations.md`, "The board registry's file only
grows").

Text answers are gzipped for a browser that accepts it (from 256 bytes, level 6): the page, the curl view, the board's
list, plugin pages and actions and the files of `static/` and of each plugin's `static/`; the curl view and a `?limit`
list only up to 1 MiB, past that each goes plain. They carry `Vary:
Accept-Encoding` and, where the answer had a strong ETag (a static file), a weak one; a compressed one offers no ranges
(a range is sent as plain bytes). Never compressed: a post's own bytes (`/image`, `/video`, `/file`, `/text`, a viewer's
Open of them), the board's `/access`, `/setup` and `/login` answers, and `/last-update`. The board's whole list is also
made as brotli (quality 9), at most once per change of the board for each kind of visitor (logged in or not) that may
read it (changes made before the background rebuild runs are one build; a request that finds its list missing or out of
date builds it, for every other that waits for it too), and its gzip once, when a browser that doesn't accept `br` first
asks for the list; the brotli is sent to a browser that accepts `br` (Chromium 160 and Playwright's WebKit 27.2 ask for
it over HTTPS and not over plain HTTP, measured 2026-12-15): smaller than its gzip by 16% on a copy of the largest live
board's list (716 KB of UTF-8 JSON, measured 2026-12-12) and by 5% on a seeded board of 538 posts whose text is drawn at
random from CJK characters and English words (2026-12-13), so the saving depends on the text.

**Upgrading?** Install the requirements again (Werkzeug 3.1.9 and TSVZ 5.21 or later are new ones) and take `--threads`
out of a unit that has one (below). Where TSVZ 3.39 is left in place, the first row of a file that was empty when TSVZ
opened it, such as a new board's index, is lost. The server now stops at a config value it can't use, so look at its log
after the restart. A page
of the board that is still open from before must be reloaded once: until then its posts are refused. A script that logs
in and keeps the cookie must now send the header `X-Wpaste` with its POSTs (below). `TOTP_MAX_FAILURES`,
`TOTP_LOCKOUT_TIME`, `ACCESS_RATE_LIMIT` and `ACCESS_RATE_WINDOW` are gone (ignored, with a log line), and
`TOTP_BOARD_MAX_FAILURES` counts a day, not five minutes: a config copied from an earlier example says 20, twice the
default (Private boards). A code in the address (`?totp=`) is no longer read: send it in the `X-TOTP` header. Private
boards that hold nothing and that nobody uses are now removed after 31 days, counted from the first start of this
version (Private boards): set `EMPTY_BOARD_LIFE` to `0` before the restart to keep them all.

**Upgrading from a version before 2026-12-13?** Four things change. Brotli is a new requirement: install
it into the Python the server runs in before the
restart, under the example unit `/opt/wpaste/venv/bin/python3 -m pip install -r requirements.txt` (a virtual environment
made without pip takes `uv pip install --python /opt/wpaste/venv/bin/python3 -r requirements.txt`); without it the
server does not start (`No module named 'brotli'` in its log) and the site is down until it is installed. A plugin's
`buttons`, and its `can_preview` when a list's build asks it, now run with no request, because a board's list is built
after a change for each kind of visitor that may read it, by the background rebuild or by a request that finds it
missing or out of date: `flask.request`, `flask.session` and `url_for` raise there (there is no request, and no
`SERVER_NAME` for `url_for`), which costs that plugin's buttons (its Open too, for a viewer), logged once per reload;
use `ctx.url()` and `ctx.static_url()` for addresses. A hook that decided from the time of day or an outside service
shows what it decided when its list was last built: at the board's last change, or when its oldest post expired
(Plugins, Writing one). A unit copied from an earlier example keeps its old lines: to have `CPUWeight=1000`, add it
under `[Service]` (a drop-in file does: `systemctl edit wpaste`), then `systemctl daemon-reload` and restart. And such a
unit has `--threads 8` on its command line, which wins over `gunicorn.conf.py`'s 128 and leaves the server no thread to
hold a poll, so open boards keep polling every 5 s, and uploads and downloads get no threads of their own. To
change that: pull this
version first (a `gunicorn.conf.py` from
before commit 43d5c95, which first set more, says 4 threads, so `--threads 8` taken out under old code leaves 4, not
8); then take `--threads 8` out of `ExecStart` in the unit file itself (`/etc/systemd/system/wpaste.service`), because
a drop-in cannot remove one word of a line, and a drop-in that sets `ExecStart=` must put an empty `ExecStart=` line
before it, or systemd refuses the unit (two `ExecStart=` lines); then `systemctl daemon-reload` and restart. The
server's log says `Held polls: 24 of 128 threads (96 for uploads and downloads, 8 kept for every other request)` at its
start; `Held polls: none ...` there means fewer than 32 threads: a `--threads` on the command line or in
`GUNICORN_CMD_ARGS` wins over the file, or the file itself says fewer. (A `gunicorn.conf.py` from before 43d5c95 says 4
and has no hook, so the
server logs no `Held polls` line at all.)

The board page names each file of `static/` it loads by its content (`?v=` and the start of its SHA-256), and such a
request is kept by the browser for a year (`Cache-Control: public, max-age=31536000, immutable`) when the bytes it
sends have that version (judged from the bytes of the answer itself, so a file replaced while a request is served is
never kept under another version's URL), so a page load after the first asks for none of them; a file changed by an
update gets a new URL. A request without the version, or with another (a page loaded before an update), or a range or
a revalidation of one, gets the file as it is now and is revalidated on every load (`no-cache`), as are a plugin's
`static/` files.

> **Behind a reverse proxy?** Set `TRUSTED_PROXY_HOPS` to the number of proxies
> that set `X-Forwarded-Proto` and `X-Forwarded-Host` on a request (e.g. `1` for a single nginx that sets both; a header
> with fewer values than that number is not read). The server then reads the address it was asked for from those two,
> and the plain-text view of a board prints it before each file; otherwise it prints the one the proxy asked for,
> `http://` where the site is `https://`, say.
> Only a proxy, or this machine itself, should
> reach gunicorn's port: a proxy passes on requests with their heads whole, and
> gunicorn itself waits for the rest of one that a client begins.

**When strangers can reach it.** Uploads and downloads go at their client's pace, and a proxy that passes them on
as they come (frp, Caddy) can't shield the server from a client that stops: so they have 96 threads of their own, and
such a client can't hold up the other requests. When all 96 are taken, the next one gets its place all the same, and
one transfer is ended for it: first one of a visitor who is logged in to no board, then one of the visitor whose oldest
board was made last, and of equals the one that has moved nothing for the longest. A login counts wherever the transfer
goes: a browser that is logged in to a board of yours counts by it on every board, the public one and your newer boards
too; a script counts by the cookie it keeps, or by the code in its `X-TOTP` header on that code's board. So whatever
visitors with no login, or with boards made after yours, send, your upload or download goes on, however slow it is. A
request that is answered before its body has come has the rest read past and thrown away; a client that sends nothing
for two seconds after its answer is hung up on. In a browser, only the board's own page can write: a
POST that carries a cookie or an `Origin` header, as every browser's does, needs the header `X-Wpaste` too (any value),
which the page's script sends and nothing else in a browser can: not a form in a post, a page of another site, or a PDF.
`curl` and scripts send neither and need no such header, except a script that logs in and keeps the cookie: `curl -b jar
-H 'X-Wpaste: 1' ...`.

## Private boards

Open a private board by typing a name into the box in the top bar. Boards are
protected by a **TOTP** authenticator code — no usernames, no passwords.

- **New name** → a setup screen shows a QR code, an `otpauth://` link (tap it to
  add the board on the same phone), and the secret. Scan it, enter the code, and
  you're in. **Save the secret — it is the only backup.** Lose it and the board
  is gone forever. The secret is the 32 upper-case base32 characters the page
  offers (32 characters of A-Z and 2-7); setup refuses any other form with a 400.
  A board's display name is stored at most 64 characters long (a longer one is cut), and only when it leads to that
  board typed in the box (`My Board` for `my-board`); any other name is stored as the board's address name.
- **Existing board** → if it's private you're asked for a code; if it allows
  public reading you just see it.
- **Boards you have opened** → the button at the left of the box lists them by the name in their address, the last
  opened first, so a long random name for one afternoon needs no writing down: tap one to go there, or × to take it off
  the list. One that is gone is struck out and then drops off by itself. The list is kept in that browser only, where
  anybody who uses the browser can read it, and it is no login: a private board still asks for its code once the login
  has ended.
- A board owner (anyone holding the code) can set the board's **permission**
  level and **retention** (*Auto-delete*: `30m`, `4h`, `7d`; a number alone is seconds, `0` is never, empty is the
  site's default) from *Settings*, which asks before it saves a retention that deletes posts at once:

  | Level | Public can… | Code required to… |
  |---|---|---|
  | Private | nothing | read, post, delete |
  | Read-only | read | post, delete |
  | Append | read, post | delete |
  | Public | read, post, delete | change settings / delete board |

  Sessions: the last `MAX_SESSIONS` (default 7) logins per board stay valid; a
  newer login silently evicts the oldest device. A login lasts 31 days from the
  last page load; a logged-in board's tab left open asks for its page once a day,
  so it stays logged in.

**An empty board goes by itself.** A private board that holds nothing and that nobody has used for `EMPTY_BOARD_LIFE`
(31 days; `0` keeps every board) is removed for good: its code stops working, and its name is free for anyone. Using it
is posting to it, deleting from it, reacting there, and anything done while logged in: having its page open, or a script
that sends its code. So opening it at least once in every 31 days while logged in keeps it. A visit without a login
doesn't count, and a board that holds a post stays, however long nobody comes. The server's log says how many went, and
names none. When each board was last used is kept in `boards/.used`; while that file can't be written no board goes, and
the log says so. The time counts while the server runs: after more than a day without it, or with a clock that was
wrong, every board counts as used just then.

**A removed board comes back** from a backup of the server's data that was made while it was there; where the name has
been set up again since, this replaces that board, whose code stops working. With the server stopped, put its folder
back into `boards/` (a board that was never opened has none), add its row to the end of `boards.nsv`, which is the last
line of the backup's `boards.nsv` that begins with its name, and delete `boards/.used`, so that every board counts from
the next start. Then start the server. For a board `my-board`:

```bash
cp -a BACKUP/boards/my-board boards/
grep -a -P '^my-board\x00' BACKUP/boards.nsv | tail -n 1 >> boards.nsv
rm boards/.used
```

**Features on this board.** The same *Settings* turn features on and off for that board alone. Three make a board more
like a chat; each is off until the board's owner turns it on, and what they turn on or off shows on every open page by
itself:

- *Names*: a visitor types a name above the text box, once; their browser keeps it, for every board that has names, and
  sends it with everything they post (a tap on an answer button too), and the post's card begins with it, in a colour
  that the page works out from the name, so one name has one colour in every browser. With the field empty a
  post has no name. A name is what somebody typed, at most 64 characters: anyone who may post could write yours, so it is
  no proof of who wrote a post.
- *Replies*: *Reply* on a card puts that post above the text box, and what is sent next, whatever it is, answers it. The
  answer's card says whom and what it answers in one line, `↩ Ann: “the new version is up…”`, which goes to that post when
  tapped, or says that it is gone. What an answer button posts is a reply to its question.
- *Reactions*: ＋ on a card offers 👍 👎 ❤️ 😂 🤣 😮 😢 😡 🎉 🔥 👏 🙏 👀 ✅ 💯 💩, and the card shows what has been given and
  how often. Whoever may post may give each of them once to a post; a second tap takes one's own back. "One's own" is this
  browser's on this board, whoever sits at it, and another browser of the same person's is somebody else: a count is of
  browsers, not of people. A post takes 100 in all. Each one given or taken back is a change of the board, for which every
  open page fetches the list again, as for a post.

The other switches are the plugins' that put buttons on posts (see Plugins), each on until it is turned off: *Answer
buttons*, and *Open for PDFs, books, HTML pages, pictures and text*. What a board had while a feature was on stays with its
posts when it is turned off, and shows again when it is turned back on. The public board has no owner, so there the three
are off and every plugin is on.

**Wrong codes.** A board takes 10 wrong codes in a day (`TOTP_BOARD_MAX_FAILURES`), from everybody together. After that
a code alone no longer gets in, from anywhere, and the board asks for three in a row: the login dialog keeps the ones you
typed and waits for the next, which your app shows within 30 seconds. So a stranger who sends wrong codes costs you
about a minute, never the board; a login that still lasts needs no code at all. The server's log says when a board has
had its tenth, and names the board. Three codes of a million are right at any moment, so ten tries a day, every day for
a year, find one with a chance of about 1%. Three in a row are safe from any number of tries: a year of wrong ones, as
many as the server can look at (3,400 a second, measured), finds them with a chance of 3 in ten million, where two in a
row would be found with one of 27%. The count is in memory: a restart forgets it, and it goes with a deleted board.

### curl / headless

The front page renders as plain text for `curl`/`wget`. Scripts authenticate by
passing a live code in an `X-TOTP` header (stateless — it does not consume a
session slot), or the two codes before it and the live one together (eighteen
digits), which gets in on every day, also after ten wrong codes (above):

```bash
curl https://host/                                   # public board, plain text
curl https://host/b/myboard                          # a readable board
curl -H 'X-TOTP: 123456' https://host/b/myboard      # private board, headless
curl -H 'X-TOTP: 123456' -d 'message=hi' https://host/b/myboard/message
curl -H 'X-TOTP: 123456' -F 'text=@notes.md' https://host/b/myboard/message
```

`/messages` answers the board's live posts as JSON (UTF-8), newest first, for programs, not for a terminal: texts are as
posted (line breaks come back as LF, one leading byte-order mark is dropped, a byte that isn't UTF-8 shows as U+FFFD;
`/text/<id>` sends the stored bytes), so a control or format character in one reaches your terminal if you print it raw,
where the board's own address (the view above) replaces it. `messages` holds each post's `id`, `type`, `content` (a text
post's text, else its file's address), `filename`, `timestamp` and `buttons`, and, on a board with the feature on and only
for a post that has them, `name`, `reply` and `reactions` (Features of a board, below); then `last_update` (the board's
clock as of this list; `/last-update` answers it alone) and the board's `board`, `perm`, `authed`, `display` and `retention`.
With `?limit=N` (a whole number of 1 or more, at most 4,300 digits, with whitespace around it ignored; anything else is
a `400`) `messages` holds only the newest N posts, and `truncated` says whether posts were left out; every other field
is the whole list's.

`/last-update` answers `{"last_update": <clock>}`, the board's clock alone: an integer of nanoseconds that every change
of the board moves. With `?wait=<clock>`, the value it last gave as ASCII digits, the server may hold the answer until
the clock differs, at most 25 s, then answers the same way. A JSON reader that holds the clock as a double, as
JavaScript does, may send its own digits for it: the two are compared as doubles. The server holds a poll only while it
has a slot free (under gunicorn with 32 threads or more: `gunicorn.conf.py`'s 128 give 24), else it answers at once;
any other `wait` is the same as none, never an error. Two known limitations of held polls are in `docs/limitations.md`:
a stranger can hold every slot, and every open board then polls every 5 s as before; and over plain HTTP six windows of
one browser that each show a board leave it no connection for anything else, for up to 25 s.

```bash
c=$(curl -s https://host/last-update | python3 -c 'import json,sys; print(json.load(sys.stdin)["last_update"])')
curl -s "https://host/last-update?wait=$c"           # answers when the board changes, or after 25 s
```

```bash
curl -H 'X-TOTP: 123456' https://host/b/myboard/messages | jq '.messages | length'
curl -H 'X-TOTP: 123456' 'https://host/b/myboard/messages?limit=20' | jq '.truncated'
```

The plain-text view shows the posts alone, none of a board's names, replies or reactions (below). It is for a terminal,
so it replaces what a terminal acts on with `_`, in names and in text bodies alike: control characters (ESC, BEL and the rest), format characters such as U+202E (which flips the text after it)
and U+200B, lone surrogates, and the line and paragraph separators. Three characters that shape ordinary text stay
(the zero-width joiner of emoji such as a woman technologist, the zero-width non-joiner of Persian and Indic text, and
the soft hyphen), and so do spaces of every kind. The flags of England, Scotland and Wales are built from invisible tag
characters, which are replaced, so they show with `_` after the black flag (a known limitation). Newlines and tabs in a text body stay too. `/text/<id>` still sends the stored bytes as they are.

A text file sent as a `text` part (as `curl -F text=@notes.md` does; the page itself sends
only `.md` and `.markdown` files so, picked, pasted or dropped, and every other text file as
a file card) keeps its name,
and the page shows it by that name: `.md` and `.markdown` as Markdown, `.html` and
`.htm` as HTML, anything else (code, logs) as plain text. Markdown is CommonMark with GitHub's tables and `~~strikethrough~~`,
a line break in a paste kept as a line break, and in a `.md` or `.markdown` file a space, as in
other Markdown viewers, unless the line ends in two spaces or a backslash (markdown-it); a task list's `[ ]` and `[x]`
show as written. In Markdown, bold and strikethrough beside a Chinese, Japanese or Korean character need no space:
`**结论：**可以上线` is bold up to the colon. A single `*` keeps CommonMark's rule, and so do two before a closing mark or
after an opening one (`王**、李**` keeps its stars). A bare address is a link when it starts with `https://`,
`http://` or `ftp://` (`//example.com/a` stays text), and an e-mail address is a
link (`mailto:`); a bare `www.` address or domain is not. To keep a post quick to
draw, its tables get at most 8,000 cells added to short rows, and all its link
definitions write at most 100,000 characters: a row or link that would pass that
shows as text, a row with the rest of its table. A Markdown post that a browser can't
read in half a second shows its source, and so does one with more than 500 line ends,
links, pictures, code spans and pieces of emphasis in one paragraph; Show Rendered draws
it, however long that takes. Raw HTML, in a Markdown post
and in an HTML post alike, is outside these limits. On a board anyone may post to (the
default board, or a board at the Public or Append level) none of it is parsed before a click: an HTML post (a
`.html` or `.htm` file sent as a `text` part, or a paste that starts with `<` and does
not look like Markdown, which takes in a PHP or an XML paste) shows its source, and
Show Rendered renders it as HTML; a Markdown post shows raw HTML as text. A picture in a
post's text is a link there, in its own words (`![a chart](https://...)` reads "a chart") or
else its address, so that no site it names is asked for anything until somebody follows
the link; one inside a link (a badge) leaves its words in that link. So is
a sound or a video of an HTML post after Show Rendered, which then shows no background
picture and no picture in an SVG, and an element whose style might fetch something (it names
an address, or calls a function other than those of colours, sums, moves and the like)
without that style. A picture of at most 50 MB sent as a picture shows on every board. On
every board a paste
is Markdown when it has a fence, a link to an `http://`,
`https://`, `/`, `#`, `./` or `../` address, a table separator row, or `**bold**` at a line's start or after a space or
`(`, or two weaker signs (a heading, a list item, a quote, inline code, an underlined heading) and
no code hint (a shebang, a line ending in `;`, `{` or `}`, two `key:` lines), whatever tag it starts with; an HTML
comment and one heading are not enough. What starts as a diff does, or as a commit from
`git log`, `git show` or `git format-patch`, or is JSON, is plain text whatever it
holds, and a whole page (`<!doctype` or `<html` first) is never Markdown. On a private
or Read-only board a paste that starts with `<`, ends with `>` and holds only HTML's
elements or names with a hyphen, at least one of them without, is HTML, such as a log in a `<pre>`, but Markdown when a
fence, a heading, a list, a table or bold text follows a blank line in it and no
`<pre>`, `<style>` or `<script>` is closed in it outside of a fence or a span of
backticks (a report wrapped in `<details>`). A hostile post's Show Rendered can then
take up to 85 s to draw, or crash that one tab, in Chromium: the click is the visitor's.
On a private or Read-only board raw HTML renders. In a Markdown post there that is
comments (which stay hidden), HTML's elements for text, lists, tables and pictures, and,
whole, from an opening tag with an attribute to its closing one, `<svg>`, `<video>`,
`<audio>`, `<math>`, `<meter>` and `<progress>`; anything else in angle brackets shows
as the text it is (`<int>`, `<branch>`, `<script>`, a `<button>`), and so does a tag
with no attribute that its paragraph doesn't close (`pass -t <s>`, "the `<details>`
element"). A line that starts with the tag of a block (`<details>`, `<div>`, `<table>`),
or holds nothing but a tag and doesn't go on with a paragraph, is HTML whatever follows.
A post of formatting tags that the browser rebuilds in every block can take tens of
seconds to draw, or crash the tab, in Chromium (a known limitation,
`docs/limitations.md`). A post of lines of 49 nested `- ` or of blocks of quotes 99 deep
takes up to about 3 times as long to draw as a dense table of the same 64 KiB (a known
limitation, `docs/limitations.md`). A file that isn't UTF-8 (or holds a NUL byte), or is
over 64 KiB, is kept as a file instead: a download, with Open when a viewer shows it (see
Plugins). Pasted text (`message`) is stored with the line ends that were typed (a browser
sends each as CR LF; what `curl` sends, and a `text` file, is stored as it is) and shown
by what it looks like; a paste over 64 KiB is kept as a file named `<id>.txt`. The other
upload parts are `image`, `video` and `file`; a picture or a video that doesn't start as
one is kept as a file (an SVG, a playlist), and so is a raster picture over 50 MB, which
the page doesn't fetch by itself: its card has Open and Download. A file's name is stored at most 255 bytes of
UTF-8 (what ext4, XFS and btrfs allow one name, so a download saves under it); a longer
one is cut, keeping its extension (`report-….md` still shows as Markdown, `….tar.gz`
still unpacks). A file name must be sent in UTF-8, as browsers do: a part whose name
isn't makes the whole POST store nothing (a known limitation, `docs/limitations.md`). A
POST that stores nothing (a blank message, a `text` value that is not a file, a part
with no file name) answers `400 {"success": false, "error": "nothing to post"}`.

One that stores something answers `200` with `{"success": true, "message": "...", "posts": [{"id": "...", "type": "...",
"filename": "..."}, ...]}`: `posts` holds the new posts as they were stored, in that order (the pasted `message`, then
the `text`, `image`, `video` and `file` parts, each in the order sent). `https://host/b/<board>#message-<id>`
(`https://host/#message-<id>` on the public board) opens the page at that post and marks it for a moment; a login on the
way keeps it, the first scroll or send takes the post out of the address (so a reload stays on the board), and the
address of a post that is gone opens the board as usual.

**Features of a board, for programs.** On a board that has names or replies on (above), a POST to `/message` takes them as
two more fields of the form, in any order: `name`, and `reply`, the id of the post it answers. Every post of that POST
carries both, and the answer's `posts` have each one's `name` and `reply` as stored, or lack them: a board with the feature
off ignores its field. A `reply` that can't be an id is a `400` that stores nothing; whether the post is still there is not
asked. Send them with `--form-string` where curl's `-F` would read a value that starts with `@` or `<` as a file.

```bash
curl -H 'X-TOTP: 123456' -d 'message=done' -d 'name=Claude' -d 'reply=k7RmQ2xw' https://host/b/myboard/message
me=$(openssl rand -base64 18 | tr '+/' '-_' | cut -c1-22)                        # once, and kept
curl -H 'X-TOTP: 123456' -d 'emoji=👀' -d 'on=1' -d "me=$me" https://host/b/myboard/react/k7RmQ2xw
curl -H 'X-TOTP: 123456' https://host/b/myboard/settings                         # what can be switched, and how it stands
curl -H 'X-TOTP: 123456' -d 'on=names,replies' -d 'off=preview' https://host/b/myboard/settings
```

- `/messages` then says `features`, those of `names`, `replies` and `reactions` that are on (absent when none is). A post's
  `reply` is `{"id": ..., "name": ..., "text": ...}`: the answered post's writer (absent when it has none), and its first
  words, or for anything but a pasted text its file's name, whole; `text` is `null` when that post is gone. A text's first
  words are at most 100 characters of its first line that is not blank, a code fence or signs alone, without the marks it
  begins with (`#`, `>`, `-`, `*`, `+`, each with a blank after it) and without those of its `**` and backtick pairs. Its `reactions` are `[{"emoji": ..., "by": [...]}, ...]`, with the mark of each
  who gave it (below).
- `POST /b/<board>/react/<post id>` gives a reaction (`on=1`) or takes it back (`on=0`); it says what is to be, so the same
  sent twice does no harm. `me` is who gives it: 22 letters, digits, `-` or `_` that the sender makes up once at random and
  keeps, as only who has it takes the reaction back. The list shows everybody its mark instead, the first 12 characters of
  the base64url of its SHA-256, and every `200` answers the caller's, `{"success": true, "mark": "..."}`, by which a client
  knows its own. It needs what a post needs. `404` when the post is gone or the board has reactions off, `400` for an emoji
  that is not in the set, a `me` or `on` it can't read, and a post that has its 100.
- `/b/<board>/settings` takes `on` and `off`, names joined by commas, or a field for each, from the owner; every switch
  that is not named stays as it is, and a name it doesn't know is a `400` that changes nothing.

The names `default` and `main` are reserved for the public board, so no private
board can take them. **Upgrading?** A board already named `main` can no longer be
opened after the upgrade.

Only wrong codes are counted: looking up a board's name, successful setups and
logins are not limited (for the last two see `docs/limitations.md`).

### Admin (server operator)

There is no admin *account* — administration is done from the server shell while
the service is **stopped** (it edits the same files the running process caches).
The one exception is `admin plugins` (see Plugins), which is safe while it runs.
The commands work from any directory: they use the data in wpaste's own folder,
where the server runs. Run them with the Python the server runs with, which has
wpaste's packages: under the example unit (`wpaste.service.example`) that is
`/opt/wpaste/venv/bin/python3`; `python` below stands for it.

```bash
python app.py admin list                  # list boards (names shown as the curl view shows them, see above)
python app.py admin remove-board <name>   # delete a board and its data
python app.py admin regen-totp <name>     # new secret (logs everyone out); prints it and its otpauth:// address
```

`regen-totp` is the only recovery path for a lost secret — and means a server
operator can take over any board (they can already read every file on disk).

### A note on deletion / disk usage

Deleting a message, by hand or by retention, removes its file from disk. There
is no undo. A message whose file can't be removed stays (Delete answers `500`), so nothing is left on the disk that no
board shows. When a new board is given a name whose folder is still there (a removal that failed, a lost registry), the
folder is moved aside, to `<name>~<time>` in `BOARDS_DIR`, and the log names it.

**Upgrading from an older version?** Older versions renamed deleted files to
`<name>.deleted` and kept them (forever, or for `DELETED_RETENTION_TIME`).
`RETENTION_SIZE` and `DELETED_RETENTION_TIME` are gone; a config that still sets
them loads fine. Nothing reads the old `.deleted` files; remove them with:

```bash
find messages/ boards/ -name '*.deleted' -delete   # your BASE_DIR and BOARDS_DIR
```

Uploaded files are served under a policy (CSP, `POST_CSP` in `app.py`; PDFs
excepted) that lets an uploaded HTML or SVG page be viewed but run no script,
send no form and load no style sheet, font, picture, video, sound, script or
frame from elsewhere (a browser's own resource hint, a `<link>` that asks for a
connection or a page ahead of time, may still contact the site it names). What
the file itself holds shows (inline styles, `data:` style sheets, pictures and
fonts), and a style sheet, font, picture, video or sound at another address, on
the board or another site, does not, so put them into the file. A video or sound
opened by its address plays, where the browser plays its kind (under
`MEDIA_CSP`, which keeps the board's origin and still runs nothing). On a board
anyone may post to, a file's address shows only pictures (but no SVG), sounds,
videos, PDFs and plain text; any other file, an HTML page or an SVG too, is a
download there, so that on such a board no file's address opens as a page. Open
still shows the source of one (see Plugins), and a private or read-only board
shows it as before. So does a board that you have closed to strangers, with what
they posted before: their HTML files open as pages, and their texts' pictures
load. A post whose type would be JavaScript (`.js`, `.mjs`) is sent as plain
text, so no upload can run as a script on wpaste's pages.

A post the board draws (Markdown, HTML) is cleaned in the browser first (by DOMPurify), so that it can't act as the
page: it runs no script, sets no style sheet, sends no form (a form's fields and text stay, and do nothing), opens
nothing above the page and stays in its own box, off its card's buttons, and its ids and names are its own, so nothing
in it can label the board's own fields and buttons, or stand in for them or for another post's names. Links from one
place in a post to another, its labels and an inline SVG's gradients and arrowheads go on working, as do a link to the
top of the page (`#top`) and one to another post's card (`#message-<id>`). The page also carries a policy (CSP) that
lets no script run in it but wpaste's own script files, whatever got into the page, lets the browser send no form at all
from it, and lets no other site show the board in a frame. A script of your own (a visitor counter, say) that is pasted
into `templates/index.html` won't run either: put it into a file in `static/js/` and link that. One that another site
serves needs that site named in `PAGE_CSP` (app.py) too.

## Plugins

Plugins put buttons on posts and answer pages and actions for them, kept apart from wpaste's core and swapped without
a restart. Seven ship with wpaste: `preview` puts an **Open** button on every post a viewer plugin can show, and opens
it in a new tab; `pdf` is such a viewer, showing a PDF in the browser's own viewer; `epub` is another, showing an EPUB
book in a reader page of its own; `html` shows a post named `.html` or `.htm` on a private or Read-only board as the page it
is, with its own styles; `picture` shows a picture on its own, which the browser lets you see at its full size (an
image post, a file that is a picture, as one over 50 MB is kept, or, on a private or read-only board, a file named `.svg`,
whose scripts don't run); `text` shows a text file as plain text; and `options` turns a text post's options
blocks into buttons that post a reply.

The EPUB reader gives Open to a file post that is an EPUB book: a zip whose first entry is the `mimetype` file,
holding `application/epub+zip`, that the EPUB standard puts first in a book (then its name doesn't matter), or any zip
whose name ends in `.epub`, in any case. Some books put that file later in the zip, or compress it: such a book gets
Open only under a `.epub` name, so rename it before you upload it if it has another. A zip named `.epub` that holds no
book opens to a line, below the reader's bar, saying it can't be shown, and the bar keeps Download; so does a book
whose content is encrypted (DRM), with a line saying so. Any other file is not opened in the reader.
A chapter, or a file a chapter uses, that can't be read (a damaged entry of the zip, or one the zip lacks) doesn't stop
the book: a picture shows broken, and in place of a damaged or missing chapter a page says that this part of the book is
damaged (in a fixed-layout book a missing page is blank, or passed over). When a file that describes the book is damaged
(its `container.xml`, `.opf`, `encryption.xml` or a display options file), the book can't be shown. A book that doesn't
load, over a connection that is lost, says so, and a reload tries again.

The reader pages by a tap on the left or right third of the page, a swipe, the left and right arrow keys, Page Up and
Page Down, and Space (Shift+Space back). A swipe that starts on a sound or video player with controls is the player's,
so that its slider drags: swipe beside the player to turn the page. So are Space and the arrow keys while a player has
the focus: they play and seek (Page Up and Page Down turn the page all the same). In a book that is read from the right
(Arabic, Hebrew, much Japanese) the next page is to the left: a tap on the left, a swipe to the right, the left arrow
key and the bar's left arrow turn to it (in a book set in vertical lines the swipe goes up). A link to a page of the
book goes there, by a tap, a click or Enter; a link to an `http:`, `https:` or `mailto:` address opens in a new tab,
with no opener and no referrer (that page can't reach the reader's tab, nor learn its address); any other link does
nothing when tapped or clicked (one to `//host` too). A link opened in a new tab by a middle click, or the browser's
menu, goes to its own address instead (the reader sees clicks only): a link relative to the book (most are) opens a Not
Found page, a root-relative one (`/messages`, say, the public board's list as JSON) opens that path of the site, shown
with your login, and `//host` opens that host; each is a GET, which changes no post or setting beyond what any visit to
the board does. The bar has the file's name, a link back to the board, previous and next, how far in you are ("Opening…"
until the first page shows), and Download. It keeps your place in that browser only, in its local storage under
`wpaste-epub:<board>:<post id>` (the board's slug, empty for the public board); nothing goes to the server, and in a
browser set to block site data a book opens at its start. Safari deletes what a site's scripts stored (a place, a theme
choice, the name you typed for boards that have names, which reactions on a board are yours) after 30 days of use with no click, tap or key press on the site (scrolling doesn't count; WebKit's tracking
prevention, as its source had it on 2026-12-24); a web app added to the Home Screen is exempt for its own site. The
reader follows the board's theme as it changes; the pages of a fixed-layout book keep their own colours, the light ones
where a page has light and dark (its bar follows).

The book is drawn by foliate-js (vendored with four lines changed, see `docs/deps.md`). In the reader no script of a
book runs, nor any of wpaste's that a book names: the page runs only its own two scripts and the modules they import,
which carry a nonce made fresh for each answer (`epub_csp` in `plugins/epub/plugin.py`), and each chapter is under a
policy of its own too, which lets it run no script and send no fetch or form to the board or anywhere else. What no
policy stops the reader takes out of each chapter: frames, `<link>` elements that name anything but a file of the book
(hints to the browser among them), pings (one to the board would do nothing anyway: it can't carry `X-Wpaste`), every
`<meta http-equiv>` (a refresh among them) and the chapter's own choice of referrer. So a book asks nothing of any site,
nor learns your address or when you read it, until you follow a link in it. No file of a book is a page of wpaste's when it is opened on its own (its address pasted into a tab): an XHTML or
HTML chapter shows as text, and an SVG file, a picture or a page, is a page of no site, with no login of yours. Any
other file keeps its type when no script can run from a file of that type (a picture, sound, video, font, style sheet or
plain text); else it goes as plain text, and so does a playlist.

Known limits of the reader (each in `docs/limitations.md`): a book's fonts obfuscated the IDPF's way don't show over
plain HTTP off localhost (its text takes the browser's); in a fixed-layout book a chapter file the zip lacks shows a
blank page, or is passed over; a link to a file the book's spine doesn't list (a picture, a PDF), or to `tel:` or
`sms:`, does nothing when tapped or clicked; a link the browser opens itself (a middle click, Open in New Tab) goes to
its own address: a Not Found page for a link to another page of the book, the reader again for one to a place in its
page; a frame in a page of the book doesn't show; an SVG page of a fixed-layout book that names a style sheet by
`<?xml-stylesheet?>`, and whose own style picks elements by their place (`:first-child`), may show a part in the wrong
colour; a picture a book offers in several files (`srcset`, `<picture>`) shows the one its `src` names, which can be
less sharp on a dense screen; an SVG picture or page of the book opened in a tab of its own can contact the sites it
names; and, above, Safari's deletion of saved places.

The HTML viewer gives Open to a post named `.html` or `.htm` on a private or Read-only board: a file, or a text file
that arrived as a text post, whose card shows it without its style sheet. Open shows the page as its author made it,
with its styles, its inline SVG and its `data:` pictures and fonts, under the policy that every uploaded file is served
under (above): it runs no script, sends no form and loads nothing (a `<link>` that asks the browser to connect ahead may
still contact its site, as above). So an HTML report whose charts are drawn by a script shows without them, and one that
names a style sheet or a picture at another address shows without those; keep them in the file. A link in it may open a
new tab, where the page it names works as any page does. A phone lays out a page without `<meta name="viewport"
content="width=device-width">` about 980 px wide and shows it small, as it does on any site. UTF-8 shows in its own
letters whether the page names it or not; another encoding is the one that the page's own `<meta>` or byte-order mark
names, and where nothing names it (or a UTF-8 page holds a broken byte and no `<meta>` names UTF-8) the browser picks
one. The first 1 MiB decides. A PDF or a picture that bears such a name opens as what it is. On a board anyone may post
to, an HTML file is a download at its own address, its Open shows its source (the text viewer), and an HTML text post gets
no Open; a paste has no such name, so
this viewer never takes one.

The text viewer gives Open to a file post whose first 8 KiB are text: a log, CSV or JSON file dropped on the page, or a
text over 64 KiB that wpaste stored as a file. Open shows it as plain text, as it is, so an HTML file that the HTML
viewer doesn't take (above) shows its source and runs nothing. UTF-8, and UTF-16 that starts with a byte-order mark (what
Windows PowerShell 5.1 writes when it redirects output to a file), show in their own letters. A text in another encoding (Windows-1252, GBK, Shift JIS)
doesn't say which, so the browser picks one, and can show wrong letters: Chromium and Firefox guess it from the text,
WebKit (Safari) takes the device's own default, which goes by its language or region (Windows-1252 for English), and is
right only when that is the file's encoding (a known limitation, `docs/limitations.md`). This viewer gives no Open, only
the file link, for most binary files, UTF-16 without a mark, UTF-16 that is broken after its mark, and a text in another encoding that
holds a control byte only a binary file holds (a bell or a backspace from a terminal, say). Only the first 8 KiB decide,
so a file that is text there and binary after gets Open too, and shows its bytes as text.

### Options reply

A text post may offer choices in options blocks. A text post is a paste, or a text file that arrives as one: the
`wpaste` command sends a UTF-8 file with no NUL byte, up to 64 KiB, as a text post, unless it is an image (an SVG, say),
a PDF, PostScript or RTF document, or only blanks; those go as files. A longer text is stored as a file, and so is a
UTF-16 file, and a file post gets no buttons; the page sends only a `.md` or `.markdown` file as a text post, so any
other text file picked, pasted or dropped on the page gets none. Each option becomes a button on the
post for a visitor who may post on the board, and a tap posts `re <id>: <option>` on the same board (`<id>` is the
question's post id), which shows about half a second after the tap (later if its POST answers later), without waiting
for the next poll; a "Sent" says so where the list's top is off screen. An agent can post a question this way, and the user answers by a tap. A block, shown here inside a
fence of four backticks so that this README, posted to a board, makes no buttons (another fence hides what is inside it,
below):

````
```options
Deploy now
Wait until tomorrow
```
````

The rule: a block is a fence as Markdown draws it, and its buttons are the lines a reader sees inside it. It starts at a
line that is ```` ```options ```` (the word in any ASCII case, spaces or tabs allowed before and after it, nothing
before the backticks and nothing else on the line: this start line is the plugin's own syntax) and ends where Markdown
closes a fence: at a line of up to three spaces, then three or more backticks, then only spaces or tabs; or at the
post's end when none comes, as Markdown draws a code block left open. Each other line in it is an option, the blanks at
both its ends dropped; a blank line is none; an option given twice is one button (`Yes` and `yes` are two); a post gets
buttons for its first 32 options, and the rest show only in its text. An option of more than 200 characters gets no
button and does not count toward the 32 (it still shows in the text): the browser's layout of a label with no space to
wrap at grows faster than its length (one label of 43,500 characters took WebKit 15.5 s), and the cap keeps a card's 32
buttons to a fraction of a second. Another fence hides what is inside it: a line that opens a fence as Markdown draws it
(up to three spaces, then three or more backticks with no backtick after them on the line, or three or more tildes, with
any word after them) opens another fence, nothing inside it is an option or a start until it is closed (by the same
character, at least as many times as it was opened, with up to three spaces before it and only spaces or tabs after it),
or until the post's end when there is no such line. So a post that shows the syntax inside a fenced example, as above,
makes no buttons. No block: a start of `~~~` or of four backticks, an indented one, one in a list or a quote, or one
with another word after `options` (the page's Markdown may still draw any of them as code). The block itself still shows
in the post, as code when the post renders as Markdown.

Where the rule and the page can differ. The rule reads Markdown's fences in every text post, whatever the page draws: in
a post the page shows as plain text (a `.txt` file, or a paste with no Markdown sign) the lines show as text and get the
same buttons, and a line there that looks like a fence still opens or closes one for the rule. The rule sees a fence
only at a line's start, so in a list item it reads one by that line's indentation, as at the top level (a fence line
counts when it is indented up to three spaces), where the page reads it from the item's own indent. The two agree on a
list's code block that opens on a line of its own, is closed inside its item and whose fence lines are all indented up
to three spaces, or all four or more. They can differ on one that opens on the list mark's own line (`` - ```sh ``) and
is closed up to three spaces in, on one that is left open, that a line outside the item closes, or that has a fence line
of each kind: then the lines after it can get buttons the page draws as code, or none for a block the page draws (a
known limitation, `docs/limitations.md`). In a quote the start needs column 0, so a block inside a quote is none. An
HTML block is not parsed: its lines are read like any others, so a block inside one still gets buttons and a fence line
inside one still hides what follows, though on a private or Read-only board the page draws those lines as HTML. On a
board anyone may post to (the default board, or a board at the Public or Append level) the page shows an HTML post's
source and a Markdown post's raw HTML as text, so those lines show there.

A button POSTs to `/p/options/<id>` (`/b/<board>/p/options/<id>` on a named board) with the option in the form field
`value`; it answers 204, or `400 {"success": false, "error": "nothing to post"}` for a blank value. Nothing checks that
the value is one of the post's options: whoever may tap may post any text anyway.

**Whose word a reply is:** a post records no author (a name, on a board that has names, is what somebody typed), and
anyone who may post on a board may post `re <id>: <anything>`, by a button or by hand. On the public board or an append
board a reply is anyone's word. On a board that only its owner, and the programs the owner runs, can post to, a reply is
the owner's tap or words only as long as none of those programs writes such a line by hand; for anything hard to undo, ask
the owner to confirm another way.

### Installing, removing, turning off

A plugin is a folder `plugins/<name>/` beside `app.py` (beside its real file, when `app.py` is a link), holding
`plugin.py`. Its name is lower-case letters, digits, `-` and `_`, starting with a letter or digit, and is its address
(`/p/<name>/...`). Folders starting with `.` or `_` are skipped, so install a plugin whole: copy it to
`plugins/.<name>`, then rename it to `plugins/<name>`. Remove one by deleting its folder (or renaming it back to
`.<name>`). Nothing needs a restart: the server notices at its next board poll, list or plugin request
(`/last-update`, `/messages`, `/p/...`), so an open board shows the change within one poll: 5 s, or up to 25 s
where the server holds polls. Only plugin folders and `plugins.disabled` reload live: a pull or any other change to
wpaste itself (`app.py`, its pages and scripts) needs a restart of the server, since a running server keeps its own code
and its cached page and would serve them beside newer files.

```bash
python app.py admin plugins                  # every plugin folder, on or off, and what is wrong (see below)
python app.py admin plugins disable <name>   # turn one off (plugins.disabled lists it, one name per line)
python app.py admin plugins enable <name>    # and on again (also clears a listed name whose folder is gone)
```

A board's owner can also turn a plugin that puts buttons on posts off for their own board alone, in its *Settings*: there
its buttons, its page and its action are gone, and everywhere else it stays.

Unlike the other admin commands, these are safe while the server runs: they only edit `plugins.disabled`, which the
server watches (`python` is the server's own, as under Admin above). They act on the `plugins.disabled` beside the
`app.py` they run as, so run the `app.py` in the server's working folder (its `WorkingDirectory` under systemd); each
reply names the file it read or wrote, but the refusal of a name with no plugin folder, which names the plugin folder.
The listing reads each plugin without running it, and says why the server will leave one out wherever that shows
without an import, in the words of the server's log: a bad name, no `plugin.py`, a `plugin.py` that doesn't parse or a
`REQUIRES` it can't read, a requirement that is missing, off, failed, left out or on a cycle; for a plugin that is
off, what turning it on would give (`if turned on: requires preview: off`). An error a plugin raises when it is
imported shows only in the server's log. Whether a plugin loaded is in that log, one line per reload, the first at the
first board poll, list or plugin request after the server starts (under systemd, `journalctl -u wpaste`). A
plugin folder dropped in or renamed reloads too, so a bad name shows there at once (not a folder whose name starts with
`.` or `_`, which is no plugin folder: one copied in as `.<name>` reloads when it is renamed to `<name>`):

```
plugins: loaded pdf, preview; skipped mine (SyntaxError: invalid syntax (plugin.py line 3))
```

A plugin left out because a library it imports is missing is not tried again when the library is installed, only at
the next reload, which a change in `plugins.disabled` starts, or one in a plugin folder (to any file but those the
server reads fresh or leaves alone: its top-level `static/` and `templates/`, `__pycache__`, names starting with a dot,
and `#...#` files; see "Writing one"): touch its `plugin.py`, or turn it off and on again.

A plugin of your own lives in the deploy checkout, untracked. Name it distinctively: a later release that ships a
plugin of the same name stops the fast-forward pull.

### Security model

A plugin is trusted code with the server's own rights, not a sandbox: install only code you would put into wpaste
itself. The core checks the board's permission before any plugin page or action runs (read for a page, post for an
action), looks the post up on that board only, and hides action buttons from a visitor who may not post. Every answer a
plugin gives gets `X-Content-Type-Options: nosniff`, and, unless it sets a policy of its own or is a PDF, a strict
default CSP (scripts only from wpaste's own files, no `<object>` or `<embed>`, no form posts, no framing by other
sites); a PDF goes out with none, as `/file/<id>` sends it: a PDF can't script wpaste, and browsers have refused to show
one under such a policy (Chrome, in a 2018 report; Chromium 159, driven by Playwright, showed one under it, and under
a sandbox, when checked on 2026-12-07; Safari is unchecked). Neither an upload nor a plugin's page or action answer is
ever sent under a JavaScript type (it goes out as `text/plain`; a plugin's own `static/` files keep their type), so
`script-src 'self'` never lets a post run as wpaste. A plugin's `static/` folder is public: anyone can fetch its
files, with no board and no login.

What the server contains is an honest plugin's mistakes: anything a plugin raises at import or in a hook (any
exception, `sys.exit()` too) and a return of the wrong type or shape cost that plugin its buttons on that post or its
answer (a 500), logged once per reload (each different failure once: its exception's type and the lines its
traceback runs through, each line once, whatever its message; of two headers the server would refuse for the same
reason, a name or a value, from the same lines of yours, only the first is logged), and the board goes on. Not
contained, and not a bug to report: an object made to misreport or raise when the server inspects it (its class,
hash, equality, truth, iteration or text), code that changes the server's process (patching wpaste or a library,
exiting it), work a hook leaves to run after it returns (a thread, a callback), and a hook or an import that hangs (see
`docs/limitations.md`). A plugin has the server's own rights, so no guard stops one that means harm.

### Writing one

`plugins/<name>/plugin.py` may define any of these (a plugin with none of them just loads). The examples name Flask's
objects as `flask.<name>` (`import flask` at the top of `plugin.py`), or import them by name (`from flask import
abort`):

- `REQUIRES = ['preview']`: plugins that must load first. One literal list (or tuple) of names, set at the top level
  of `plugin.py` and read from the source without running it, so the server knows what to load first. The plugin may
  not change it as it runs (`+=`, `.append`, an assignment inside an `if`, a star import, `globals()`): the server
  compares the module's `REQUIRES` after the import and leaves the plugin out (`REQUIRES changed at import`) when it
  differs. When a requirement is missing, off, failed or left out, this plugin is left out.
- `buttons(post, ctx)` returns a list of buttons, each `{'label': str, 'kind': 'page' or 'action'}` with an optional
  `'value': str`. It runs for every post each time a board's list is built, so it must be cheap: decide from the
  post's fields, its text, or a few bytes of a file, never by reading a big file. A board's list is built when the
  board has changed (a post, a delete, a setting, a login, the logout of a live session, a plugin reload, an action,
  an expired post's purge), for each kind of visitor that may read the board (logged in or not), and kept until the next
  change, with no request: so `buttons` runs at most once per change for each kind of visitor that may read the board
  (changes made before the rebuild runs are one, and a request that finds its list missing or out of date builds it for
  every other that waits), and decides from the post, your plugin's files and what your actions on that board store,
  never from who asks, the time of day or an outside service (a list keeps its answer until the board changes or its
  oldest post expires). `flask.request`, `flask.session` and `url_for` are not there (each raises, which costs your
  buttons, logged): use `ctx.url()` and `ctx.static_url()` for addresses. Action buttons go only to a visitor who may
  post, whatever you return. A plugin keeps no data in its own folder: a write there (a `buttons` hook's too) changes the
  plugin, which reloads at the next poll, so a hook that writes there reloads the plugins at every poll. A malformed
  button is dropped; an exception costs your buttons on that post and is logged once per reload. A plugin with `buttons`
  has a switch in every private board's Settings, on until the board's owner turns it off; the board is then without the
  plugin (no hook of it is asked for a post there, and its page and action answer 404).
- `SWITCH = 'Answer buttons'`: what Settings calls that switch, a few words that say what goes with it; without one it is
  the plugin's name.
- `page(post, ctx)` returns anything Flask takes as an answer (a string, a dict for JSON, a `Response`, what
  `ctx.render` gives); returning nothing is a 500. A page button opens `/p/<name>/<id>` (on a named board
  `/b/<board>/p/<name>/<id>`) in a new tab, with `?value=` when the button has one. A page answers a GET, which passes
  with read permission, so a page must only read: the server checks read permission only, and refuses `ctx.post_text`
  in a page, but can't stop code of yours from writing (a plugin is trusted code). Anything that writes is an
  action.
- `action(post, ctx)`, the same for an action button, which POSTs to that address with its value in the form field
  `value`, read as `flask.request.form.get('value')` (a button without a value sends none; a page of your own may send
  a form's body, by script, of up to 100 fields and 128 KiB; `name` in it is the visitor's, where the board has names: see
  `post_text`). It needs post permission:
  anything that writes is an action. An action that returns nothing (`None`) answers 204, done. Every answer of your
  action moves the board's clock, whatever its status and whatever you stored (you may have stored before it failed or
  redirected), so every open page of the board fetches the list again and draws the buttons your action may have
  changed. The board page shows no body: it opens its login dialog on a 401, shows "Sent" on a 2xx, "Action failed" on
  any other answer but a 502, 503 or 504 (the browser follows a redirect, so the answer it ends on counts), and refreshes
  the board whatever the answer. From the tap until the answer has come and half a second has passed, the card's plugin
  buttons take no tap and the board isn't redrawn (but for a board that turns out closed to the visitor, which shows its
  locked panel at once), so a double tap runs your action once, and one that slips runs no other. When no answer comes
  (the connection broke, a proxy answered 502, 503 or 504 in the server's place, or 30 seconds have passed), the page
  says that it may have arrived and to check the list before trying again, and the buttons take taps again, even if your
  action finishes later; a tap then runs it again, so answer well within that. A page of your own that posts (to its own
  action, say) does it by a script's fetch with the header `X-Wpaste`: the server takes no form's POST.
- `can_preview(post, ctx)` and `preview(post, ctx)`, both, for a viewer (`REQUIRES = ['preview']`): `can_preview`
  returns `True` when you show this post; anything else is no, a truthy value of another type too (the bytes you
  read, a string). It runs for every post each time a board's list is built, so it must be cheap, as `buttons` must,
  and, like `buttons`, with no request, at most once per change for each kind of visitor: decide from the post. The
  preview plugin asks again, in the request, for the one post whose Open is opened, so the answer must be the same then.
  `preview` is your answer to Open, anything a page may return: `ctx.send_post('<media type>')` to have the browser
  show the post's own bytes (inline, under wpaste's own headers), or a page of your own with headers of your own
  (`flask.Response(ctx.render(...), headers={'Content-Security-Policy': ...})`; the strict default CSP when you set
  none, unless the answer is a PDF). Viewers are asked in name order, and the first that says yes gives the post its
  Open; when its `preview` then fails, Open answers 500 and the server's log names your plugin, once per reload: fix
  it or turn it off. A plugin with only one of the two is no viewer.

`post` is the post, read-only: `id`, `board` (the board's slug, `None` on the public board), `type` (`text`, `image`,
`video` or `file`), `filename`, `timestamp`, `size`, `url` (its file's URL), `text()` (a text post's content, else
`None`) and `open()` (its bytes, read-only).

`ctx` is your plugin for this post: `name` and `requires` (your plugin's name and `REQUIRES`), `render(template,
**vars)` (your `templates/`, always escaped whatever the file's name; a variable may have any name but `self`, Jinja's
own name for the template, which `render` refuses), `static_url(path)` (your `static/`, served at
`/p/<name>/static/<path>`), `url()` (this post's address for your plugin), `plugins()` (the ctx of every loaded plugin
that is not turned off on the post's board, for this post, in name order), `defines(hook)` (whether that plugin's
`plugin.py` held a function of that name once imported), `call(hook)` (runs it as `hook(post, ctx)`; `None` when it has
none or it raised, which is logged once per reload), `answer(hook)` (runs it as the answer to this request, as the server runs a page or an action: how preview
answers Open with a viewer's `preview`), `anyone_may_post()` (whether strangers may post to the post's board: there
send no post under the type of a page, HTML or an SVG, or a stranger's opens under the board's address), `send_post(mime=None)` (wpaste's own sending of the post's bytes, inline, as
`mime` when given, its parameters as given (`'text/plain; charset=utf-16'`; a bare text type gets `charset=utf-8`), else
as `/file/<id>` sends it; never as JavaScript), and, in an action only, `post_text(text)` (posts
a text to the post's board, and returns the new post's id, or `None` for a blank text; where the board has names on, that
post carries the name of who tapped, and where it has replies on, it answers the post it was tapped on).

A page of your own can take the board's theme: load `/static/js/theme.js` as a blocking script in its `<head>`, before
any stylesheet, and `/static/css/style.css` for the palette (`--bg`, `--surface`, `--ink`, `--muted`, `--accent`,
`--border` and the rest, as variables on `:root`). theme.js sets `data-theme` (`light` or `dark`) on `<html>` before the
first paint and keeps it current while the page is open: a flip of the switch on a board in another tab, the device
turning light or dark, the page coming back from the back/forward cache. Each time that changes what shows it fires
`wpaste-theme` on `window`: redraw then whatever you draw in the theme's colours that CSS doesn't follow by itself (a
frame's own document, a canvas). It fires it at its first apply too, before your page's own script has run, so draw
once at load as well. The default CSP loads both, theme.js by its `script-src 'self'` and style.css by its
`default-src 'self'`; a page under a policy of its own allows them in it (the EPUB reader gives theme.js its nonce).

A page's or an action's answer of a text type (`text/*`, JSON, JavaScript, SVG) is gzipped for a browser that
accepts it, from 256 bytes, as a 200 only; a body marked `direct_passthrough` (what `ctx.send_post` sends, any
`send_file`) goes out as it is. Never put a secret in a page beside text a visitor chooses (their file name, a query
parameter): its compressed size would tell the secret, a byte at a time (the BREACH attack). A value made new for
every answer, as the EPUB reader's nonce is, is safe.

In a page, an action or `preview`, `flask.request` works as usual (not in `buttons`, nor in a `can_preview` that a
list's build asks: those run with no request). An HTTP error you raise (`flask.abort(404)`) is your answer; anything
else you raise (`sys.exit()` too) is a 500, logged once per reload, and the server goes on. A body you generate (a
generator, a streamed `Response`) is read whole before it goes out, so what it raises while it runs is your answer or a
500 the same way, and an item in it that is neither text nor bytes is a 500, never a cut-off answer. A body marked
`direct_passthrough` goes out as it is, as a stream, after your function has returned: the file `ctx.send_post` sends,
any Flask `send_file`, or a `Response` you mark so yourself, whose own code then runs outside the server's guard. A
status or a header the server can't send is a 500 too, logged under your plugin, checked as gunicorn checks them: a
status that isn't three digits, a header name holding a space, a colon or another character a name can't hold, or a
header value holding a character other than space, tab, printable ASCII and U+0080 to U+00FF (an en dash or a curly
quote pasted into a policy, an escape character).

Your hooks are the functions `plugin.py` holds once it is imported, read then and never asked for again: one you add
later, or a module-level `__getattr__`, is not seen. Import your own helper files relatively (`from . import helper`),
at the top of `plugin.py`, never inside a function: a helper imported later is read from disk when it is first
imported, so it can be newer than the `plugin.py` that asks for it. Never use a plain `import helper`, which looks on
Python's own path, not in your folder: it fails, or finds another module of that name. A helper folder is a package,
with an `__init__.py`, and lives outside your top-level `static/` and `templates/` (the server doesn't look there for
changes).

The server reloads when any file in your folder changes, but those in your top-level `static/` and `templates/` (read
fresh on every use), in `__pycache__`, any whose name, or a folder's, starts with a dot, and any named `#...#` (an
editor's swap or autosave file); so a plugin never writes into its own folder (one that did would reload on every
request), and helper folders are real folders, not links (the server doesn't follow links when it looks for changes).
Each reload imports your plugin afresh, run by the request that found the change, so keep the import itself cheap;
your module's own variables start over, but what the import did to objects outside it (a handler added to a shared
logger, say) is done again on top. A replaced version is freed once no request is still using it, so never keep `ctx`
past the call (in a module variable, a thread or a callback): a kept `ctx` holds that whole version of every plugin in
memory, as anything of yours left in an object outside your module (that logger's handler) holds your module.

Your functions run on the server's request threads and must not block: a hook that hangs holds a thread, and once every
thread is held by hooks that never return (128 by `gunicorn.conf.py`, which the example unit uses; the board polls the
server holds are not such hooks: each ends on a change or within 25 s) the site stops until a restart (see
`docs/limitations.md`). `buttons` and `can_preview` run on `wpaste-lists` too, the one background thread that rebuilds
every board's list after a change: a hook that hangs there holds that thread, so nothing is rebuilt in the background
any more, and each request for the list it was building waits for it, holding its own thread; a hook that hangs while a
request builds a list holds that request's thread, and the background thread too once its round reaches that list (both
wait for that list's build). Your import runs on the thread of the request that found the change (a board poll, a list,
or a plugin's page, action or file): one that never returns holds the reload, so no later plugin change loads until
you take the plugin out and restart.

The whole `pdf` plugin, as an example:

```python
'''pdf: Open shows a PDF in the browser's own viewer. A viewer for the preview plugin.'''
REQUIRES = ['preview']


def can_preview(post, ctx):
    # Asked for every post on every list build: a file post's first 5 bytes decide, never the whole file.
    if post.type != 'file':
        return False
    with post.open() as f:
        return f.read(5) == b'%PDF-'


def preview(post, ctx):
    # Inline, as /file/<id> sends it: with no CSP, since browsers have refused to show a PDF under a restrictive one.
    return ctx.send_post('application/pdf')
```

## Features

![The public board](etc/screenshot-board.png)

- Text, Markdown, HTML, images, videos, and any other files — several at once
- Text files keep their name and show by it (`.md` as Markdown, code as plain text); SVG files show inline, except on a board anyone may post to, where they are a download like any other file and a picture named in a post's text is a link
- Paste (<kbd>Ctrl/⌘</kbd>+<kbd>V</kbd>) or drag and drop anywhere on the page, or pick files; a picture or another file pasted into the text box is sent too, when the paste brings no other text, and cells from Excel or a paragraph from Word, which bring a picture of themselves, are pasted as the text they are. Each file shows as what it is (a picture picked under *Others* is a picture), a bar shows how far an upload is and how it ended (when no answer comes, the post may still have arrived, and the page says to look before sending again; a connection that breaks just then can leave the post there twice; a file that can't be read, such as a folder, stops the send before anything has gone), *Send* is *Stop* while what the form sends goes (a paste or a drop has no *Stop*), and what was typed and picked stays until it has been sent (when the board asks for a code first, as its login has ended, the page sends it once the code was right)
- *Copy* gives back exactly the text that was pasted; <kbd>Ctrl/⌘</kbd>+<kbd>C</kbd> with nothing selected copies the newest message
- Delete messages one at a time or all at once; messages expire on their own (`RETENTION_TIME`)
- Live updates across every open browser
- Long boards open fast: as soon as its script runs the page asks for the newest posts on their own, and then for the whole list, so the first screenful shows before the whole list has come; the server keeps each board's list, compressed, until the board changes or its oldest post expires; the page shows the first screenful of posts before it draws the rest, its scripts and styles stay in the browser's cache until they change, pictures load as you scroll to them, videos ask the browser for only their length and size until played, and the browser skips drawing posts off screen; a text over 64 KiB is kept as a file, and the page, the list and the scripts are compressed
- Arabic and Hebrew read from the right: the text box, each line of a plain post and each top-level block of a Markdown one take their direction from their first letter. Code in a Markdown post reads from the left, and each line of a code block takes its own direction
- A long text post that holds right-to-left characters (Arabic, Hebrew, or an invisible direction mark such as U+200F) wraps after any character, mid-word, because Safari's engine can freeze on text that runs in both directions ([WebKit bug 336117](https://bugs.webkit.org/show_bug.cgi?id=336117); real Safari was not checked): a plain post of more than 1,600 characters with a single such character, from end to end; the blocks of a Markdown post that hold one, once they come to more than 500 characters; and an HTML post all through, once it passes 500. *Copy* still gives the text as it was posted. What can still be slow, and when this goes: `docs/limitations.md`
- Light and dark themes: the page follows the device's setting, and the switch in the top bar picks one instead (remembered in that browser; switching back to the device's own scheme makes it automatic again). In dark, a post that sets its own colours shows on a light card
- Private boards protected by an authenticator-app code (TOTP), a list of those this browser has opened, and none left over: an empty one that nobody uses goes by itself
- Boards that are more like a chat, where their owner wants that: names that the browser remembers, replies that lead to what they answer, and emoji reactions, each turned on in the board's *Settings*
- Plugins: buttons on posts and pages for them, swapped without a restart (PDFs open in the browser's viewer, HTML reports as the pages they are, pictures on their own at full size, EPUB books in a reader that keeps your place, text files and logs as plain text, and a post's choices as buttons that reply)
- A plain-text view and headless posting for `curl`

![A private board's settings](etc/screenshot-private-board.png)

Storage uses [TSVZ](https://github.com/yufei-pan/TSVZ).
