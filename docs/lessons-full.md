# Lessons (full)

Entries before 2026-12-15: `docs/lessons-full-2026-12-early.md`, and before 2026-12-01: `docs/lessons-full-2026-11.md`.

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

## 2026-12-26 A picture in a stranger's text is a link
- Changed: on a board anyone may post to, a picture in a post's text (Markdown, or HTML after Show Rendered) is a link to
  the picture, whichever site it is on, and so is a sound or a video there; nothing else in the text has the browser fetch
  anything. Copy's HTML of such a post says the same. A picture sent as a picture shows as before, and so does everything
  on a private or Read-only board.
- Why we had to change: the owner asked for it: where anyone may post, a visitor's browser asks for what a post's text
  names only when the visitor taps it.
- Original design was wrong because: the cleaning asked only what a post could do to the page; what a post has the browser
  ask for is a second question, answered at the same place.
- Lesson: what a stranger's text names is fetched by nobody who has not asked for it: it becomes a link where the text is
  cleaned, by the board's permission as that post is drawn, since a page keeps the policy it was loaded with while the
  permission changes; what fetches is found by trying every tag, attribute and style property the cleaner lets through, in
  each browser, not by a list from memory; and where one thing can be written in many ways, as an address in CSS, the list
  is of what stays, not of what goes.

## 2026-12-26 A stranger's file opens only as what can't be a page
- Changed: on a board anyone may post to, `/file/<id>` (and `/image`, `/video`) shows a picture, a sound, a video, a PDF
  or plain text; any other type, HTML and JSON as well as the SVG of before, is sent as `application/octet-stream`, a
  download. A private or Read-only board sends each type as before, and so does a viewer that names a type.
- Why we had to change: the owner asked for it: on a board anyone may post to, a file's address shows only what a browser
  shows in a viewer of its own.
- Original design was wrong because: it asked only what such a page may do there (no script, no form), not whether the
  board should show one at all.
- Lesson: where strangers may post, what they send is shown only as types that a browser gives a viewer of its own, by a
  list of those, not of the types that are pages, which grows with every browser and with the host's own table of
  extensions; everything else is saved.

## 2026-12-26 A picture over 50 MB is stored as a file
- Changed: an `image` part of a `/message` over `PICTURE_MAX` (50 MiB) is stored under the type `file`, whole and under its
  name, and the answer's `posts` says so. The page shows it as a file card, with Download and with Open, which shows the
  picture in a tab of its own (the picture viewer now takes every file that is a picture). Posts stored before keep their
  type.
- Why we had to change: the owner asked for it: a very large picture shows as a file, which a tap opens.
- Original design was wrong because: only the size of a whole post was bounded, by what the disk and the longest upload
  allow, and what the page does by itself with a part of it was given no bound of its own.
- Lesson: what a page fetches for every visitor without being asked has a bound of its own, in bytes, checked where it comes
  in and set above what nearly every real one has; one over it is kept whole, a tap away.

## 2026-12-26 A board's owner turns features and plugins on or off there
- Changed: `POST /b/<board>/settings` takes `on` and `off`, names joined by commas, beside `perm` and `retention`: the
  core's features `names`, `replies` and `reactions`, each off until it is turned on, and every plugin with a `buttons`
  hook, each on until it is turned off. A name that is no switch, or one in both, is a `400` that changes nothing. `GET`
  of the same address answers `switches`, `[{name, label, on}]`. A plugin's `SWITCH` is what Settings calls it. The
  board's row in `boards.nsv` may have an eighth cell, which holds what differs from the default (`names,-options`); the
  header line keeps its seven names. `/messages` has `features`, those of the core that are on, only when one is.
  `ctx.plugins()` leaves out a plugin that is off on the post's board.
- Why we had to change: a board several people write on as a chat wants what a clipboard board would only be in the way
  of, and a plugin could be turned off for the whole site alone, by whoever runs it.
