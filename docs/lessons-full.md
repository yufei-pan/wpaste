# Lessons (full)

Entries before 2026-12-01: `docs/lessons-full-2026-11.md`.

## 2026-12-05 The page carries the board's state
- Changed: the page (`/` and `/b/<slug>`) is drawn in the board's state. The template draws the board strip, the locked
  panel for a private board seen logged out, and hides the compose box and Delete all, decided by the server's own
  permission matrix (`can()`), so the first frame is already right. A named board's page also carries the board's state
  in `data-board-state` on `body`: the fields `/messages` answers beside the messages (`board`, `perm`, `authed`,
  `display`, `retention`), made by the one function both use (`board_fields`). The page's script takes them through the
  same function it takes each `/messages` answer through (`takeBoardState`), works out from them whether the board is
  locked, and draws the same markup again as soon as it runs, which binds the buttons; the polls only update it. The
  template and the script each make the strip's and the locked panel's markup, and each names the other. The default
  board and a board that doesn't exist carry no state; the latter is drawn private and logged out, as before. The page
  counts as logged in by its session cookie alone (`session_authed`), never by a code in its URL. `retention` comes too
  because Settings now shows from the first frame: opened before the first answer, it would have shown an empty
  retention, and Save would have put the board back on the site's default. It comes only to a visitor who can read the
  board, as `/messages` would answer it; anyone else learns no more than `/access` tells.
- Why we had to change: a named board's page started as private and logged out until its first `/messages` answer. On a
  public, append or read-only board, or a private one the visitor was logged in to, the strip read PRIVATE and then
  changed, and the compose box and Delete all appeared a moment after the page drew, moving everything below them; at
  320px Delete all's arrival added a row to the top bar. The first version of this change (the same day) carried the
  state only for the script, which drew it when it ran. A review that logged every frame found Chrome drew one first in
  5 of 6 warm loads: an empty board strip, and on read-only, private and append boards seen logged out the compose box
  and Delete all, for 9 to 29 ms, about 50 ms with a mobile round trip and over a second on a slow first visit; the
  strip's arrival then pushed the page down about 69px at 390px. That version also told an anonymous visitor a private
  board's retention, which no endpoint tells them.
- Original design was wrong because: the server knew the board's permission and the visitor's login when it rendered the
  page, but the page learned them only from its first poll and guessed until then; the guess was wrong for every board
  but the kind it guessed. The first fix still left the drawing to the script, on the belief that a script at the end of
  `body` runs before the first frame; it does not, even with every file cached.
- Lesson: whatever decides a page's layout is in its HTML as the server draws it: a script at the end of `body` runs
  after the browser's first frame, even with a warm cache, so a page that waits for it shows its defaults first. The
  script then draws the same from the same state, in the shape its poll answers and made by the same function, so its
  first redraw moves nothing and the poll only updates it; where the template and the script each make the same markup,
  each names the other. A client that starts from a guess redraws whatever the guess got wrong. The state is what its
  own polls will answer: here the session cookie, not a code in the URL that the polls never send (and counting a wrong
  one there would let an old bookmarked code lock the board). And the page tells no more than the endpoints it stands
  for: the retention only to a visitor who can read the board.

## 2026-12-05 A login, or the logout of a live session, moves the board's clock
- Changed: a login, and the logout of a live session, move the board's clock (`/last-update`), as a post or a settings
  save does, so every page of the board that still polls fetches `/messages` again on its next poll and draws who is
  logged in now (a page locked on a private board stopped polling at its 401).
  A logout that ends no live session (no cookie, or one whose session already ended) moves nothing, so no one can make
  every polling page fetch the board again by logging out of nothing.
- Why we had to change: `/messages` answers `authed` beside the messages, and the page draws the compose box, Delete all
  and the strip's Settings and Log out from it, but the page fetches `/messages` only when the clock moves. A browser's
  tabs share one cookie: after a logout in one tab, another tab on a read-only board kept the compose box and Delete
  all, and a post there failed with "Login required"; after a login, the other tab stayed logged out until something
  else moved the clock (a post, a delete, a settings save).
- Original design was wrong because: the clock moved on what changes the messages and the board's settings, the parts
  of the answer that are the same for every visitor, but not on the visitor's own login, which the answer also carries
  (`authed`) and the page draws from.
- Lesson: a poll's clock moves whenever anything in the answer it guards changes, the caller's own login too; else an
  open page keeps that part stale until something unrelated moves the clock.

## 2026-12-05 Only a change sends the session cookie
- Changed: `SESSION_REFRESH_EACH_REQUEST` is off. The session cookie is sent by a setup, a login, a logout of a board
  the cookie holds, a board's deletion, and a page load (`/`, `/b/<slug>`) while the cookie holds a login (`index()`
  marks the session modified), so its expiry (Flask's default `PERMANENT_SESSION_LIFETIME`, 31 days) still counts from
  the last visit. A poll (`/last-update`), `/messages`, a 401, a post's file and a static file no longer send it. A page
  left open for longer than that without a reload now outlives its login, where each of its polls used to push the
  expiry on: a private board locks at its next poll; a read-only or append board keeps its logged-in controls until a
  send fails (a known limitation, approved 2026-12-05).
- Why we had to change: Flask re-sends a permanent session's cookie on every answer by default, holding what that
  request carried. A browser's tabs share one cookie, and each open page polls every 5 s. A poll sent before a login in
  another tab and answered after it wrote the old cookie back over the login's: the login showed, then the page locked
  again. A review reproduced it: with 1.5 s of latency on a polling tab, a login in another tab was lost 7 s later; with
  a tight loop of polls, 19 of 30 logins were lost. Each lost login had also taken one of the board's 7 session slots.
  The race is older than the page-state change of the same day.
- Original design was wrong because: to keep the expiry counted from the last request, every answer wrote the cookie,
  so a request that only read the session could overwrite a newer one. The browser's cookie is shared state, and it
  was written by every reader.
- Lesson: a cookie that a browser's tabs share is sent only by an answer that changes it, or that means to push its
  expiry on (here a page load, which is not in flight across a login the way a poll is), never by every answer: an
  answer that sends back what its request carried writes it over whatever changed while the request was in flight.

## 2026-12-07 Uploads are never JavaScript
- Changed: a post's bytes go out through one function, `send_post_file`, which `get_file` (`/file/<id>` and the rest)
  and a plugin's `ctx.send_post` share. It sends a post whose type would be JavaScript (`.js` and `.mjs`, or any type
  in the WHATWG list of JavaScript MIME types, whatever a caller asks for) as `text/plain`. A `.js` post opened
  directly now shows as text; it still downloads byte for byte.
- Why we had to change: plugin pages (the coming EPUB reader first) are drawn under a CSP that allows scripts from
  `'self'` only, meant as wpaste's own files. But `'self'` is the whole origin, and every post's file URL is on it.
  Anyone could put an EPUB holding `<script src="/file/<id>">` and a `.js` post on the public board, and a visitor who
  opened the book would run that script as wpaste, with their login on every board (found by the spec check,
  2026-12-07, before any plugin page existed).
- Original design was wrong because: uploads were sent under the type their bytes or name suggested, with `nosniff`
  and a `sandbox` CSP on the upload's own answer. The sandbox protects the upload opened as a page; it does nothing
  when another page loads the upload as a script, and `nosniff` then lets it run because the type says JavaScript.
- Lesson: a CSP's `'self'` covers every URL the origin serves, the visitors' uploads too, so anything uploaded is sent
  with `nosniff` and never under a JavaScript type, or `script-src 'self'` lets any upload run as the site.

## 2026-12-07 Plugins are turned off in a file the server watches
- Changed: a new admin command, `python app.py admin plugins [list | enable NAME | disable NAME]`, and a new file,
  `plugins.disabled`, in the server's working folder (one plugin name per line, gitignored, written by a new file,
  flushed to disk, and a rename, mode 0644). `list` (the default) prints one line per folder under `plugins/` (but
  those starting with `.` or `_`, which the server skips too): `on`, `off`, or `-` for a folder the server can't load
  (a bad name, no `plugin.py`), with why the server will leave it out when that shows without importing anything, in
  the words of the server's log line: a folder name that isn't a plugin name, no `plugin.py`, a `plugin.py` that
  doesn't parse or a top-level `REQUIRES` that isn't a literal list of names, a requirement that is missing, off,
  failed, left out or on a cycle; for a plugin that is off, what turning it on alone would give (`if turned on: ...`);
  then one line per name the file lists with no folder, and a last line naming the plugin folder and the file it
  read. `enable` and `disable` edit the file and name it in their reply (a refusal of a name with no plugin folder
  names the plugin folder). Unlike the other admin commands, it is safe while the server runs.
- Why we had to change: plugins (2026-12-07) are swapped without a restart, so an admin needs a way to turn one off
  that a running server sees, and that cannot corrupt what the server holds. The other admin commands open the indexes
  and the board registry and close them at the end; a close can rewrite a file the running server also writes, which
  is why they run with the service stopped. The final review of build 1 found the first listing calling a plugin on a
  requirement cycle, or one whose requirement was itself left out, "on" with no note, while the server skipped it
  (two answers to one question); the reply naming no file, so an operator who ran another copy of `app.py` (the
  command acts on the folder of the `app.py` it runs) could not tell which file changed; and no flush to disk before
  the rename, so a crash in the writeback window could leave an empty file, turning every plugin back on. The
  re-review of fix round 2 found the server's log never naming a folder with a bad name (its load passed over such
  folders before the shared function saw them), while the listing did; and an off plugin shown only as `off`, though
  turning it on would leave it out for a reason the listing could see (a parse error, a missing requirement).
- Original design was wrong because: there was no plugin interface before; the point is how the new command avoids
  the old commands' rule. It is dispatched before `app.py` opens any store, writes only `plugins.disabled`, and the
  server compares that file's stat on its polls and reloads when it changes. Whether a plugin loaded is not in the
  listing: the command would have to import the plugin to know, in another process, maybe as another user and with
  another Python, so its answer could differ from the server's. The server logs one line per reload instead, naming
  what loaded and what was skipped and why. The first listing worked out what it could see by itself, apart from the
  server's load, so the two disagreed wherever one rule was missing from the other; now one function
  (`plan_plugins`) decides every reason that shows without an import, for both.