- Original design was wrong because: it took all boards for alike but for who may use them and how long posts stay.
- Lesson: a switch is stored only where it differs from its default, so that what is added later comes with a default of
  its own, and a name that a version doesn't know is kept and means nothing to it; and a form that holds many switches
  sends the ones that were touched, never the state it was opened with, or two people who save at once undo each other.

## 2026-12-26 A post can carry a name and the post it answers
- Changed: `POST /message` takes the form fields `name` and `reply` (a post's id), and `posts` in its answer has each as
  it was stored; a board without the feature ignores its field, and a `reply` that can't be an id is a `400`. A plugin's
  action takes `name` too, and what it posts by `ctx.post_text` carries it and answers the post it was tapped on. In
  `/messages` a post may have `name`, and `reply`, `{id, name, text}`, with `text` null once the answered post is gone. A
  post's row may have cells after its file's name for them.
- Why we had to change: on a board that many write on nobody could tell who had written what, and people addressed each
  other by hand.
- Original design was wrong because: a post held its content alone, and whatever was to go with it had to be written into
  the text, where anybody can write anything and nothing can be updated.
- Lesson: what goes with a thing that is sent is a field of the same body, never of the address, so whatever sends it
  again sends that too; the answer says what of it was stored, or a sender can't tell that a part it knows was ignored;
  and what one item shows of another is worked out where all of them are at hand, not where a part of the list arrives.

## 2026-12-26 Reactions
- Changed: `POST /b/<board>/react/<post>` gives a post one of sixteen emoji (`on=1`) or takes it back (`on=0`), as `me`, 22
  random characters that a client makes up once for a board. In `/messages` a post may have `reactions`,
  `[{emoji, by}]`, with the mark of each who gave one, the first 12 characters of the base64url of the SHA-256 of their
  `me`; every `200` of `/react` answers the caller's as `mark`.
- Why we had to change: a chat's shortest answer was a post of its own.
- Original design was wrong because: nothing about a post could change once it was stored but its being there.
- Lesson: a request that many may send about one thing says what is to be, never "the other of the two", so that one sent
  twice, or late, does no harm; and where there are no accounts, whoever did a thing is known by a secret of their own
  making, of which others see only what is worked out from it, one way, and long enough that nobody can make a secret that
  gives the same: a part of the secret itself lets anyone make one that passes for theirs.

## 2026-12-27 An empty board that nobody uses goes by itself
- Changed: a private board that holds no post's file and that nobody has used for `EMPTY_BOARD_LIFE` (31 days, a new
  config key; `0` for never) is removed by the sweep: its code stops working and its name is free. A use is a request
  that is logged in to it, by a session or a code, and one that asks for more than to read, whoever sends it. The last
  use of each board is kept in `boards/.used`, one file with the time it was written, which each sweep replaces whole.
  `Boards.delete` takes an `unused_since` and moves the folder aside before the registry's row goes, for an owner's
  deletion too: one that the disk refuses is an error, and leaves the board as it was, where it took the row and left
  the files.
- Why we had to change: the owner asked for it: anyone may make a board, a long random name for one afternoon too, and
  each stayed for good, its name taken, until somebody deleted it by hand.
- Original design was wrong because: a post had a time to live and the board that held it had none, so what nobody
  needed any more could only grow.
- Lesson: what is removed because a sign of life is missing is removed only by who was there to see one: it keeps the
  time of its own last look with what it saw, and after a gap (it was off, an old copy was put back, the clock jumped)
  counts everything from now; it reads its clock once for a whole look; it asks again under the lock that whoever gives
  the sign needs; and it takes whatever it can't read or write as a reason to keep. A sign is noted where it costs its
  giver nothing and can't fail, not written to a disk that may be full. What is kept over a restart is one file, written
  anew beside itself and renamed over the old one, never a time set on a file that may belong to another account. And
  the thing is taken away before its record, so that a refusal in between leaves it whole.