- Lesson: a command run beside a live server changes only a file the server reads, never anything it caches, so it is
  safe while the server runs, and each reply names the file it read or wrote (a refusal of a name with no plugin folder
  names that folder); what the command cannot see (whether a plugin loaded) it leaves to the server's own log, since a
  trial import of its own (another process, maybe another user and Python) would be a second answer that can
  disagree, and what both can see they decide by one shared function, so the listing and the log say the same.

## 2026-12-07 Plugins are code dropped in a folder and reloaded live
- Changed: wpaste loads server-side Python plugins from `plugins/<name>/plugin.py` beside `app.py`. The loaded plugins
  live in one registry. `/last-update`, `/messages` and the plugin routes compare a signature of the plugin folders (the
  name of every plugin folder, a bad one too; the stat of every file in each validly named one, but those in its own
  top-level `static/` and `templates/`, in `__pycache__`, any whose name, or a folder's, starts with a dot, and any
  named `#...#`, Emacs' autosave, and none under a link to a folder, which the walk doesn't follow; and the stat of
  `plugins.disabled`) with the registry's; when it changed, one thread
  (the request that found the change) loads every enabled plugin into a new registry and swaps it in. The server logs
  one line per reload, naming what loaded and what was skipped and why. After a swap every loaded board's clock moves,
  so open pages fetch the list again. `/messages` and `/last-update` gained no field from this part alone.
- Why we had to change: the user wants new ways to show posts (PDF, EPUB, logs) added as plugins, kept apart from the
  core, and swapped without restarting the server (2026-12-07).
- Original design was wrong because: there was no plugin interface. The points that decided this design: Flask 3.1
  refuses `add_url_rule` once the app has answered, so plugins can't add routes; the server is one process with several
  threads (4 by `gunicorn.conf.py`, 8 under the example unit), so a reload must be safe with requests in flight; Python
  caches modules (`sys.modules`), bytecode (`__pycache__`, keyed by the source's size and its mtime in whole seconds)
  and templates (Flask's Jinja environment never re-reads one outside debug), and any of those caches would let an old
  version answer after a change. Each load therefore imports each plugin as a new package (`_wpaste_plugin_<load>_<n>`),
  through a loader with no bytecode at all, with a template environment of its own; the registry is replaced by one
  assignment, so a request holding the old one finishes with it; the reload lock is only ever tried, so no other request
  waits for an import (the one that found the change runs it); and the signature taken before the load is the one
  recorded, even when a plugin fails, so a broken one doesn't cost an import on every poll and a file that changes while
  the imports run is loaded at the next check. Two parts changed in the reviews. Old loads: the first build dropped a
  replaced load's modules from `sys.modules` at once, so a helper imported inside a function failed in a request still
  running (review round 0); keeping them one swap longer only moved the failure to a request that outlived two reloads
  (final review); keeping them until the process ended kept a copy of every plugin's module data per reload (about 13.6
  KiB a reload of the two shipped plugins together, 8 MiB of one that holds 8 MiB); a finalizer on the registry now
  frees a load once no request holds it (see "A replaced plugin load is freed once no request holds it", below, which
  also says how those numbers were measured). A helper imported inside a function is read from disk when that import
  first runs, so a request on an old load can get a newer helper than its `plugin.py`; the README asks for helpers
  imported at the top of `plugin.py`. The signature: the first build watched only `.py` files, so a data file a plugin
  reads at import never reloaded it (final review); it watches every file now but those read fresh on use, dot-files and
  `#...#` files (an editor's swap or autosave file, which by default vim writes after 200 typed characters or 4 s idle
  and Emacs after 300 keystrokes or 30 s idle, would otherwise reload the plugins and move every open board's clock; the
  `#...#` rule came with the re-review of fix round 2). The top-level `static/` and `templates/` are not walked at all,
  so a helper package must live outside them, or an edit to it is not seen (the README says so since that re-review).
  The names of the folders count since the re-review of fix round 3, bad ones too: the signature had walked only validly
  named folders, so a folder dropped in under a bad name started no reload, and the log line that names it came only
  with the next change.
- Lesson: code swapped live is loaded whole into a new object (new module names, its own template environment, no
  bytecode) and swapped in by one assignment, and a replaced one is taken apart only once no request holds it (a
  request may hold it across any number of swaps); each request takes that object once, no other request waits for an
  import, a failed load is not retried until its files change, the change signal covers every file the load may read
  (but those read fresh on each use, whose folders it does not walk, so what the load imports lives outside them; an
  editor's swap and autosave files; and any under a dot-name; and it follows no link to a folder, so what the load
  reads lives in real folders) and every folder name its log may name, and the poll clock moves, after the swap,
  because the answers it guards changed.

## 2026-12-07 Plugin pages and actions pass the core's door
- Changed: new routes `/p/<name>/<id>` and `/b/<slug>/p/<name>/<id>` (GET runs a plugin's `page`, POST its `action`, the
  button's value in the form field `value`) and `/p/<name>/static/<path>` (a loaded plugin's `static/` folder, no board,
  no permission). Before a page or action route takes the plugins (so before a reload's imports too) the core resolves
  the board (read for GET, post for POST, so a locked board answers 401 as everywhere); before any page or action runs
  it looks the post up on that board only and checks it is live (an expired one is purged and 404s); an unknown, off or
  failed plugin is a 404, a missing hook a 405. An HTTP error the plugin raises (`abort(404)`) is its answer; anything
  else it raises (any `BaseException`: `sys.exit()` too) or a `None` return is a 500 (an action's `None` became a 204:
  "One function makes every plugin answer", below), logged once per load for each kind of failure ("A plugin's failure
  is logged once per kind", below), and the server goes on.
  The static route has no board and no permission: it serves files only, though, like every request that takes the
  plugins, it may run a reload's imports. Every answer a plugin gives gets `nosniff`, and `DEFAULT_PLUGIN_CSP` unless it
  sets a CSP of its own or is a PDF (see "The default plugin CSP goes on every answer but a PDF", below). Static files
  go through Flask's `send_from_directory`. A paste is now stored by one function, `store_paste`, which `/message` and a
  plugin action's `ctx.post_text` share; `/message` answers as before.
- Why we had to change: plugins put buttons on posts that open a page for the post or act on it (the user's words,
  2026-12-07), and the design's anti-goals set the bar: a plugin must never reach a post its visitor may not read, or
  act on a board they may not post to; a broken plugin must never break the board; and a post's own script must never
  run as wpaste.
- Original design was wrong because: there was no plugin interface. The decisions: Flask 3.1 refuses `add_url_rule` once
  the app has answered, so the core owns fixed routes and dispatches; the one permission door (`resolve`) stays the only
  one, and the post is looked up in the board it returned, never across boards; a GET passes with read permission, so a
  `page` only reads and anything that writes is an `action`; static files are served by Werkzeug's `safe_join`, never a
  path joined by hand, because three `..` from a plugin's `static/` reach the folder `app.py` is in, which under the
  example unit is also the working folder, where `.wpaste_secret` and, at its default path, `boards.nsv` (every board's
  TOTP secret) live.
- Lesson: a plugin never owns a route or a permission check: the core's fixed routes for a post resolve the board before
  they take the plugins (a refused request runs no plugin code), find the post on that board and check it is live before
  any plugin page or action runs, answer a plugin's own HTTP error as given and anything else it raises as a 500, and
  add `nosniff`, and a strict default CSP unless the answer sets its own or is a PDF, to what comes back.

## 2026-12-07 A plugin is read once, at load, and every call into it passes one guard
- Changed: a load reads each plugin's functions once, from the module's own namespace (`vars(module)`, the callables),
  into the registry's `Plugin.hooks`; no request reads a plugin module again. So `ctx.defines(hook)` answers from the
  load, a function a plugin adds after its import is no hook, and a module-level `__getattr__` never runs. Every call
  into plugin code (the import, `buttons`, `page`, `action`, `ctx.call`, the reading of what a hook returned, the
  making of a page's answer) goes through one function, `guarded`, which catches anything at all (`BaseException`:
  `sys.exit()`, `KeyboardInterrupt` and `GeneratorExit` too) and lets nothing out of the request; a failed import
  leaves the plugin out, a failed hook costs its buttons, its answer (a 500) or its `ctx.call` (`None`). The line that
  says why a plugin failed to load (`describe_failure`) can't raise, and a hook's failure is printed through the
  terminal rule (`terminal_text`, newlines and tabs kept), as every other line from outside text is.
- Why we had to change: the final review of build 1 found a plugin with a module-level `__getattr__` that raises for
  `buttons` turning `/messages` into a 500 for every visitor (the lookup of the hook ran outside any `try`), the same
  through `ctx.defines` and `ctx.call` (a broken viewer named before `pdf` cost every PDF its Open), a
  `KeyboardInterrupt` raised at import escaping the load (every request that takes the plugins a 500, `/last-update` and
  `/messages` too, and the import run again on every request), and the `SyntaxError` branch of the load's failure line
  raising on a malformed exception: with round 0's `__str__` that raised and the button reading outside the `try`, five
  findings over two rounds on one part, plugin code escaping the containment.
- Original design was wrong because: it asked the plugin's objects whenever a request needed something (an attribute
  lookup, a message, a shape) and put a `try` around each place it remembered; every such place was a new way out,
  and the `try`s caught `Exception` and `SystemExit` by name, so whatever else a plugin raised went through.
- Lesson: a host reads a plugin's interface once, inside the guarded load, and never asks the plugin's objects again
  outside a guard; every call into plugin code passes one guard that catches everything, so containment is one place
  to check, not one per call site.

## 2026-12-07 /messages carries each post's buttons
- Changed: every message in `/messages` gains `buttons`, a list (empty when none) of `{"plugin", "label", "kind",
  "value"}`: `kind` is `page` (a link that opens `<prefix>/p/<plugin>/<id>`, with `?value=` when the value isn't
  `null`) or `action` (a POST to the same address with the value in the form field `value`). The server asks each
  loaded plugin's `buttons(post, ctx)` in name order and keeps only well-formed buttons; action buttons go only to a
  visitor who may post on the board. Clients that read the messages with `.get` (the `wpaste` command) see no change.
- Why we had to change: the user wants plugins to put buttons on posts, with labels taken from the post's content
  (2026-12-07: an agent posts options, the user taps one to reply).
- Original design was wrong because: there were no buttons. The decisions: they are computed by the server (one answer
  at the source, so the page and any later client can't disagree), from the text the list already read (no second
  read per post), with the visitor's permission applied there (a page never shows an action its visitor can't take);
  what a plugin returns is checked where it enters, because one bad value (a number, a generator, a dict) would
  otherwise fail the whole list for every visitor, and a plugin that raises costs only its own buttons, printed once
  per load rather than once per post.
- Lesson: buttons are computed once, at the source, from the post with the visitor's permission applied, and every
  client reads the same field; what a plugin returns is shape-checked where it enters, so nothing it returns can fail
  the whole answer; the field is on every message, empty when there are none.

## 2026-12-07 The example unit has no reload
- Changed: `wpaste.service.example` no longer has `ExecReload=/bin/kill -s HUP $MAINPID`; a comment in its place says
  why and to use a restart. A `systemctl reload wpaste` on a unit made from the example now fails at once instead of
  doing anything. Plugins reload by themselves, with no signal.
- Why we had to change: on HUP gunicorn starts the new worker before it stops the old one (`Arbiter.reload`:
  `spawn_worker`, then `manage_workers`), so for up to the graceful timeout two workers ran, each with its own copy of
  the indexes and its own board clocks, both writing the same index files: what the single-worker rule exists to
  prevent. Found while designing plugin reloads (2026-12-07).
- Original design was wrong because: a reload that overlaps two workers suits a server that keeps no state of its own
  in the worker. wpaste keeps its indexes, sessions and clocks in its one worker's memory, so a second worker, even
  briefly, is a second writer.
- Lesson: a reload signal that starts the new worker before the old one stops breaks a single-writer rule; with
  per-process state, offer only a restart, and let what must change live (plugins) reload by itself.

## 2026-12-07 The default plugin CSP goes on every answer but a PDF
- Changed: the core adds `DEFAULT_PLUGIN_CSP` to every answer a plugin gives that sets no CSP of its own (an empty or
  blank one counts as none), whatever its type, except `application/pdf`, compared on the lowercased essence of its
  `Content-Type`. The first build added it only to `text/html`, `application/xhtml+xml` and `image/svg+xml`, compared
  as written. `ctx.send_post`'s answers are unchanged: their own `sandbox`, and none on a PDF.
- Why we had to change: review round 0 of build 1 found that an answer under `text/xml` or `application/xml` holding
  XHTML-namespaced markup runs its script in Chromium (checked in a live browser), and that `TEXT/HTML` passed the
  case-sensitive check; either would have run a plugin's answer as wpaste with no policy at all. Latent: no shipped
  plugin builds such an answer.
- Original design was wrong because: it listed the types believed to run script and protected only those. That list
  is a guess at what every browser does with every type, and the first review already found two misses. The type that
  must go without the policy is known and single (a PDF: it can't script the origin, and browsers have refused to
  show one under a restrictive policy; a 2018 report had Chrome blank one whose policy forbids objects, while
  Chromium 159, driven by Playwright, showed one under this default and under `sandbox` alike when checked on
  2026-12-07, and Safari was not checked), and on a style sheet, an image or a script that a page loads, the policy
  does nothing.
- Lesson: a default safety header goes on every answer, with the few named exceptions that must go without it, never
  only on a list of the types believed dangerous; and a type is compared by its lowercased essence.

## 2026-12-07 A viewer's answer is read strictly
- Changed: preview passes over a viewer's answer (as "not mine") when it is not a plain `dict`, when its `serve` is
  not a media type (`type/subtype` of token characters, parameters allowed) or comes with a `csp`, or when its
  `template` names a template the viewer doesn't have (the new `ctx.has_template(name)`); and it prints one line per
  viewer per load saying what was wrong (`preview: viewer <name> answered ...; passed over`). A `csp` on a template
  answer has its whitespace folded to single spaces, so one written over several lines goes out on one and one that
  is empty or only whitespace counts as none: the core's strict default applies. `ctx.render(template, /, **vars)`
  takes its template name positionally only and hands Jinja the variables as one dict, so a viewer's extra key may
  have any name (`template`; not `self`, Jinja's own name for the template, which hid a variable so named: `render`
  refuses it since the re-review of fix round 2). At the first build of preview (3ae5ba5), any `str` was taken as
  `serve`, a `csp` beside it was ignored, `csp: ''` was sent as an empty policy header, a template that didn't exist
  was taken (and hid a later viewer that could show the post), and none of it was logged. Superseded the same day by
  "A viewer answers Open itself" (below): the dict answer, its reader and `ctx.has_template` are gone.
- Why we had to change: review round 0 of build 1 found that `csp: ''` sent `Content-Security-Policy:` with nothing in
  it, which skips the core's default (an empty policy allows everything), and that a `csp` beside `serve` silently
  meant nothing. The final review found a policy holding a line break (a 500 on Open: a header can't hold one), a key
  named `self` (a 500 on Open: it met the `self` of `render`, then of Jinja's own `render`), a missing template taken
  as an answer, and that a malformed answer left the operator no hint. Latent: no shipped viewer draws a template yet;
  the EPUB reader will.
- Original design was wrong because: it read an optional security field by its presence, not its meaning, ignored a
  field that has no effect in the answer's kind, took an answer whose template only the page would look for, and read
  what the viewer returned with methods the viewer's own class could replace, inside preview's calls.
- Lesson (superseded the same day by "A viewer answers Open itself": the reader is gone): an optional safety field
  that is empty counts as absent, so the safe default applies; a field that means nothing in the kind of answer it
  comes with makes the answer malformed, not ignored, since its writer thought it did something; whatever an answer
  names is checked when the answer is read, not when it is used; and a malformed answer is logged once, or its writer
  never learns why nothing happens.

## 2026-12-07 REQUIRES is read from the source and checked after the import
- Changed: `read_requires` (the server's and `admin plugins`' one reader of a plugin's `REQUIRES`, from the source,
  never run) reads the top-level `REQUIRES = [...]` (or a tuple) of name literals, and refuses a top-level assignment
  of anything else before anything is imported. After the import, the module's own `REQUIRES`, when it still has one,
  must be a list or tuple equal to what was read; anything else leaves the plugin out with `ValueError: REQUIRES
  changed at import`. The AST walk that refused every other binding of the name is gone. `admin plugins` reads only
  the source, so a `REQUIRES` changed as the plugin runs shows only in the server's log.
- Why we had to change: review round 0 of build 1 found that `REQUIRES = []` followed by `REQUIRES += ['preview']`,
  or `REQUIRES` set inside an `if`, read as no requirements: the plugin loaded without its requirement and, for a
  viewer, without being one, with nothing logged. Fix round 1 refused every other binding it could see in the source;
  the final review found `.append`, a slice assignment, `globals()` and a star import still unseen: a second round of
  findings on the same reader.
- Original design was wrong because: it predicted from the source what the running module would hold, and every new
  spelling of a change was a miss. The source is still the only place the order of the loads can come from (a plugin
  is imported after its requirements); what the import made of it can be read after the import, in one comparison.
- Lesson: a value read from source without running it, because it decides what happens before the code runs, is
  checked against what the code holds once it has run, and a difference refuses the code; never try to predict from
  the source every way the code could change it.

## 2026-12-07 A type guessed from a file's name must be ASCII
- Changed: when a post's bytes match no type `filetype` knows, `send_post_file` takes the type `mimetypes` guesses from
  the name only when it is ASCII; otherwise it sends `application/octet-stream`. A post named like `data:文/x,a` now
  downloads; it was a 500. Since 2026-12-08 the door also checks every plugin answer's status and headers against
  gunicorn's rules ("A plugin answer is checked against what the server can send", below). Since 2026-12-25 the guess is
  made from the extension alone (the name is read behind `./`, so it is only ever a path), and the ASCII test is gone.
- Why we had to change: review round 0 of build 1 found (and reproduced under gunicorn 27.0.1) that `mimetypes` reads a
  name starting `data:` as a data: URL and returns the type written in it, whatever it holds, and gunicorn refuses a
  header value holding a character past U+00FF (gunicorn 27.0.1 takes space, tab, printable ASCII and U+0080 to U+00FF
  only, so a C0 control but tab and DEL are refused too), so every download of such a post failed. It was there before
  the plugin work. The check was ASCII, stricter than gunicorn's Latin-1: a real media type is ASCII.
- Original design was wrong because: it took the library's guess as a header value without checking it against what
  a header may hold, as `safe_name` already does for the download name.
- Lesson: anything outside text can steer (a guess from a name) is checked before it is sent against what the header
  it goes into may hold, or made so that the text can't write it (here the type comes from the extension alone, the
  name read behind `./`), with a plain fallback; a library's guess is outside text too.

## 2026-12-07 A replaced plugin load is freed once no request holds it
- Changed: `load()` ties `weakref.finalize(registry, _drop_load, prefix, plugins)` to every registry it loads plugins
  into (the empty registry a load gives when `plugins.disabled` or the plugin folder can't be read imports nothing, so
  it has nothing to free). Once no request holds a replaced registry (at the swap when none does, else when the last
  request using it ends), `_drop_load` empties that registry's plugins, pops the load's modules
  (`_wpaste_plugin_<load>_...`) from `sys.modules` and runs `gc.collect()`. Before, a replaced load stayed in
  `sys.modules` until the process ended. Measured on Python 3.13 (2026-12-07), each reload followed by an open tab's 12
  polls and one list: a plugin holding 8 MiB at module level grew the process by 8 MiB a reload before, and now stays
  flat over 30 reloads; the finalizer costs 2.7 ms a reload (median of 39), on a small heap (medians of 2.4 to 2.5 ms in
  three runs of 60 reloads of the shipped plugins, each with 12 polls and one list, in a freshly started app under
  Python 3.13.18 in a Debian 13 container, about 35,500 objects tracked by the collector and 40 MiB resident,
  2026-12-08; a full collection takes longer as the process holds more). The two shipped plugins together kept 13.7 KiB
  a reload over 200 reloads, and 13.6 KiB over 800, before (tracemalloc, after a `gc.collect()`), 0.1 to 0.3 KiB now.
  `_drop_load` reads the names in `sys.modules` through a copy (`list()`, one C call) since the re-review of fix round
  3: an import on another thread may add a module while they are read, a read of the dict itself then raised
  `RuntimeError`, and the load stayed for good (reproduced 49 times in 300 at a 1 us thread switch interval). The README
  tells a plugin's writer never to keep `ctx` past the call: a kept `ctx` holds its whole load.
- Why we had to change: the re-review of fix round 2 found the cost of "until the process ends" sized from the shipped
  plugins only: a plugin holding real data at import (a word list, a table, a model) kept a full copy per reload until
  a restart, and one writing into its own folder reloads on every poll, so memory grew without bound (8, 16, 24, 32,
  40 MB over five toggles of an 8 MiB plugin). It was the third round of findings on this part: dropping the modules at
  the swap broke a running request's lazy import (review round 0), dropping them one swap later broke one that
  outlived two reloads (final review), then they were never dropped.
- Original design was wrong because: each rule tied the cleanup to the swaps (at the swap, one later, never), and the
  swaps say nothing about when the last request using a load ends. The registry is the one object every request holds
  for its whole life, so its death is exactly that moment, and a finalizer on it needs no state of the host's and no
  count. Two details came from measuring. A module's functions and its namespace hold each other, so only the cycle
  collector frees them, and left to its own thresholds it ran no full collection in ten reloads. And a finalizer runs
  before the object it watches lets go of what it holds, so a `gc.collect()` in it alone found the load still held
  and freed it only at the next reload, one dead copy always kept, until the finalizer emptied the registry's plugins
  first.
- Lesson: code swapped live is freed by a finalizer on the object every user of it holds, never by a rule about the
  swaps, so it goes exactly when its last user ends; a finalizer runs before its object lets go of what it holds, so
  it releases that first, then collects; and what keeping old versions costs is measured with a plugin that holds real
  data, not only with the ones shipped.

## 2026-12-07 One function makes every plugin answer
- Changed: `Ctx.answer(hook)` makes a plugin's answer to a request, all of it inside the guard; the door's page and
  action routes end with it, and preview answers Open with a viewer's `preview` through it (`ctx.answer` is part of the
  plugin contract). It runs the hook and makes a response of what it returns (`make_response`); an action that returns
  `None` answers 204 (it was a 500); a body the hook generates is read and joined before it leaves, as the body and its
  `Content-Length` (`set_data(get_data())`), unless it is marked `direct_passthrough` (a file from `send_post` or any
  `send_file`), which still streams; an HTTP error that the hook raises, or that a body it generates raises while the
  door reads it, is its answer; an answer under a JavaScript type goes out as `text/plain` (a plugin's `static/` files,
  served by the core outside the guard, keep theirs); then `finish_plugin_answer` adds `nosniff` and the default CSP.
  Anything else it raises, an item in its body that is neither text nor bytes, or a page's `None`, is a 500, each kind
  of failure logged once per load.
- Why we had to change: the re-review of fix round 2 found that a page answering a generator whose body raised before
  its first chunk let the error out of the request (a traceback in the log on every request), and after one chunk sent
  a cut-off 200, since the body ran after the guard, as the server wrote it out; that an action which stored a reply
  with `post_text` and returned nothing answered 500, so the page said "Action failed" over a reply that was posted,
  inviting a second tap; and that a plugin page could send a visitor's upload under a JavaScript type with a `Response`
  of its own, since the JavaScript rule lived only where a post's bytes are sent. The same answer-making was also about
  to be copied into preview for its viewers. The re-review of fix round 3 found that the first version, which turned a
  generated body into a list (`make_sequence()`) after the hook's `try`, still let two things out: an item that is no
  text (a number, `None`, a dict), which Werkzeug measures only as the answer goes out (gunicorn's bare 500, or a 200
  cut off, with a traceback per request), and an HTTP error raised inside the body, which became a 500.
- Original design was wrong because: the door made the answer in a closure of its own, and took "made inside the
  guard" to mean the call and `make_response`, not the body, which a generator runs later, as it is written out; an
  earlier review had set reading the body aside because it would also read `send_post`'s files into memory, which
  `direct_passthrough` tells apart. A `None` meant "no answer" for a page and an action alike, though an action's work
  is done by then; and the rule that keeps uploads from running as script sat where one kind of answer is made, not
  where every plugin answer passes.
- Lesson: every answer a plugin's hook gives is made by one function, all of it inside the guard, a body it
  generates joined there too (only a body marked as a stream, a file, goes out as one); what a hook returning nothing
  means is decided by what the hook is for (an action's work is done: 204); and a rule about what an answer may be
  (never JavaScript) sits where every answer a hook makes passes, not where one kind of answer is made (a plugin's own
  static files are its code, not an answer, and keep their type).

## 2026-12-07 The host contains an honest plugin's mistakes, and says what it doesn't
- Changed: the README's security model and CLAUDE.md say what the host contains: anything a plugin raises at import or
  in a hook (any exception class) and a return of the wrong type or shape made of ordinary objects, each costing that
  plugin's buttons or answer, logged once per load. Not contained, and not a review finding: an object whose special
  methods (`__class__`, `__hash__`, `__eq__`, `__bool__`, `__iter__`, `__str__`) misreport or raise when inspected,
  code that changes the process, work a hook schedules to run after it returns, and a hung hook (the approved known
  limitation). No code changed for it: `guarded()` and the load-time snapshot of a plugin's functions are all of the
  containment, and the exact-type checks a reviewer proposed (`type(label) is str`) were not added, so an honest
  `Markup` label or a str-Enum kind keeps working.
- Why we had to change: every review of build 1 found a new way out of the containment (round 0: a message that
  raised when printed; final review: a module-level `__getattr__`, a `KeyboardInterrupt` at import; the re-review of
  fix round 2: a label whose class claims to be `str`, a planted non-str key hashing like `buttons`), each patched with
  a guard of its own. A design check after the second fix round asked whether the part was needed, and how far it
  should reach.
- Original design was wrong because: it read the anti-goal "a broken plugin never breaks the board" as "nothing a
  plugin does can break the board", for code that runs in the server's own process with its rights. No guard can meet
  that (a plugin can replace the guard), so every round found another object to build. An honest writer's mistakes are
  what an operator meets; an object built to lie about its own type is deliberate harm, which a trusted plugin can do
  in far simpler ways.
- Lesson: in-process plugin code is contained for an honest writer's mistakes (anything raised, a wrong type or shape
  of ordinary objects), and the line is written down where reviewers read it; an object built to lie about itself,
  changes to the process, work left to run later and a hung hook (the approved limitation) are out of scope, since
  code with the host's rights can always do harm a guard can't stop.

## 2026-12-07 A viewer answers Open itself
- Changed: a viewer is a loaded plugin with `REQUIRES = ['preview']` that defines both `can_preview(post, ctx)` (a
  cheap yes or no, asked on every list build) and `preview(post, ctx)`, its answer to Open: anything a page may return.
  preview gives one Open when the first viewer by name says yes, and answers `/p/preview/<id>` with that viewer's
  `ctx.answer('preview')`, the core's own answer-making. Gone: the dict answer (`{'serve': type}` and
  `{'template': name, 'csp': policy, ...}`), preview's reader of it (the media-type pattern, the malformed-answer log),
  `ctx.has_template`, preview's frame page (the file's name and size, Download, a link back) with its stylesheet and
  `human_size`; the deferral about the frame page's theme became one about any page a plugin draws of its own (the
  EPUB reader first, to its build; `docs/limitations.md`). A viewer that answered `serve` now returns
  `ctx.send_post(type)`; one that answered `template` returns `ctx.render(...)`, with headers of its own. A viewer that
  says yes and then fails answers Open with a 500 logged under its own name, where a malformed answer was passed over
  as "not mine"; a plugin with only one of the two functions is no viewer. The shipped `pdf` viewer is the two
  functions. Since the re-review of fix round 3, `can_preview` says yes only by returning `True`: preview took any
  truthy value, so a viewer returning the bytes it read (`f.read(5)` where it meant `f.read(5) == b'%PDF-'`) gave every
  non-empty file an Open that its `preview` then answered.
- Why we had to change: preview's reader of the dict answer drew findings in every review round (round 0: an empty
  `csp` sent as an empty policy, a `csp` beside `serve` ignored; final review: a policy with a line break, a key named
  `self`, a template the viewer didn't have; the re-review of fix round 2: a policy holding a character gunicorn
  refuses in a header, a key that isn't a string, a viewer's template failing logged as preview's). A design check
  after the second fix round found the contract itself was the state those findings needed.
- Original design was wrong because: it put a small language between the viewer and its answer (two kinds of dict, an
  optional policy, extra keys as template variables) and made preview its reader, so every way a field could be wrong
  had to be found and checked in preview, a step away from the code that wrote it; the viewer could make the answer
  itself with what the core already gives any page (`send_post`, `render`, its own headers), finished by the door every
  page passes. No shipped viewer drew the frame page, and the EPUB reader, its first planned user, is to draw its own
  bar.
- Lesson: a plugin that answers for another passes on the other's own answer, made by the host's one answer-making,
  never a description of an answer that it reads and builds; every such format is a reader to harden, and the answer
  type the host already has needs none; and a yes from plugin code is `True` itself, since a truthy value of another
  type is a mistake, not a yes.

## 2026-12-08 A plugin answer is checked against what the server can send
- Changed: `finish_plugin_answer` checks a plugin answer's status and its headers, as they will be sent
  (`get_wsgi_headers`, after Werkzeug turns an IRI in `Location` into a URI), against gunicorn's rules (`SENDABLE_*`,
  copied from gunicorn 27.0.1: a status of three digits and an optional reason, header names of token characters,
  header values of space, tab, printable ASCII and U+0080 to U+00FF). One it would refuse raises `ValueError` inside
  `Ctx.answer`'s guard: the plugin's 500, logged once per load under its name, naming the header but not its value.
  Before, the test client and Flask's own server sent such an answer, and gunicorn answered it with a bare 500 of its
  own that named no plugin.
- Why we had to change: the re-review of fix round 3 found (under a real gunicorn) that an en dash or a curly quote
  pasted into a policy, an escape character in a header, a type given to `send_post` with a euro sign, and a status of
  1000 or 99 each gave gunicorn's own 500 on every request, while every test passed. An earlier ruling had rested on a
  check of a viewer's media type that left with the dict answer.
- Original design was wrong because: it took what the test client sends as what the server sends. The host made the
  plugin's answer inside the guard but let the server be the first to read the status and headers, so a plugin's
  honest mistake surfaced as the server's error, outside the guard and the plugin's log.
- Lesson: a host that hands a plugin's answer to a server checks it, inside the guard, against the rules that server
  sends by (its status and header alphabets), on the headers as they will go out, so a plugin's mistake is that
  plugin's logged answer, not the server's bare error that names no one; a test client that sends anything is no
  evidence that the server will.

## 2026-12-08 A plugin action moves its board's clock
- Changed: every answer of a plugin action moves its board's clock, whatever its status and whatever it stored, so
  every open page of the board fetches the list again on its next poll. A request refused before the action runs (no
  permission, no such post or plugin, no action), and a page, move nothing. It moves once the action has run, never
  before: a poll in between would fetch a list without the change, and the clock would not move again. The first
  version (fix round 4) moved it on a 2xx only; every answer has moved it since the re-review of that round.
- Why we had to change: the re-review of fix round 3 found that an action that stores nothing (a toggle whose state
  only its plugin knows) answered 204 without moving the clock, so the card whose buttons it changed kept the old ones
  until something else moved it, on the page that tapped it too. The re-review of fix round 4 found the same with the
  2xx rule for an action that stored its state and then redirected or raised: every open page, the one that tapped it
  too, kept the old buttons.
- Original design was wrong because: the clock moved only when something the core keeps changed (a post stored,
  deleted or purged, a login or a logout, a board's settings), as before plugins; an action's effect on what the list
  shows is known only to its plugin. The 2xx rule then read the answer's status
  as whether anything changed, but an action may change things and still fail or redirect.
- Lesson: an action whose effect only its plugin knows moves the clock of every answer it may have changed, whatever it
  stored and whatever it answered, because the host can't see what changed, only that something may have.

## 2026-12-08 A plugin's failure is logged once per kind
- Changed: `log_plugin_failure` prints a failure of a plugin's hook once per load for each kind of failure: the plugin,
  the hook, the exception's type and the distinct lines its traceback runs through, in order (each frame's file and
  line; a line run again, as by a recursion, counts once); never its message, nor what the door refused when it
  refused a status or header gunicorn would refuse (`Unsendable`, a `ValueError`): it refuses a status, a header's name
  and a header's value from three lines, so those are three kinds. Until fix round 5 it printed once per plugin and
  hook, so after a hook's first failure every other went silent until a reload. Fix round 5 keyed on the line that
  raised (the innermost frame); fix round 6 on every frame of the traceback and, for the door's refusals, what it
  refused (the header's name, or the status); fix round 7 on each distinct frame once, and on nothing the door refused.
- Why we had to change: the re-review of fix round 4 found (in the app and under gunicorn 27.0.1) that after one
  failure of a page (a curly quote in its policy) its later, different failures (a status of 1000, a generated body
  that raised late, a `None`) answered 500 with nothing in the log. The re-review of fix round 5 found (under gunicorn)
  that when a library raises (`zipfile`, `json`) the innermost frame is the library's, so two failures from two lines
  of a plugin shared it and the second was silent; and that the door refused every header from one line, so a hook's
  second refused header was silent too. The re-review of fix round 6 found that the key grew with what a visitor
  sends: a recursion as deep as a request asks ran its line once per level, so each depth was a kind (40 depths, 40
  tracebacks), and a header's name that a plugin copies from a request was a kind per name (2,000 names, 2,000
  tracebacks, every name held in the key set).
- Original design was wrong because: the key was chosen to stop a failure that any visitor can repeat from printing a
  traceback per request (review round 0), and took "the same hook" for "the same failure"; the first fix then took
  where an exception was raised for where the failure is, but a library raises from its own few lines for every caller,
  and a shared check from one line for everything it refuses. The next took the traceback as it ran and what a check
  refused, both of which a visitor can vary. The message stays out of the key: it may hold a visitor's file name and
  differ on every post, which would print once per post again.
- Lesson: a failure printed once to keep a log from flooding is keyed on what makes it the same failure (its type and
  each line its traceback runs through, once), never only on who failed or the line that raised, or a second,
  different failure goes unseen; and never on what a visitor can vary without bound (its message, what a check
  refused, how often a line ran), which may differ on every request.

## 2026-12-08 theme.js keeps the theme current on every page that loads it
- Changed: what follows a change of the theme (the device's `prefers-color-scheme` turning, another tab storing or
  clearing a choice, a page back from the back/forward cache) moved from the board page's `scripts.js` into the head
  script `static/js/theme.js`, which already held the rule (`wpasteTheme()`) and applied it before the first paint.
  theme.js now applies the rule again on each of those and fires `wpaste-theme` on `window` when what shows changes;
  `scripts.js` keeps only the switch (a click flips, stores and fires the same event; the switch's pressed state and
  title follow the event, whoever fired it).
- Why we had to change: the EPUB reader is a plugin's page of its own, which loads theme.js but not the board's
  scripts. With the listeners in `scripts.js` it took the theme only when it loaded, so a flip on the board in another
  tab or the device turning dark showed only after a reload, however long a book was read (the deferral "A plugin's
  own page takes the board's theme only when it loads", closed by this change).
- Original design was wrong because: theme.js was made a file so other pages could load the rule, but only the rule's
  first application went with it; keeping it current stayed in one page's script, so every other page would have
  needed its own copy of the listeners, one more place to keep in step with the rule.
- Lesson: a shared script that owns a rule also owns keeping its result current, and tells each page when that result
  changes by one event, fired only on a change (an event like the storage event comes for anything any tab writes);
  a page redraws from that event and keeps no listeners of its own on what decides the rule.

## 2026-12-09 A text over 64 KiB is stored as a file
- Changed: a pasted `message` or a `text` part over 64 KiB of UTF-8 is stored as a `file` post (a paste still as
  `<id>.txt`, named so), byte for byte; `TEXT_POST_MAX` is a constant of its own (64 KiB) instead of the form's memory
  limit (`MAX_FORM_MEMORY_SIZE`, which stays 64 MiB, so such a paste is still taken whole); posts stored before keep
  their type. Clients see a `file` where they saw `text`: the page shows a file card with its name, Download and, when
  its start is UTF-8 text with no NUL byte, Open (the text viewer), and Copy copies its link; `wpaste get` saves it as
  a file instead of printing it; the curl view lists its link.
- Why we had to change: `/messages` carries every text post in full, and every open page of a board fetches it again
  on every change its poll finds, so one big text (a pasted log of megabytes) cost every open page that much on every
  change, and the page drew it whole in its card. The user's pick for where "very large" starts: "Lower it
  (~64 KiB)" (2026-12-07).
- Original design was wrong because: the bound a text post could hold was the form's memory limit, which guards the
  request (how much of a field the server holds in memory), not what the list may carry; the two jobs shared one
  value because they happened to agree.
- Lesson: a list that carries each item's content bounds each item by a limit of its own, where it comes in, never by
  a limit that guards something else; an item over it is stored as the kind the list links to, whole; items stored
  before keep their kind; and a client that decides by the same bound names the server's beside its own.

## 2026-12-09 Text answers are compressed by a list of routes
- Changed: the page, the curl view, the board's list, plugin pages and actions, and the files of both static folders
  are gzipped when the request accepts it (from 256 bytes, level 6, only a 200 of a text type); every answer that may
  be compressed carries `Vary: Accept-Encoding` and has its strong ETag made weak, and a compressed one drops
  `Accept-Ranges`. Clients see `Content-Encoding: gzip` where they asked for it (browsers, and curl with
  `--compressed`, decode it); a client that sends no `Accept-Encoding` sees the same body (its headers gain `Vary`
  and, where the answer had a strong ETag, a weak one).
- Why we had to change: the list of the largest board was about 1 MB (Flask escapes every non-ASCII character as
  `\uXXXX`), sent again to every open page on every change, through a tunnel that compresses nothing; gzip at level 6
  makes it 14% of that for CJK text and 31% for ASCII (measured 2026-12-09 on lists shaped like the largest live
  board; app.py's Compression comment).
- Original design was wrong because: nothing was compressed. It was not a design choice; it was never considered.
- Lesson: which answers a server compresses is a list of the routes whose answers it builds and its static files,
  never every answer of a text type: an answer that pairs a secret with text a visitor chooses would leak the secret
  through its size (BREACH), and a post's bytes are a stream with ranges; only a 200 is compressed, every answer that
  may be carries `Vary: Accept-Encoding` and, where it had a strong ETag, a weak one, and a compressed one offers no
  ranges.

## 2026-12-09 The list carries its own clock
- Changed: `/messages` answers `last_update`, the board's clock as `/last-update` would answer it, read before the list
  is built. The page's first poll fetches the list straight away (no `/last-update` first) and takes that field as the
  clock of the list it drew; every later poll compares `/last-update` with it, as before. Other clients see one more
  field; the `wpaste` command reads only `messages`.
- Why we had to change: a long board's page waited for `window.onload` and then a `/last-update` round trip before it
  asked for its list: taking both out brought the first cards 36 to 38 ms sooner (352 to 316 ms warm and 438 to 400 ms
  cold, Chromium at normal CPU speed over an emulated 40 ms link, median of 5, measured 2026-12-09). The
  list could not be fetched first on its own: the page then had no clock for it, and a clock fetched beside it could
  be read after a change the list missed, leaving that change undrawn until the next one.
- Original design was wrong because: the clock and the list were two answers, so a client could only order them by
  waiting for one before asking for the other; the order that kept them safe (clock first) cost a round trip on every
  page load.
- Lesson: a list a page polls for carries the clock read before it was built, so the page's first draw needs no
  separate clock request before it, and a change made while the list is built moves the clock off the one it carries
  (to any other value, a lower one too); a clock read after the build, or by a second request beside it, can name a
  change the list doesn't hold.

## 2026-12-09 The page's static files are named by their content
- Changed: the board page links each file of `static/` it loads (its scripts, the stylesheet, the icons) as
  `/static/<path>?v=<the first 12 hex digits of the SHA-256 of its bytes>`, made where the URL is built (`url_for`, an
  `url_defaults` hook). A `static` 200 whose bytes, as it sends them, have the request's `v` is answered with
  `Cache-Control: public, max-age=31536000, immutable`; one with no `v`, or another, a 206 and a 304 keep `no-cache`,
  as every static file had. Clients that link `/static/...` by path (a plugin's page, the EPUB reader) see what they saw;
  a plugin's own `static/` files are unchanged.
- Why we had to change: every load of the board page revalidated its static files (the page links nine; a browser
  fetched six or seven of them; `no-cache` with an ETag: a round trip before its scripts could run), and on a long
  board the page's scripts start its list.
- Original design was wrong because: the files were named by path alone, so the only safe rule for a browser's copy
  was to ask again on every load; nothing in the URL said which version the page needed.
- Lesson: a file a page loads on every visit is named in the URL the page builds by a hash of its bytes, and is kept
  for a year, immutable, only when the bytes the answer sends, read once, have the request's version; any other
  request gets the file as it is now, revalidated, so a page from before an update works and no revalidated copy
  outlives a change; the URL's hash is made from the file each time it is built, and a request is judged by the one
  read of the bytes it sends, so a file replaced while it is served is never kept under another version's name.

## 2026-12-13 The list is kept until its board's clock moves
- Changed: `/messages` is built at most once per change of its board for each kind of viewer that may read it, and kept
  (`BoardLists`; one place in `BoardState.lists` per kind of viewer, logged in or not), with its gzip and its brotli
  (quality 9) made in the same build, and served while the board's clock reads what both the build and the request read
  and no post in it has passed its retention (`fresh_until`): as brotli to a request that accepts `br`, else gzip, else
  plain. Whoever asks for a list reads the clock first, then all it is built from; a list is kept only when its clock is
  still the board's as its build ends. Every change queues its board for a background rebuild of the list of every kind
  of viewer that may read it, asked or not, so a fetch after it usually finds its list built. A build holds the lock of
  its own place, so a request waits only for the build of its own list. A build never reloads the plugins (a request has
  taken them just before). Every build runs with an app context and no request, in a request's thread or in the
  background alike, so a plugin's `buttons` and `can_preview` run once per list built, with no request: the plugin
  contract narrows (README), and a hook that read `flask.request` there gets no buttons (logged), where it used to see
  the visitor's request. The preview plugin asks `can_preview` again, in its own request, for the one post whose Open is
  asked. For a plugin that decides from the post, the answer is unchanged.
- Why we had to change: measured by hand on the largest live board on 2026-12-12, before this change, building and
  gzipping its list took about 60 ms on a quiet host and 135 to 515 ms at load average 25, on every fetch, and every
  open page fetches the whole list again on each change: N open pages cost N builds. The user saw "Waiting for server"
  in the browser's devtools, about 500 ms.
- Original design was wrong because: the list was rebuilt per request though it changes only when the board's clock
  moves, and the clock was read after the permission, the login and the plugins, so a change landing between them
  stamped an answer built from the old with the new clock (an open page then kept the old controls or buttons until the
  next change; kept, every visitor would have); and a hook could read who asked, which a shared answer cannot depend on.
  The first kept lists (the same day) were keyed on the permission and login read, the keys also the memory of who
  asked: each review found a race that lost a key or kept the old permission's list.
- Lesson (whom a kept list is served to, and what is kept, changed 2026-12-25: "Requests that wait for a list share the
  next one"): an answer kept until a change signal moves is built from what is read after the signal (here the
  permission, login, plugins and posts), so it never carries a signal newer than what it holds; it is served to a later
  look only while the signal reads what that look read, and kept only if the signal still reads the same as its build
  ends; it is kept in places fixed by the kinds of viewer the signal can't tell apart (here logged in or not), never made by who
  asked, and every change rebuilds every readable place, so no memory of who asked can be lost; whatever else a hook
  inside it may read is taken out of the hook's contract, and every build runs in the same environment, so a hook can't
  tell who built it; what changes the answer without moving the signal (here a post expiring by time) bounds how long it
  is served; a request waits only for the build of what it asks for; the background rebuild never reloads the plugins (a
  reload moves the signal and would queue the next rebuild without end), and a purge it makes (the signal moves once for
  each post it purges) queues one more round, not an endless one.

## 2026-12-13 The list is UTF-8 JSON
- Changed: `/messages` is written as UTF-8 JSON (`list_json`): every character past ASCII as itself, where jsonify wrote
  a `\uXXXX` escape, and a lone surrogate (U+D800 to U+DFFF, which UTF-8 can't hold) still as its escape, as jsonify
  wrote it (lowercase hex). A parser reads the same value, with the same keys in the same order; only the bytes differ.
  Every other JSON answer keeps jsonify.
- Why we had to change: the largest live board's list is mostly CJK text, which the ASCII form writes as six bytes a
  character against UTF-8's three. On a copy of that list in memory (2026-12-12): 1,251,948 B as ASCII JSON, 715,926 as
  UTF-8 (43% fewer); gzip-6 290,583 and 257,304 B (11% fewer, 26 and 16 ms to make).
- Original design was wrong because: the list went out as Flask's jsonify writes JSON, every character past ASCII as a
  six-byte escape (`ensure_ascii`, its default, never chosen for the list); UTF-8 can't encode a lone surrogate (a file
  name or a plugin's button label may hold one), so escaping those alone keeps that list whole and every other one
  small.
- Lesson: JSON sent as UTF-8 writes what UTF-8 cannot hold, a lone surrogate, as the ASCII form would, so one odd string
  never fails the whole answer, and a parser reads the same value as from the ASCII form.

## 2026-12-13 /messages takes ?limit=N
- Changed: `GET /messages?limit=N` (a named board's too) answers the board's list with `messages` cut to the newest N
  posts and one more key, `truncated`, true when posts were left out; every other field, `last_update` too, is the whole
  list's. N is a whole number from 1 (ASCII digits, at most 4,300 of them, `int()`'s own bound; the whitespace around
  them trimmed, as `str.strip` reads it); anything else is `400 {"success": false, "error": "limit must be a whole
  number, 1 or more"}`, after the board's own refusals. Without `limit` the answer is as before. While no card is drawn,
  the page asks for `?limit=12` and the whole list together on its first poll, waits only for the whole one, and drops
  an answer that can no longer change the page.
- Why we had to change: a far-away visitor waits for the whole list (257,304 B gzipped, 215,774 as brotli, on the
  largest live board, 2026-12-12) before the page can draw its first cards; the newest 12 posts are 6,534 B gzipped. Not
  measured on the live board yet: the user's pick (2026-12-12) said the first posts would draw "~150 ms sooner from far
  away", and the plan behind it took 55 ms of round trip to a far host (measured 2026-12-12). The page asks for 12, the
  cards it draws at once (`FIRST_CARDS` in scripts.js: the shortest card measured is 164 px tall with a 16 px gap,
  2026-12-09, so 12 cards and 11 gaps are 2,144 px, under a 4K screen's 2,160 at 100%), where the pick said ~20.
- Original design was wrong because: the list had one form, the whole, so the first screen waited for every post below
  it.
- Lesson: a short form of a polled list is cut from the same build at the same clock and says it is cut; the client
  takes the clock only from the whole list, so a short list never stands for the whole; and without the parameter the
  answer is unchanged.

## 2026-12-13 A file post's name is stored at most 255 bytes of UTF-8
- Changed: `POST /message` (and `/b/<slug>/message`) stores a file part's name through `clean_name`: at most 255 bytes
  of UTF-8 (`NAME_MAX_BYTES`), cut from the end of its stem so the last one or two dot parts that are an extension stay
  (`.tar.gz`; `EXTENSION`: 1 to 25 of `[A-Za-z0-9_+-]`). The stored file is named `<id>` and that last extension only
  (`.txt` for a text part with none; a picture the sniffed one). Before, the name was stored as sent, and its
  extension, whatever it held, named the file on disk. Posts stored before keep their names.
- Why we had to change: anyone may post to an open board. A name of 8,000,000 characters was stored, and `/messages`
  carried it whole to every visitor at every change; a name of 40,000 letters alternating `a` and an Arabic letter took
  WebKit 17.9 s to draw at 390 px (299 ms once cut); and an extension longer than a file system allows one name
  (`a.` and 300 `x`) made the upload answer 500.
- Original design was wrong because: the name was handled as a label of any size, and part of it went into a path on
  disk, so no one asked how big it could be.
- Lesson: a value from outside that is drawn for every visitor, or becomes part of a path, is cut where it comes in, to
  what its real uses need (here what a file system allows one name), keeping the part that carries its meaning (the
  extension).

## 2026-12-15 /last-update holds a poll that names the board's clock
- Changed: `GET /last-update` (and `/b/<slug>/last-update`) takes `?wait=<clock>`: ASCII digits, the whitespace around
  them trimmed, compared with the board's clock as doubles (the clock is nanoseconds, past 2^53, and a page holds it as
  a JSON double and sends back its own digits for it). While the clock equals it and one of the server's slots is free,
  the answer is held until the clock moves (each board's `BoardState.changed`, which `bump()` notifies), the server
  stops, or 25 s pass; then, and in every other case (no `wait`, another clock, no slot free, a `wait` that is not ASCII
  digits), it is today's answer, `{"last_update": <clock now>}`, status 200, never a 400. The slots are the threads
  gunicorn runs past the 8 every request shared before (`gunicorn.conf.py` runs 32: 24 slots), told to the app by a
  `post_worker_init` hook; with no hook (`flask run`, `python app.py`) or 8 threads or fewer there are none, and every
  poll is plain. At the server's stop the hook's signal handlers end every held poll, answered as a hold that ran out.
  Deleting a board moves its clock, so a poll held on it answers. The page asks to wait only from a visible tab whose
  last poll answered, when the page says the server holds polls (`data-wait` on `body`), asks again at once after a
  change a held poll brought (once in each tick of 5 s), and polls plainly after a held poll that the path cut. A login
  in another tab moves the clock before the browser stores its cookie, and a held poll answers the instant the clock
  moves, so a tab could fetch its list without the cookie and draw it logged out: the tab that logs in writes a key to
  `localStorage` once its login answer is in, and the other tabs of the board clear the clock they drew and fetch their
  list again on it, the newest list request winning over any still on its way (a fetch that fails is then made again
  at each tick, as a first list's is).
- Why we had to change: the user thought the 5 s poll "might be bit talky" (and a post took up to 5 s to show on another
  open page). Each open tab sent a poll every 5 s, 17,280 a day: about 6.6 MB a day over HTTPS, one poll's 380 bytes on
  the wire (a packet capture, 2026-12-14) times 17,280; held, a visible tab sends about one every 25 s while nothing
  changes, and a post from another client showed on the page in 5 to 10 ms (a prototype of this design, 2026-12-14).
  Server-sent events were weighed and dropped: a second endpoint and a second state machine in the page, `EventSource`
  reports a 401 as a network error, a stream must check the login again itself, and a client that left held its thread
  longer than a held poll does (a spike of that design with a 25 s heartbeat, 2026-12-14; its output was not kept),
  where a held poll frees it within 25 s.
- Original design was wrong because: a fixed interval makes every client choose between how late a change shows and how
  much it talks, while the poll's own answer already named the clock the client drew, all the server needed to know when
  to answer.
- Lesson: a poll that names the version it holds can be held until the version moves, bounded under the shortest
  response timeout on the path; the server holds only as many as its threads spare and answers the rest at once in the
  same shape, so no client learns a new case; the server's stop ends the held ones the way a hold that ran out ends; and
  the client falls back to plain polls by itself when the path cuts the hold. A change that moves the clock before the
  browser holds what it gives the page (a login's cookie) needs the page to fetch again once it does: a plain poll came
  at its next tick, usually seconds later, and a held poll answers the instant the clock moves, which can be before the
  browser has what the change gives the page.

## 2026-12-24 POST /message answers its new posts
- Changed: a `POST /message` (and `/b/<slug>/message`) that stores something answers one more field, `posts`: each new
  post's `id`, `type` and `filename`, as stored, in the order they were stored (the pasted message, then the `text`,
  `image`, `video` and `file` parts, each in the order sent). Nothing else of the answer changed, and a POST that stores
  nothing answers as before, with no `posts`. A card's DOM id, `message-<id>`, is now something links rely on: the page
  opened at `#message-<id>` goes to that post and marks it, also when the card comes late in the list, and a login on the
  board keeps it.
- Why we had to: a link to the board opened it at the top, so whoever followed one had to look for the post it was sent
  for, and a program that had just posted had to list the board to learn its post's id, and guess which was its own
  when another client posted at the same moment. A plugin's `ctx.post_text` has given its new post's id from the start.
- Original design was wrong because: the answer said only that the POST had worked, as if no one would refer to the
  post again. The first form of this change, before it was released, answered the ids alone: a client that had sent
  several parts then had to know the server's storing order to tell which id was which.
- Lesson: a call that makes something answers what it made from the first version, each thing by its name with what tells
  it from the others; else every client that needs it lists everything and guesses which is its own, or relies on an
  order it has to know.

## 2026-12-24 A request body is bounded by its route, and read to the disk
- Changed: every route but `/message` takes a body of at most 128 KiB, however it is framed; a larger one is a `413` (a
  route that reads no body, a delete say, answers as it would). A
  `/message` is read into one temp file, its pasted text too (still at most 64 MiB, and so is a whole urlencoded body),
  with at most 2,000 parts (1,000 before). A body that ends before its Content-Length or its last chunk is a `400` and
  stores nothing; before, a text sent urlencoded was stored as far as it had come. A paste from a browser, which
  sends CR LF for each line end, is stored with LF (`/text/<id>` gave the CRs back). A long paste is else stored as the bytes
  sent; before, bytes that aren't UTF-8 were replaced. An upload that finds the disk full is a `507` that says so.
- Why we had to change: the only bound on most bodies was the one for the largest upload, 16 GB, and a form is held in
  memory while it is read, some shapes of it at many times their size.
- Original design was wrong because: one limit, set for files, stood for every route, and the framework's form reader
  was taken to be bounded where it bounds one field at a time.
- Lesson: a limit belongs to what a route needs, is checked on the bytes as they come (a length is only a claim), and
  counts everything that is kept while they come, headers and the number of parts too; what may be large goes to the
  disk from the first byte; and a body that ends early is refused, never taken as whole.

## 2026-12-24 After ten wrong codes a board asks for three in a row
- Changed: `TOTP_BOARD_MAX_FAILURES` (10; was 20 in five minutes) counts a board's wrong codes over a day, from
  everybody. Past it a code alone no longer gets in, and the two codes before it with the code (eighteen digits) do, from
  anywhere, for `/login` and `X-TOTP` alike; twelve and eighteen digits are taken on any day, for the last codes in
  them. A `/login` past the count answers `429` with `next_code: true`, and the page keeps the last two codes and asks
  for the next one. A right code takes nothing off the count; a board's deletion does. A text that is no code (an empty
  field, anything over 64 characters) is refused and not counted; "123 456" and other scripts' digits are read. One log
  line names a board that was sent its tenth. `TOTP_MAX_FAILURES` and `TOTP_LOCKOUT_TIME` are gone, and so is the limit
  on wrong codes at setup, where the secret is the visitor's own.
- Why we had to change: twenty wrong codes from anywhere refused the right one to everybody for five minutes, for as
  long as somebody went on; and a right code cleared the count, so a board in daily use allowed far more guesses than
  the bound said.
- Original design was wrong because: it answered too many wrong codes by refusing right ones, so the bound on guessing
  was also a way to shut the owner out. Telling the owner from a stranger instead, by address, cookie or host, needs
  memory, a rule and an exception for each, and still shuts out a new phone. (Two codes in a row would be
  found with a chance of 27% in a year at the 3,400 tries a second this server can look at; three, with one of 3 in ten
  million. The owner's wait, simulated from the first code sent: a median of 46 s and 69 s at most, where two would take
  16 and 38. 2026-12-25.)
- Lesson: a bound on guessing is worked out from the chance it leaves over a year, at the rate the server can really look
  at guesses, and nothing resets it; past the bound the server asks for more proof instead of refusing, enough that no
  number of tries matters, or whoever uses the bound up shuts out the owner; the count is read and raised in one step,
  lives with what it protects and goes with it; and the log says once that a bound was reached.

## 2026-12-24 In a browser only the page's own script writes
- Changed: a POST that carries a `Cookie` or an `Origin` header, as every browser's does, is a `403` on every route
  unless it carries `X-Wpaste` too, which the page's script now sends. A script that logs in and keeps the cookie must
  send it. A page from before the update must be reloaded. A board's list asked for as a picture or a frame is a `403`
  where the browser says so (over HTTPS and on localhost). `?totp=` in an address is no longer read (`CLAUDE.md` had
  it, the README never did); the code goes in `X-TOTP`.
- Why we had to change: a page of a stranger's, or a post, could have a visitor's browser act with the visitor's logins
  and address: end their session, or send wrong codes to a board.
- Original design was wrong because: a cookie's SameSite was taken to cover it, but a login needs no cookie to do harm,
  and a post is the same site. (What browsers say a request is for is no substitute: they say it over HTTPS
  only, and not of every request.)
- Lesson: whatever writes needs a header that only a script of the same origin can add, one check before every route,
  rather than a list of the ways a browser can be made to send something, which grows; and a credential is never read
  from an address, which anybody can have somebody else open.

## 2026-12-24 The threads that wait on a client are counted
- Changed: `gunicorn.conf.py` runs 128 threads (32 before): 96 for uploads and downloads, 24 for held polls, 8 for the
  rest; a `--threads` given to gunicorn is split the same way from 32 on, and under that no poll is held (before, from 9
  on) and nothing is counted. When all 96 are taken, one transfer is ended for the next: first one with no login, then
  one whose oldest board is the one made last (a login counts for every transfer of its browser, or of a script that
  keeps the cookie, whichever board it goes to), and of equals the one that has moved nothing for the longest. What is
  still to come once a request is answered (the rest of a refused body, the client's end of a connection that closes) is a
  transfer too, read past in the request's own thread; a client that rests two seconds is hung up on. An answer over
  1 MiB made in memory (a list, the curl view) goes out of a temp file with no name. A form of any route but `/message`
  has at most 100 fields (a `413` past them).
- Why we had to change: a client that stops sending, or never reads what it asked for, holds a thread for as long as it
  likes, and the proxies in front pass its pace on.
- Original design was wrong because: it relied on a proxy that takes a request whole before it passes it on, which nginx
  does and others don't.
- Lesson: a thread that waits on a client is taken from a bounded share, so a client that stops can't hold up the rest,
  and every wait on a client counts: for its body, for its reading of the answer, for what it still sends once it is
  answered, and for its end of the connection, each in the request's own thread; when the share runs out, who gives way
  is decided by what a stranger can't have (a login, to a board as old as the owner's, wherever the transfer goes), never
  by what costs them nothing; whoever comes is let in; and what is made in memory to be sent slowly waits on the disk.

## 2026-12-24 A post's row goes when its file is gone, not before and not without it
- Changed: `/delete/<id>` and `/delete_all` answer `500` when a file can't be removed, and that post stays; a post is
  dropped for a missing file only when the file is really not there. A `video` part that doesn't start as a video or a
  sound is kept as a file. A board's display name is kept only when it leads to that board (`canonical_slug`); any other
  is stored as the slug. A board's retention is at most 32 characters. A new board never takes over a folder that
  is there under its name.
- Why we had to change: a moment's error of the disk read as "the file is gone" and dropped healthy posts, and a file
  that could not be removed stayed for good with nothing to show it.
- Original design was wrong because: `os.path.exists` answers False when it could not look.
- Lesson: an absence counts only when the question was answered; a record and the thing it stands for go in the order in
  which a failure in between leaves the thing visible; and a name one visitor picks is shown to others only when it
  leads to that visitor's own board.

## 2026-12-24 The server starts on a config and files it can use, or not at all
- Changed: a config file that is there but can't be loaded, a value its key can't take, `BASE_DIR` as `BOARDS_DIR`
  or inside it, a `mainIndex.tsv`, `boards.nsv` or `.wpaste_secret` that can't be written, and a `.wpaste_secret` that
  can't be read stop the start with an error that names the file and the key. Before, the first and the last were a line
  in the log.
- Why we had to change: a stray comma in the config ran the server on the defaults, whose retention of 4 hours deletes
  what the config meant to keep; and a registry that couldn't be written lived in memory until the restart that forgot
  every board.
- Original design was wrong because: going on was taken for the friendlier answer, but the loss came later, where nobody
  connects it with that line.
- Lesson: a server that can't have what it was told to use says so at the start and stops, when going on would lose data
  or act on other settings than its operator's; an absent config is a choice, an unreadable one is not.

## 2026-12-24 A book's frames and hint links are taken out
- Changed: what an EPUB book's page may hold in the reader. Every `<iframe>` and `<frame>`, every `<link>` that names
  anything but a file of the book, and every `<meta http-equiv>` is taken out of a chapter before it goes into its frame
  (`stripBookControls`), and `frame-src` is `'none'` in the page's policy and the book's. No file of a book is a page at
  its own address any more: an XHTML or HTML page goes as `text/plain`, which only the reader's own parser reads as a
  page, and an SVG file, a picture or a page, by a `data:` address. Before, a frame of the book's own file showed, a
  frame of another site was refused, and each page carried a policy in its own bytes, for a tab or a frame of its own.
- Why we had to change: a refused frame and a hint each reached the site all the same (its author learned the reader's
  IP address and when the page was opened), a hint that named the board was a GET with the reader's login, and a `<meta
  http-equiv>` spoke to the browser in the server's name. The policy in the bytes didn't hold in every file and every
  browser. The owner had picked "Known limitation (Recommended)" for the frames and hints on 2026-12-08 and "Correct the
  entry (Recommended)" on 2026-12-09; asked again on 2026-12-24 whether to take frames and hint links out of a book:
  "Take them out (Recommended)", which reverses both.
- Original design was wrong because: it asked what a policy refuses, not what the browser does before or beside the
  policy; and it let a book's files stay pages of the board's origin, for the sake of frames that no real book has, so
  each way to open one needed a guard of its own.
- Lesson: a policy stops what a document fetches, not every contact it causes: what no policy covers is taken out of
  untrusted markup before it goes live, by what may stay (a link to the book's own files), not by a list of what may
  not. A file from a stranger gets an address of our origin only as a type no browser runs. And a part that no real
  input uses (here a frame) is better taken out than guarded.

## 2026-12-25 A post can't act as the page
- Changed: `sanitize` (render.js) keeps no `<form>` in a post (what it holds stays), no `popover` and no `command`, and
  gives each id and name in a post, and what refers to one (a `#place` link, a label's `for`, an image map, an SVG's
  `url(#...)`, ARIA's lists of ids), the prefix `user-content-<the post's id>-`, so all of that goes on working inside
  the post and nothing but a link to `#top` or to another card reaches out of it. The box that holds a post contains its
  layout and paint. The page (`/`, `/b/<slug>`) is sent with a policy, `form-action 'none'; base-uri 'none';
  frame-ancestors 'self'` (`PAGE_CSP`): the browser sends no form from it (its own are sent by its script, as before),
  and no other site can show the board in a frame.
- Why we had to change: a post is drawn inside the board's page, under the visitor's login, and only `<style>` was taken
  out beyond DOMPurify's defaults. Those stop script, but not all that acts with the page's authority without one.
- Original design was wrong because: "no script" was taken for "can do nothing". The sanitizer's defaults are made for a
  page that has no names or logins of its own at stake; what is safe inside this page is for this page to say.
- Lesson: what visitors write is drawn inside an app's own page only once all that acts with the page's authority is out
  of it, not script alone: forms, what opens above the page or lies over its controls, and the names by which the page
  finds its elements and labels press them; each item's names get a prefix of its own, which nothing of the page's has,
  and what refers to them follows, so links, labels and
  drawings inside an item go on working (what is lost: an animation that starts on another element's name); and the page carries a policy that refuses what the
  cleaner may miss, each layer tested without the other.

## 2026-12-25 An uploaded page opened by its address shows only what it holds
- Changed: a post's own bytes (`/file/<id>` and the like, and a viewer plugin's `ctx.send_post`) go out under
  `POST_CSP`: `sandbox`, as before, and `default-src 'none'` with inline and `data:` styles and `data:` pictures, sound,
  video and fonts allowed; a video or sound goes out under `MEDIA_CSP`, the same but that its page keeps the board's
  origin and may load its own address. An uploaded HTML page shows what its file holds; a style sheet, a font or a
  picture at another address does not load. On a board anyone may post to, an SVG file goes out as a download. A PDF
  still goes out with no policy.
- Why we had to change: `sandbox` alone stops script and forms, not what a page loads, and what a page loads tells
  another site about the visitor, while the page stands at the board's own address. `sandbox` alone also gives the page
  the browser makes around a video or sound no origin, and Chromium then plays nothing.
- Original design was wrong because: it asked what an upload could do to the board, not what it could learn from the
  visitor and tell someone else.
- Lesson: a page needs no script to tell another site about its visitor, so an upload shown at the app's own address is
  served under a policy that lets it fetch no style sheet, font, picture or frame from elsewhere, not only under one
  that stops script.

## 2026-12-25 A viewer asks the core whether anyone may post
- Changed: a plugin's `ctx` has `anyone_may_post()`, `True` on a board strangers may post to (the public board, and a
  named board that is public or append). It is the question `send_post_file` asks before it draws an SVG. The picture
  viewer gives such a board's SVG no Open of its own, so the text viewer's Open shows its source.
- Why we had to change: on such a board an SVG goes out as a download, so that no post's picture draws a stranger's SVG,
  but the picture viewer names the type it sends, `image/svg+xml`, and a named type is sent as named: a post holding a
  Markdown picture of the viewer's address drew the SVG in every visitor's tab.
- Original design was wrong because: the rule sat in the answer for a file sent with no type named, and a viewer that
  names one had no way to ask whether it applied.
- Lesson: a safety rule the core keeps in its default answer is passed by the code that may name an answer of its own, so
  the core answers that code the rule's question, and the code never reads the permission a second time.

## 2026-12-25 Requests that wait for a list share the next one
- Changed: a build of a board's list reads the permission itself and takes nothing from who asked (`build_list(state,
  authed)`). A request that finds its list out of date waits for the build in flight and takes any list that was begun
  after it came (`BoardList.begun`), whatever has changed since, so as a rule it waits for one more build (what was
  seen, not a promise: the lock is not fair). A list is kept
  whatever landed during its build; a later request is served it only while it is current. A list request asks `resolve`
  again once it has its list: a login that has ended by then is answered as a visitor's, a board closed or deleted by
  then with its `401` or `404`, where the answer was the one from before the change, under the clock from before it.
- Why we had to change: a list served a waiting request only when its clock was the one that request had read, though any
  list that was begun after the request came holds all it asked for.
- Original design was wrong because: it tied a shared list to what one request had read (its clock, its permission, its
  login) to keep the three in step, where a list needs only its own clock and permission, and the login can be asked
  after it.
- Lesson: an answer that is made for many takes nothing from the one who happens to make it: whoever waited gets any
  that was begun after they came, by the order of the two and not by the version each had read, so one or two are made
  however many wait and however often the thing changes; and what one asker may see is asked again once the answer is
  there, never built into it.

## 2026-12-25 A setting that deletes says first how much
- Changed: `POST /b/<board>/settings` takes `dry_run`: it checks the fields as ever, writes nothing and answers
  `deletes`, how many posts the retention it was sent would delete now. The page asks that first and, when it is not 0,
  asks its visitor once. Without `dry_run` the change is made at once, as before. A retention that comes to 0 without
  being 0 (`0.5`, half a second) is refused.
- Why we had to change: Auto-delete `30` is 30 seconds and `1m` a minute, so a Save meant as 30 days or a month deleted
  nearly every post of the board within a minute, with no word; and `0.5` was read as 0, never.
- Original design was wrong because: the field's effect on what is already there was only to be seen after it, and the
  page could not say it, as only the server reads the value and knows the posts' ages.
- Lesson: a setting whose change can delete at once can be asked beforehand what it would delete, by the one that reads
  it, on the same call with nothing written; the question to a person is the client's, so a program's call never waits.

## 2026-12-26 The page runs no script but its own files
- Changed: the page's policy (`PAGE_CSP`) has `script-src 'self'`: no script written into the page runs, no `on...=`
  attribute, no `javascript:` address. The page's own two were moved out of its HTML: what Delete all does is bound in
  `scripts.js`, and the hop to HTTPS (with `PREFER_SECURE_COOKIES`) is a file, `static/js/https.js`. An operator who
  put a script of their own into `templates/index.html` has to move it to a file too.
- Why we had to change: only `sanitize` and `esc` kept a post's or a name's markup from running as the page, under the
  visitor's login, and anyone may post to a public board. One careless edit of either would have let it, so tests read
  the scripts' text for such edits; they missed some, and stopped honest changes.
- Original design was wrong because: the policy had left scripts out for the sake of one attribute and one inline script
  of the page's own, and the tests then grew to hold what the policy would have.
- Lesson: when a strict policy is held up by a few lines of the page's own, move those lines: a guard in the browser that
  holds whatever gets in is worth more than any number of tests that look for the ways in.

## 2026-12-26 The server compacts its indexes by a clock of its own
- Changed: `INDEX_REWRITE_INTERVAL` keeps its name, its default (20 h), its forms and its `0` (never), and now says how
  often the running server compacts the boards' indexes: its first sweep and then one every interval take the lines of
  deleted posts out of the main board's index and the index of every board the sweep goes over. It said how long a file
  had to stay unchanged before TSVZ compacted it, the registry's file too, which is now never written anew and keeps a
  line for each login. `Boards` takes `index_rewrite_interval` and doesn't use it.
- Why we had to change: TSVZ's option for it (`rewrite_interval`) goes away; 5.29 prints a warning for it.
- Original design was wrong because: it counted from the last change by anybody, so the busier a file was, the less often
  it was made smaller, and one that changes more than once in 20 hours never was; and it wrote the boards' secrets over
  in place, to save some kilobytes.
- Lesson: a clean-up that runs now and then counts from its own last run, never from the last change of what it cleans, or
  what changes all the time is never cleaned; one clock serves for all, whatever they hold; it runs where nobody waits
  for it, not in the request that happens to open the file; and a file that holds what can't be made again is not written
  over in place to make it smaller.

## 2026-12-26 A board's name is looked up without a limit
- Changed: `GET /b/<board>/access` (what a name stands for: set up, log in, open) answers however often it is asked,
  where it answered `429` past 30 times a minute from one address. The settings `ACCESS_RATE_LIMIT` and
  `ACCESS_RATE_WINDOW` are gone: a config that still names them starts, and the log says that they are ignored. Nothing
  counts by a visitor's address any more; `TRUSTED_PROXY_HOPS` stays, for the site's own address (https, its name) in the
  plain-text view.
- Why we had to change: the limit kept nobody from learning whether a board exists, and "Private board name" could say
  "Too many attempts" to a visitor who had looked up no name, as it counted what their browser asked by itself too.
- Original design was wrong because: it took this one address for the only one that tells whether a board exists, while
  the board's own page (`GET /b/<board>`) tells it too, with no limit, and has to.
- Lesson: a limit guards an answer only where no other address gives the same one without it; and one that counts a
  visitor's requests also counts those their browser makes by itself, so it can shut out a visitor it was not meant for.
