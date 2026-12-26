# Known limitations and deferrals

Deferred entries are planned work; known limitations are approved by the repo's owner. Reviewers read this first and
don't raise these again without new evidence.

### Successful setups and logins are not throttled
- Kind: known limitation.
- What the operator sees: anyone may make boards, as many and as fast as the server answers; each stays until its owner
  or the operator deletes it. A board that was made and never used costs its row in the registry: 400 of them took no
  thread, no memory and no CPU that could be measured. Boards in use cost more: 400 of them loaded took 400 threads and
  two thirds to four fifths of a CPU core (about an eighth once they had been idle for ten minutes), and the slowest of
  20 page loads 50 to 470 ms against 5 to 10 (2026-12-25, in a container on a busy host). So many boards in use slow
  every page of every board down, the more the more there are; with thousands the server reaches what the service may
  start (systemd's `TasksMax`) or hold in memory, and then answers slowly or not at all. A restart doesn't help while
  they are there. Boards and logins made by the thousand also grow the registry file, which a tool that reads it whole
  may then refuse, until TSVZ compacts it (after `INDEX_REWRITE_INTERVAL`, 20 h by default, with no change to it). What
  the operator does: stop the service, `admin list`, `admin remove-board` for each board that isn't theirs, start.
- Why: a successful setup or login needs a code that matches a secret the client holds, so it is no guess, and anyone
  may make a board by design. A limit per address needs a measured number (every number has a reason) and is only as
  good as the client address: with `TRUSTED_PROXY_HOPS` wrong, every visitor counts as one, and it would stop the owner
  too. The fix, if needed: a cap on the number of boards, no new boards from strangers, or a throttle per address like
  `/access`'s, sized from real use.
- Revisit when: boards that nobody knows show up in `admin list`, or the registry grows past a few MB.
- Approved: 2026-11-19, the owner picked "Known limitation (Recommended)". Put right 2026-12-24 (what a flood does to
  the pages), when the owner chose "Leave it", with the words "warn me if people seem to be exploiting it. so far all
  good".

### The curl view shows the flags of England, Scotland and Wales with `_`
- Kind: known limitation.
- What the operator sees: in the plain-text view a terminal gets, a text post or a file name holding one of these three
  flags shows the black flag followed by `_` characters, one for each tag character: "Come on 🏴______!" for the
  England flag. The page and `/text/<id>` show and send the text as it was posted.
- Why: these three are the only emoji built from tag characters (U+E0020-E007F), which are invisible and are the known
  way to hide ASCII text inside a line. Keeping them would let an anonymous post on the public board carry text a
  person at a terminal cannot see. Keeping them only inside a flag sequence would make the rule depend on the characters
  around each one, unlike the per-character rule that both this view and its client copy use.
- Revisit when: the owner posts one of these flags and minds how it shows.
- Approved: 2026-11-19, the owner picked "Known limitation (Recommended)".

### A page left open 31 days without a reload outlives its login
- Kind: known limitation.
- What the operator sees: a board's login lasts 31 days (Flask's default `PERMANENT_SESSION_LIFETIME`) from the last
  page load, login or logout; polls don't extend it. A board tab left open and polling that long with no reload loses
  its login: on a private board the next poll draws the locked panel; on a read-only or append board the logged-in
  controls stay until a send fails with "Login required", and after the code the page reloads; in Chromium and WebKit
  the text typed in the compose box is then gone (Firefox keeps it).
- Why: polls stopped sending the session cookie (2026-12-05), because a poll answered just after another tab's login
  wrote the old cookie back and the login was lost (reproduced 3 of 3, about 2% per other open tab per login at a
  100 ms round trip). Re-sending it from a poll once a day would bring that race back for the first poll of each day,
  and a longer lifetime is a security call. Reaching this takes 31 days with no reload, and it costs one code.
- Revisit when: the owner meets it, or a board is kept open as a long-running display.
- Approved: 2026-12-05, chief's decision (C478), option "Accept it as a known limitation (Recommended)".

### A plugin that hangs (a hook or its import) holds a server thread
- Kind: known limitation.
- What the operator sees: a plugin function that never returns (a network call with no timeout inside `buttons`,
  say) holds the thread that called it. A board's list is built after a change for each kind of viewer that may read it,
  and kept, by a request that finds it missing or out of date or by `wpaste-lists`, the one background thread that
  rebuilds every board's list after a change; so a `buttons` or `can_preview` that hangs holds the build of that board's
  list: when the background thread was building it, nothing is rebuilt in the background any more, for any board, and
  each later request for that list (that board, that kind of viewer) waits for the build, holding one of the server's
  threads (128 by `gunicorn.conf.py`, which the example unit uses; held board polls take up to 24 of them, each for at
  most 25 s, and uploads and downloads up to 96); when a request holds that list's build hung, the
  background thread stops the same way as its round reaches that list (both wait on the list's build lock); a hook of a
  plugin's own page or action holds the thread of the request that runs it. With all of them held, the whole site stops
  answering until a restart, as before the lists were kept. A plugin whose import never returns holds the one request
  thread that started the load, and the reload with it: the site goes on with the plugins already loaded (none, at the
  first load after a start), no later plugin change loads, and nothing is logged. Any request that checks the plugin
  files can start the load, the first one after a start or a plugin change: a browser's page load, a board poll, a
  list, a plugin's page or action, or a plugin's static file. Its visitor sees, for a page load, a page that draws
  nothing until it is reloaded; for a poll, the live dot reads "offline" from 4 s on (its tooltip says the server timed
  out; at 600 px and below only the dot's colour shows), but for a held poll (a shown tab, where the server holds
  polls) it stays "live": the held poll fails at its deadline, 29 s, the tab then polls plainly, and its next poll,
  which finds the load under way, answers; for a list from 30 s on (a page's first list reads "connecting"
  until then), until its next poll answers (a request that finds a load under way goes on at once, with the plugins it
  has); for a plugin's page, action or file, a request that does not answer (for an action, after 30 s a toast says that
  no answer came and that it may have arrived, and the button takes taps again). To take the plugin out, run
  `admin plugins disable NAME` or remove its folder; then restart.
- Why: plugins are trusted code like the core, where a hang does the same, and Python cannot stop a stuck thread. The
  README tells plugin writers where their functions and their import run (the request threads, and `buttons` and
  `can_preview` on the list rebuild's thread too) and that they must not block.
- Revisit when: a plugin needs slow or network work, or a plugin's import has hung (the fix: load plugins in a thread
  of their own with a time limit, a stuck load abandoned).
- Approved: 2026-12-07, the user: "Accept it (Recommended)" (a hook). Widened to an import 2026-12-08 by chief's
  decision C580 (option 1 of Q-P5; the user may reverse it: "load plugins with a time limit"). Corrected 2026-12-13 by
  chief's decision C682 (the kept lists: a hung hook holds a list's build; undo words: "give a plugin's hooks a time
  limit"). The page-load clause (a browser's page load may start the load and then draws nothing until reloaded)
  accepted 2026-12-13 by chief's decision C685 (undo words: "revert the page-load plugin load"). Corrected 2026-12-15 by
  chief's decision C870 (held polls: 32 threads, up to 24 held for at most 25 s each; the live dot of a tab that holds
  its polls); undo words: "leave the plugin-hang entry's facts as approved".
  The words of an action's toast put right 2026-12-25.

### While somebody means to disturb the site, a long upload or download of a visitor who is logged in to no board can be cut
- Kind: known limitation.
- What the operator sees: when all 96 places for uploads and downloads are taken, one transfer is ended for each new
  one, first those of visitors who are logged in to no board. So such a visitor's upload, on the public board too, can
  fail and must be sent again, and a download can stop part way. A browser that is logged in to one of the operator's
  boards is spared on every board, the public one too, and an agent that sends a board's code is spared on that board;
  unless the others are logged in to an older one.
- Why: a visitor who is logged in to no board can't be told from a stranger. Log in to a board before anything big.
- Revisit when: it happens without anybody meaning harm.
- Approved: 2026-12-25, chief's decision (C1354), option "Known limitation (Recommended)"; undo words: "give visitors
  without a login a share of their own during a flood".

### A connection that breaks as a post is sent can leave the post there twice
- Kind: known limitation.
- What the operator sees: the same post twice, and "Sent". Chromium and Firefox send a POST again by themselves when a
  connection they had kept open breaks before the answer has come; when the first one had arrived whole, both are
  stored. The page sends it once each time (Chromium 160 and Firefox 162, with a relay that breaks connections,
  2026-12-25). It takes a break between the post's arrival and its answer.
- Why: rare, nothing is lost, and Delete takes the second one away. To know the second one the server would need a number
  the page gives each sending, which changes what a POST means.
- Revisit when: a double is seen in real use.
- Approved: 2026-12-25, chief's decision (C1398), option "Known limitation (Recommended)".

### A stranger can take every held-poll slot, and every open board then polls every 5 s
- Kind: known limitation.
- What the operator sees: anyone who may read a board (on the public default board, anyone) can hold every held-poll
  slot (24 with gunicorn.conf.py's 128 threads) by sending that many `GET /last-update?wait=<clock>` requests and
  sending them again every 25 s; each connection may be closed at once, since the server sees a client leave only when
  its hold ends. Meanwhile every visible tab on every board of that server, private boards too, polls every 5 s as
  before held polls, so a post shows up to 5 s late; nothing stops: the other threads stay free (8 for every request
  that waits on nobody, 96 for uploads and downloads). Measured 2026-12-15 on a real gunicorn of that version, with 32
  threads: 24 bare requests sent in 1.3 ms held all 24 slots for 25.1 s; a tab's `?wait=` then answered at once (1 ms),
  and plain polls beside the 24 answered in a median of 0.38 ms. A tab hidden or closed during a hold keeps its slot the
  same way, until the hold ends (at most 25 s).
- Why: the worst case is the polling every board had before held polls; a fix adds parts (a share of the slots kept for
  logged-in viewers, or a cap per client address, which needs `TRUSTED_PROXY_HOPS` right on every install).
- Revisit when: it is seen, or a board's owner needs held polls while someone floods the slots.
- Approved: 2026-12-15, chief's decision (C868), option "Known limitation (Recommended)"; undo words: "keep part of the
  held-poll slots for logged-in viewers".

### A flood of requests slows every board for as long as it lasts
- Kind: known limitation.
- What the operator sees: while somebody floods a large board with requests, a new post shows seconds late on every open
  page of every board, and a page's dot says "offline" now and then. The site is quick again 4 to 11 s after they stop.
  Measured 2026-12-25 on boards of 19,000 files and of 35 MB of texts, on a busy host: another page's poll took 1 to 4 s,
  6.6 at worst.
- Why: one small server can always be slowed by somebody who means to. A bound on the requests that wait would hand out
  lists that lack the newest post, to the one who has just sent it too.
- Revisit when: it is seen.
- Approved: 2026-12-25, chief's decision (C1408), option "Known limitation (Recommended)".

### Over plain HTTP, a seventh visible tab of the site waits up to 25 s to load
- Kind: known limitation.
- What the operator sees: a browser opens at most six HTTP/1.1 connections to one site, and every visible tab of a board
  holds one of them for up to 25 s, so with six visible tabs of the site open in one browser over plain HTTP, a seventh
  tab's page waits for a hold to end before it loads: 17.9 s in Chromium 160 and 17.6 s in Playwright's WebKit 27.2,
  measured on this version with the seventh tab opened 7 s after the six, each holding its poll (2026-12-15). Over
  HTTP/2 or 3 the requests share one connection and it does not arise.
- Why: the six-connection limit is the browser's; the fix (hold polls only when the page came over HTTP/2 or 3, read
  from the page's own navigation timing) adds a part, untested in Safari, for a setup that few run with seven tabs.
- Revisit when: someone reports it.
- Approved: 2026-12-15, chief's decision (C869), option "Known limitation (Recommended)"; undo words: "hold polls only
  when the page came over HTTP/2 or 3".

### Over plain HTTP, an EPUB book's obfuscated fonts give way to the browser's
- Kind: known limitation.
- What the operator sees: on a board reached over plain HTTP at an address other than localhost, a book whose fonts
  are obfuscated (META-INF/encryption.xml naming the IDPF algorithm) shows its text in the browser's own fonts; over
  HTTPS, or on localhost, in the book's. A text that needs its own font (a script the device has no font for) reads
  badly there.
- Why: foliate-js undoes the obfuscation with a SHA-1 from the browser's Web Crypto, which a page served over plain HTTP
  off localhost doesn't have; the reader gives it a key that leaves the font as it is, so the book opens (before
  2026-12-25 it didn't). The font itself would take a SHA-1 of our own, about 20 lines.
- Revisit when: an operator serving the board over plain HTTP reports it.
- Approved: 2026-12-25, chief's decision (C1353), option "Known limitation (Recommended)"; it takes the place of the
  entry approved as C597; undo words: "unscramble such fonts with our own code".

### An EPUB book's SVG picture, opened in a tab of its own, can contact a site it names
- Kind: known limitation.
- What the operator sees: an SVG picture of a book whose address someone copies and pastes into a tab is a page of no
  site there, with no login; like any page a link of the book opens, it can run its own script and ask the sites it
  names for anything, and so tell them the reader's IP address. (An SVG page of a book goes by the same kind of address,
  which the reader offers no way to copy unless the book also shows it as a picture.) In the reader a book asks nothing
  of any site until a link in it is followed (2026-12-25, Chromium 160, WebKit 27.2 and Firefox 162; Safari itself
  unchecked).
- Why: an `<img>` takes an SVG picture only as an SVG document, and a policy written into one doesn't hold in every
  browser once it is opened by its address. Until 2026-12-25 a chapter's frames and hint links could reach a site; the
  reader now takes them out.
- Revisit when: books from strangers are read on a board.
- Approved: 2026-12-08, the user: "Known limitation (Recommended)". Corrected 2026-12-09, the user: "Correct the entry
  (Recommended)". Cut down to this on 2026-12-24 by the user's pick on frames and hint links, "Take them out
  (Recommended)": what is left, a file of the book in a tab of its own reaching a site, was part of what they approved.

### A fixed-layout EPUB book with a chapter file missing shows a blank page, or passes over it
- Kind: known limitation.
- What the operator sees: in a fixed-layout book whose reading order names a chapter file the zip doesn't hold, or an
  empty one, that page is blank, or passed over with no word; a chapter file that is damaged shows the line that this
  part of the book is damaged, and so does any of these in a reflowable book.
- Why: the reader's stand-in page is the reflowable renderer's; the fixed-layout one draws a page with no file as blank
  (`fixed-layout.js`, `#createFrame`), and changing that would reach into the library's internals for broken books only.
- Revisit when: a real book shows it.
- Approved: 2026-12-08, chief's decision (C598), option "Known limitation (Recommended)".

### An SVG page's own :first-child style may change in a fixed-layout EPUB book
- Kind: known limitation.
- What the operator sees: in an SVG page of a fixed-layout book that names a style sheet by `<?xml-stylesheet?>` and
  whose own style picks elements by their place among their siblings (`:first-child`, `:nth-child`), a part may show in
  the wrong colour.
- Why: only the page's root goes into the chapter's frame, so the reader puts that style sheet in as a `<link>`, the
  first child of the `<svg>`; a `<link>` put last would move the fault to `:last-child` and change the order of the
  style sheets.
- Revisit when: a real book shows it.
- Approved: 2026-12-08, chief's decision (C602), option "Known limitation (Recommended)".

### Safari may delete the EPUB reader's saved places
- Kind: known limitation.
- What the operator sees: Safari deletes what a site's scripts stored, the reader's saved places and the board's
  theme choice, after 30 days of use with no click, tap or key press on the site or another of its registrable domain
  (scrolling doesn't count; only days on which Safari is used count); a book then opens at its start. A web app added to
  the Home Screen is exempt for its own site.
- Why: the place is kept in the browser only, by the owner's pick ("Yes, per browser (Recommended)", 2026-12-07);
  this is WebKit's tracking prevention. Keeping it on the server would reverse that pick. The 30 days are WebKit's
  source's (`shouldRemoveAllButCookiesFor` in `ResourceLoadStatisticsStore.cpp`, branches safari-7625 and safari-7626,
  read 2026-12-24; not timed in Safari); webkit.org/tracking-prevention still says 7, which the source keeps for a site
  reached from a tracker by a link that carries tracking data.
- Revisit when: the owner loses a place to it, or a Safari has WebKit's change e5f3353 (2026-12-10), which ends this
  deletion for every other site while Safari takes tracking data out of links (then the entry can go).
- Approved: 2026-12-08, chief's decision (C600), option "Known limitation (Recommended)".

### A link in an EPUB book to a file its spine doesn't list does nothing
- Kind: known limitation.
- What the operator sees: a link in a book to one of its files that the book's spine doesn't list (a picture, a PDF, a
  page left out of the spine), or to a `tel:` or `sms:` address, does nothing when tapped or clicked, with no message;
  links to its pages (a page the spine marks `linear="no"` too), to a place in a page, and to web and mail addresses
  work when tapped or clicked (a link the browser opens itself: the next entry).
- Why: opening such a file needs an address made outside foliate-js's hooked path, where the reader gives each file its
  type (`onBookFile`); such links are rare in books, and EPUB 3.3 ("The spine element") requires every content document
  that a book links to in its spine, so such a link is the book's own error.
- Revisit when: a real book needs it.
- Approved: 2026-12-08, chief's decision (C601), option "Known limitation (Recommended)".

### A link in an EPUB book that the browser opens itself goes to its own address
- Kind: known limitation.
- What the operator sees: a tap or click on a book's link works as the entry above says; but a middle click, or the
  menu's Open in New Tab, opens the link's own address, resolved against the reader's page, in a new tab: a link to
  another page of the book opens a Not Found page of the board (before 2026-12-09 a blank tab), a link to a place in the
  same page opens the reader again (before, the chapter's own `blob:` address), a root-relative link opens that path of
  the board's site with the reader's login (such as `/messages`, the public board's list), and a link to another site
  opens that site; each is a GET, which changes no post or setting beyond what any visit to the board does.
- Why: a chapter has no address of its own to open in a tab: it lives in the reader's frame. A middle click could be
  turned into a page turn in the reader, but the menu's Open in New Tab can't be caught, and the turn would be a second
  path for a rare way to open a link.
- Revisit when: the owner wants a chapter in a tab of its own.
- Approved: 2026-12-09, chief's decision (C636), option "Known limitation (Recommended)".

### A frame in an EPUB book's page doesn't show
- Kind: known limitation.
- What the operator sees: where a book's page holds a frame (`<iframe>`, `<frame>`) of another file of the book, of a
  page written into it (`srcdoc`) or of another site, nothing shows in its place.
- Why: a frame reaches the site it names even when the policy refuses it, Firefox for iPhone downloads a framed file of
  the book, and a frame written into a page has the reader's own address. The reader takes every frame out of a chapter.
  Of 283 public books only 8 frame anything, all of them tests of the W3C's (2026-12-24).
- Revisit when: a real book shows one.
- Approved: 2026-12-24, the user: "Take them out (Recommended)".

### A picture an EPUB book offers in several files shows the one its `src` names
- Kind: known limitation.
- What the operator sees: where a book offers one picture in several files (`srcset`, `<picture>`), the reader shows the
  one the `<img>`'s `src` names; a `<picture>` shows that fallback. On a dense screen it can be less sharp than another
  reader shows it. Where the book's styles set no size, the picture is drawn at that file's own, whatever `sizes` asks
  for, so it can be smaller or larger than in another reader. A picture with no `src` (invalid HTML) shows no picture,
  only its `alt` text when it has one.
- Why: the browser would pick the file, or size it, after foliate-js has counted a chapter's pages, and then chapters
  lose their last pages, pages flicker and swipes are undone. So the reader takes `srcset`, `sizes` and `loading` out of
  each chapter (`stripBookControls`). None of 254 public books (IDPF's samples, the W3C's tests) holds any of them or a
  `<picture>`; pages converted from the web do.
- Revisit when: a real book looks blurred.
- Approved: 2026-12-22, chief's decision (C1016; undo words: "the book reader must keep the several picture sizes").

### A text file that doesn't say its encoding can open in the wrong letters
- Kind: known limitation.
- What the operator sees: Open on a text file in an encoding other than UTF-8, or UTF-16 with a byte-order mark, shows
  the letters of the encoding the browser picks; the ASCII in it shows right, but for a letter right after one past
  ASCII, which a wrong guess can swallow, and Download gives the bytes as they are. Tried with real sentences
  (2026-12-24): Chromium 160 and Firefox 162 guess from the text, and were right on Chinese
  (GBK, Big5), Japanese (Shift JIS, EUC-JP), Korean, Russian, Greek, Polish and Windows-1252 texts, wrong on German in
  the DOS code page 850 and on Vietnamese, Chromium also on Czech in ISO-8859-2 and a short Thai one. WebKit takes the
  device's own default: Playwright's WebKit 27.2 takes Windows-1252, so it showed only the Windows-1252 ones right.
  Safari itself is untried; by WebKit's source (2026-12-25), an iPhone's default goes by its first language (simplified
  Chinese: EUC-CN, read as GBK; traditional Chinese: Big5, or Big5-HKSCS for Hong Kong; Japanese: Shift JIS; Korean:
  EUC-KR; Russian: Windows-1251; any other: Windows-1252), and a Mac's by its region. So a GBK log opens right on an
  iPhone set to simplified Chinese. WebKit's own guessing is off by default.
  A file named `.html` or `.htm` on a private or read-only board is not the text viewer's: Open shows it as a page there.
  The first 8 KiB decide for the whole file: when they are plain ASCII it goes out as UTF-8, and a letter of another
  encoding further on shows as � in every browser. A short text in another encoding can pass for broken UTF-8 and go out
  as UTF-8, wrong in every browser (10 of 199,949 runs of 3 to 10 Chinese, Japanese or Korean letters), and a UTF-8
  text, however long, with a broken byte in those 8 KiB and four or fewer whole characters past ASCII to each goes out
  with no charset: those characters (the dashes and ticks of an English log, say) show in the letters the browser picks.
  These get no Open, only Download: a text in another encoding with a control byte that only a binary file holds in its
  first 8 KiB (a terminal capture's bell or backspace), and so a terminal capture in UTF-8 that is broken and holds few
  characters past ASCII, UTF-16 that is broken after its mark, and UTF-16 without a mark, which holds NUL bytes, as a
  binary file does. A binary file whose head holds none of the control bytes that tell one gets Open and shows garbage:
  29 of some 127,000 on one host, 28 of them under 100 bytes, fuzzers' test inputs left out.
- Why: nothing in such a file says what it is; a guess of our own needs a detector, a new dependency for what Chromium
  and Firefox already do.
- Revisit when: the owner meets a file on the board that they can't read this way.
- Approved: 2026-12-09, the owner's answer, option "Also open UTF-16 with a mark (Recommended)": "A UTF-16 file that
  starts with a byte-order mark gets Open (browsers show it right; a few lines); other encodings keep Download only, as
  a known limitation with a README line." 2026-12-24, the owner's answer, option "Yes, open them (Recommended)", which
  opens the other encodings; UTF-16 without a mark still keeps Download only. 2026-12-25, chief's decision (C1397), option
  "Known limitation (Recommended)": all that is written above, which is more than the owner was told on 2026-12-24.

### A post whose file name is not UTF-8 is refused whole
- Kind: known limitation.
- What the operator sees: a client that sends an upload's file name in an encoding other than UTF-8 (curl `-F` on a
  system whose file names are Latin-1, say a file named `caf\xe9.md`) gets `400 {"success": false, "error": "nothing to
  post"}`, and nothing of that POST is stored: its other files and its message neither. Browsers send file names in
  UTF-8 (the HTML standard's form encoding; RFC 7578 calls UTF-8 typical), so the page never meets it.
- Why: wpaste reads a `/message` with Werkzeug's multipart decoder (3.1.9, and its main branch on 2026-12-13), which
  decodes each part's headers as strict UTF-8; on that error `PostForm` keeps nothing of the form, as Werkzeug's own
  form reader does, and never sees the parts after it. A workaround would subclass the decoder's private
  `_parse_headers`, which can change in any release; such clients are rare, and the failure is loud, not silent.
- Revisit when: a real client meets it, or Werkzeug changes how it reads a part's headers.
- Approved: 2026-12-13, chief's decision (C720), option "Known limitation (Recommended)"; undo words: "read a part's
  headers as Latin-1 when they are not UTF-8".

### A 64 KiB post of deeply nested lists or quotes takes 1.6 to 2.7 times as long to draw as a dense table
- Kind: known limitation.
- What the operator sees: a Markdown post of lines of 49 nested `- `, or of blocks of quotes 99 deep with a blank line
  between, at the 64 KiB bound (about 64,000 elements: 63,536 and 64,200) takes the page 1.6 to 2.7 times as long to
  draw as a dense table of the same 64 KiB (two cells a row, 32,766 elements: the reference of the shapes check).
  Measured 2026-12-12 in the real page, the post alone on a board, 390 px wide, from navigation until the card is laid
  out, medians of three: Chromium 160 0.68 to 0.77 s (the table 0.38 s), Firefox 162 0.64 to 0.75 s (0.38 s),
  Playwright's WebKit 27.2 0.85 to 1.42 s (0.52 s). Those lists, then as many padded table cells as `PADDED_CELLS_MAX`
  lets through (8,000: 68,405 elements), took 2.2, 1.5 and 2.5 times the table in Chromium, Firefox and WebKit
  (2026-12-21, on a busy host, medians of five loads, each in turn with the table's). A board of such posts costs that
  for each of them: on a board of ten (Chromium 160, 390 px, medians of three, two runs on 2026-12-13, the first on a
  loaded host), ten posts of 64 KiB of nested lists took 4.1 to 5.9 s to draw, ten of quotes 4.6 to 5.8 s, ten dense
  tables 2.5 to 3.8 s, and ten small posts 0.05 to 0.06 s.
- Why: the browser's own layout of that many elements, and DOMPurify's walk of them: linear in the elements, and
  capped by the 64 KiB text bound.
- Revisit when: such a post is seen on a board, or Safari shows a long list slowly (real Safari was not measured, only
  Playwright's WebKit).
- Approved: chief's decision C667, 2026-12-12 (option 1 of the question, not the user's words; undo: "bound a post's
  element count").

### A post made to be slow can hold a tab for a few seconds
- Kind: known limitation.
- What the operator sees: on a board anyone may post to, a text post of up to 64 KiB made to be slow holds each
  visitor's tab while its card is drawn: up to 5 s in Playwright's WebKit (11 s at worst), 5 to 8 s in Chromium and
  usually 3 s in Firefox (2026-12-22, a busy host, 390 px), where 64 KiB of lines of 49 nested `- ` took 2.5 to 5.5, 1.1
  to 2.4 and 1.1 to 2.3 s. One that is slow to read holds the tab about half a second and shows its source. Several such
  posts add up. The board's owner can delete one; if the page is too slow for that, `POST <the board's
  address>/delete/<post id>` does it without the page (README, for the code it needs).
- Why: it is the browser's own layout of one long paragraph. Real files rarely come near it: of 22,427 distinct Markdown
  files, the longer ones cut to 64 KiB, three have over 500 elements in a paragraph, at most 784, and show as source,
  and none has a word over 3,701 characters (2026-12-25). Ending it means not rendering strangers' Markdown, or folding
  real posts.
- Revisit when: a real post meets it, such a post is seen on a board, or a new shape takes over three times as long as
  the nested lists in the same run.
- Approved: 2026-12-22, chief's decision (C1012; undo words: "strangers' Markdown shows as source until a click").

### An options block after a badly formed code block in a list item may get the wrong buttons
- Kind: known limitation.
- What the operator sees: the options plugin reads Markdown's code fences by their own indentation, as at the top
  level, where the page reads a fence inside a list item from the item's indent. Where the two differ, an options
  block after it gets no buttons though the page draws it, or an example of the syntax the page draws as code gets
  buttons. That happens when a list item ends with its code block open (left open, or closed by a line outside the
  item), or when a fence line in an item sits four or more spaces in but no more than three past the item's indent; a
  list's code block whose fence lines are indented up to three spaces and close inside the item matches the page
  (measured 2026-12-13 on 48,000 generated texts: quotes, tables, indented code and paragraphs gave no difference; a
  set weighted toward such broken list shapes, 254 of 8,000). The same holds for a named plain-text file (`.txt`),
  which the page shows as plain text: a line of three or more backticks or tildes above an options block still hides
  it from the rule, though the reader sees no code block there. The reader still sees every option and can type a
  reply.
- Why: reading list items as the page does needs a list parser (content indents, lazy continuation lines), more parts
  than the good it does, for Markdown that is badly formed; and the plugin can't know how the page will draw a paste,
  so it reads every text post the same way.
- Revisit when: a real post meets it.
- Approved: 2026-12-13, chief's decision C690 (undo words: "read list items as the page does in the options plugin").

### On a private or read board, some raw HTML in a Markdown post shows its source
- Kind: known limitation.
- What the operator sees: the source in place of the picture for an SVG, a video or a player with no attribute, with a
  backtick or another of its kind in it, or with a blank line or a comment line in it and text before it (on its line,
  or on the line above it) or a word right before its closing tag, or, in a list, whose opening tag fills its line and
  whose other lines aren't indented under the item. One that was left open takes what follows with it up to a line that
  starts with its closing tag. Form fields, buttons, `<dialog>` and `<template>` show as the text they are. A line that
  starts with the tag of a block is HTML whatever follows, so "`<details>` blocks fold now." at a line's start, without
  the backticks, folds what comes after it, and a word with more after its name (`<a trip>`) is taken for a tag and
  gone. An `.svg` file shows as a picture as before. Of 17,139 Markdown files with tags none has such an SVG, one has
  buttons, and about 20 have such a word (2026-12-25).
- Why: to draw them, the tags of a whole post would have to be matched with each other, and then a tag named in a
  report hides what follows it.
- Revisit when: the owner meets one of them in a post of their own.
- Approved: 2026-12-25, chief's decision (C1412), option "Known limitation (Recommended)".

### On a private or read board, raw HTML whose formatting tags the browser rebuilds in every block can hold the tab
- Kind: known limitation.
- What the operator sees: on a private or read board (where only someone logged in posts), an HTML post, or raw HTML in
  a Markdown post, of formatting tags left open holds the tab of everyone who opens the board until it is drawn, and
  some crash it: the browser's HTML parser rebuilds every formatting element still open at each block. Measured
  2026-12-13 on the code before the change below (the post alone on a board, 390 px, one run on a public and one on an
  append board; a private or read board takes the same code path and was not timed): `<p>`, 300 `<b class=N>` left open
  and 300 `<div>a</div>` (7.4 KB, 90,601 elements) took 4.3 to 4.6 s in Chromium 160 and 1.1 to 1.2 s in Playwright's
  WebKit 27.2; 700 of each (17.4 KB) was not drawn in 60 s in Chromium and took 7.3 to 9.6 s in WebKit; `<p>`, 4,000 `<b
  class=N>` and `<p>a` (55 KB) 28 to 35 s in Chromium, 0.2 to 0.4 s in WebKit; 2,000 `<b class=N><div>` then 2,000
  `</b>` (45 KB) crashed Chromium's tab after 11 s and took 2.3 to 4.3 s in WebKit. As raw HTML in a Markdown post
  (`**x**` and a blank line before each): 2.5 to 3.7 s, 57 s or more, 18 s and a crash in Chromium. A board of 20
  ordinary posts and the first shape newest (21 posts) drew its first card in 6.2 to 6.3 s in Chromium (0.13 to 0.18 s
  without it).
  On a board anyone may post to (the default board, a public or append board) it is closed at the source (2026-12-13):
  nothing parses a post's raw HTML before a click. An HTML post (a paste that starts with `<` and does not look like
  Markdown, or a `.html` or `.htm` file) shows its source, with Show Rendered, and Markdown renders with raw HTML as
  text, Show Rendered too. A paste that starts with `<` is Markdown when it looks like Markdown: a strong sign (a fence,
  a link to an `http://`, `https://`, `/`, `#`, `./` or `../` address, a table separator row, `**bold**`) or two weak
  ones (a heading, a list item, a quote, inline code, an underlined heading) and no code hint (a shebang, a line ending
  in `;`, `{` or `}`, two YAML-style keys). So a comment, an autolink or an unknown tag before a heading and a list,
  bold text or a link is Markdown, while one before a single heading (`<!-- note -->`, then `## Steps`) has one weak
  sign and shows its source, with a Show Rendered (before this change it showed as plain text, with no toggle). The four
  hostile posts above, and each wrapped as Markdown, draw their card in 33 to 59 ms in Chromium and 58 to 116 ms in
  WebKit (from navigation until laid out, the post alone on a board, three runs on the default board and three on an
  append board, the detection as it is now; the Markdown notes that start with a comment were not timed; the change as
  first built, before a Markdown paste led by a tag stayed Markdown, gave 52 to 213 ms and 62 to 113 ms in seven runs).
  A board of 20 ordinary posts and a hostile post newest (21 posts; the first shape, the 4,000-tag post and its
  Markdown-wrapped form in turn; the times of each were not kept) draws all its cards in 50 to 62 ms in Chromium and 73
  to 138 ms in WebKit, the detection as it is now. The first version's board, 20 ordinary posts and the first shape
  newest (21 posts), drew its first card in 0.10 to 0.13 s and all its cards in 0.10 to 0.14 s in three runs in
  Chromium. A click on Show Rendered of such a post then holds that one tab (measured on the first version; the click's
  code has not changed since): 3.3 s, 85 s and 20 s in Chromium and a crash for the fourth, 0.66, 4.6, 0.13 and 1.4 s in
  WebKit. A board switched from public or append to read draws the posts strangers made on it as rendered raw HTML for
  every visitor at the next load of the page, so those posts hold the tab then; switched to private, a visitor who is
  not logged in gets the locked panel (no posts), and only a logged-in viewer's page draws them. Cards drawn before the
  switch keep what they showed until the page reloads.
- Why: the cost is the browser's own HTML parser (DOMParser alone took 13.7 s in Chromium 160 on `<p>`, 4,000
  `<b a=N>` and `<p>a`, one run on 2026-12-13), so a bound before the parse needs a scan of our own that mirrors the
  parser's rules (the design check prototyped one, about 60 lines, which cut 0.36% of 41,466 real HTML files); on a
  board only its owner may post to, a post that holds the tab is the owner's own. Chromium's rebuild grows about with
  the cube of the open tags (a report to Chromium is drafted, not posted).
- Revisit when: a permission level that lets a visitor who is not logged in post is missing from `openBoard()`'s list
  (`static/js/scripts.js`; today public and append, and a test ties the list to `can()` in `boards.py`), or Chromium
  fixes its parser's rebuild.
- Approved: 2026-12-13, chief's decision C697 (option 1 of the question, not the user's words; undo words: "also show
  source on a Read-only board"), as the user's pick of the same day implies, "Open boards show source (Recommended)":
  "On a public or append board an HTML post shows its source (Show Rendered renders it on a click) and Markdown shows
  raw HTML as text; private and read boards unchanged."

### On a private or read board, raw HTML a logged-in poster writes can hold a WebKit tab past the right-to-left rule
- Kind: known limitation.
- What the operator sees: on a private or read board (only logged-in people post there), a Markdown or HTML post whose
  own markup sets a direction, or that puts long text beside an inline element holding one right-to-left letter,
  holds that board's tabs in WebKit while it draws, on every load. In Playwright's WebKit 27.2, the post alone on a
  private board, from navigation until laid out (2026-12-15, medians of three, one run when over 10 s; 390 px wide,
  1280 px in brackets): `**a**`, a blank line, then `<p dir="rtl">` and 8,000 characters of `1` and `!` alternating
  took 2.0 s (1.1 s) and 16,000 of them 30 s (13 s); `**a**`, a blank line, a line holding only `<br>`, then
  `<span>ب</span>` and 8,000 such characters on the next line 2.4 s (2.2 s), and 16,000 35 s (13 s). Chromium 160 drew
  each in 0.05 to 0.12 s. None takes the class, so each draws as before the rule. The right-to-left rule (the entry below) counts a post's text,
  and the text a raw `<br>` leaves outside every block, but not what a poster's own markup does; on a public or append
  board raw HTML is shown as source or as text, so a stranger's post does not do this. A board switched from public or
  append to read renders the strangers' raw HTML already on it at its next load (delete such a post to clear it).
- Why: the same class as the entry above (on a board only logged-in people post to, a post that holds the tab is a
  poster's own); counting more of a poster's markup met the next shape each time it was tried.
- Revisit when: a board where strangers post renders raw HTML, or a real post meets it.
- Approved: 2026-12-15, chief's decision (C789), option "Known limitation (Recommended)"; undo words: "count raw HTML's
  inline nodes and direction-setting markup too".

### WebKit's line breaking of mixed-direction text
- Kind: deferred.
- What the operator sees: WebKit lays out text that runs in both directions in time that grows about with the cube of
  its length, or faster (reported upstream as WebKit bug 336117; real Safari was not checked), so a long post of such
  text holds every WebKit visitor's tab, on any board anyone may post to. In Playwright's WebKit 27.2, the post alone
  on a board, from navigation until laid out (2026-12-14 and 15, medians of up to three, a run over 3 s not repeated;
  390 px wide, then 1280 px in brackets): `a` and `ب` alternating took 5.7 s at 4,000 characters (1.2 s), 44 s at
  8,000 (17.4 s) and was not drawn in 45 s at the longest text post, `TEXT_POST_MAX` (64 KiB of UTF-8), 43,690
  characters of it (not drawn either): doubling from 4,000 to 8,000 characters took 7.7 times as long at 390 px and 14
  times at 1280 px (the cube would be 8). Chromium 160 draws the same text in 0.5 s.
  The workaround is a class, `break-anywhere` (`line-break: anywhere`), that makes a text post wrap after any
  character, mid-word: the next entry says what the reader sees. `buildTextElement` sets it, on every board, on the parts
  of a text post that hold a character of `RTL_CAPABLE` (the comment above it lists them) when those parts come to more
  than a bound. The exact characters, the two bounds, what is counted and what stays outside are
  stated once, in the comment above `RTL_CAPABLE` in `static/js/scripts.js`; this entry holds what the rule measured
  and why it is shaped so.
  With the rule (the same setup): `a` and `ب` alternating 48 ms at 4,000 characters (50 ms), 68 ms at 8,000 (80 ms)
  and 0.32 s at 43,690 (0.36 s). Nine other pairs (an Arabic letter and an Arabic-Indic digit, `1` and `ب`, `a` and an
  RLM, `ب` and an LRM, `a` with an RLO run, Braille and `ب`, `a` and an Adlam letter, `a` and a Samaritan letter, `a`
  and a Hebrew alef) took 0.6 to 7.5 s at 4,000 characters without it (0.3 to 1.5 s), 41 to 48 ms with it (44 to 49
  ms), and 79 to 328 ms at their 64 KiB lengths (91 to 335 ms). Spaced words of 2, 10 and 50 such letters to 64 KiB
  took 4.6, 8.7 and 15.2 s without it (10.2, 17.1 and 22.5 s) and 0.33 to 0.35 s with it (0.31 to 0.36 s). `ب` and a
  space once, then `1!` repeated, the slowest shape measured that takes the class: 3.9 s at 8,000 characters (0.9 s),
  then 45 ms (55 ms), and not drawn in 45 s at 65,530 characters, then 0.67 s (0.69 s). Markdown
  of 4,000 such letters (a paragraph, a heading, a list item, a code block) 5.7 to 9.7 s (1.1 to 3.8 s), then 38 to 53
  ms (about 50 ms), and of 43,500 to 43,600 letters (paragraph, table cell, heading in 12 nested quotes) 0.32 to 0.41
  s (0.33 to 0.34 s); a heading of 1,000 in 12 nested quotes 3.4 s (0.1 s), then 44 ms (about 50 ms); a table
  cell of 4,000 0.19 s (0.17 s), scrolling sideways, then 54 ms (49 ms), wrapped. The shapes tried just
  under a bound took 0.05 to 0.31 s without the class (0.05 to 0.16 s; they are named beside the bounds in `scripts.js`).
  Chromium 160 draws nothing slower with the rule (every shape above at both widths, three runs: within 40 ms of the
  same post without it). Its 64 KiB shapes took 0.4 to 0.6 s with the rule and without it, but for `ب`, a space and
  `1!` (0.87 to 0.92 s on both: the class changes nothing there) and a Markdown table cell of 43,500 such letters (2.1
  s without the rule, 0.47 to 0.49 s with it, at both widths).
  Measured unchanged by the rule, in line boxes, in both engines at both widths (2026-12-14): sample English, short
  Arabic, Hebrew and mixed texts, Chinese, a URL, a path, base64, code and README.md. In WebKit a word split at a
  mid-word break is shaped as two, the letter before the break in its final form and the one after it in its initial
  form (seen in one Arabic word, Playwright's WebKit 27.2 and Chromium 160, 2026-12-14; Chromium keeps the forms the
  whole word has).
- Why: the fault is WebKit's line breaking (https://bugs.webkit.org/show_bug.cgi?id=336117), and the proper fix is
  WebKit's. `line-break: anywhere` is the only CSS we tried that both wraps a long word and is fast (`overflow-wrap: normal` is
  fast but leaves a long word unwrapped, and `word-break: break-all` was as slow as without it; tried 2026-12-13, the times were not kept).
  No rule we could state tells the slow texts from the fast ones: `1` and `ب` alternating took 6.8 s at 4,000
  characters at 390 px, and at 1280 px, without the class, 64 KiB of `a`, `٣`, `!` and `٣` drew in 0.05 s where `a`,
  `٣`, `-` and `٣` took 1.1 s. So a post is counted by its size. A plain post is counted whole, not by its lines: in
  one `<pre>`, a line of `1` and a Samaritan letter alternating (0.3 s alone) above a line of 60,800 Latin letters
  with no space took 10 s at 390 px without the rule (4.6 s at 1280 px), and a count per line gives that shape no
  class (the sum over its right-to-left lines is 1,600, not over the bound; the Latin line alone was not timed, and why
  the two together are slow is not known); with the whole post counted that shape took 61 ms (0.34 s). Four such lines
  of 370 beside 60,000 unspaced Latin letters took 0.54 s without the rule (0.60 s) and 58 ms with it (0.34 s).
  One workaround, in these places: `RTL_CAPABLE` and the two bounds in `static/js/scripts.js` above
  `isHTML` (not in `render.js`: the comment above `RTL_CAPABLE` says why), the lines of `buildTextElement` that set
  the class, `.break-anywhere` in `static/css/style.css`, and, for what WebKit sizes wrongly in the same way (reported
  as WebKit bug 336291), `max-width: 100%` on the download button and on a plugin button. A file post's name is stored
  at most 255 bytes of UTF-8 since the file name cap (at most 170 characters of alternating letters). WebKit sized the
  download button by such a name as if it could not break: a name posted as 85 pairs of `a` and `ب` and `.bin`, which
  the cap cut to 167 such letters and `.bin`, ran 1,665 px wide (1,738 for `1` and `ب`), in a card whose content is
  324 px wide at 390 px and 803 at 1280 px, and the card scrolled sideways; a plugin button's label of 200 characters
  (the options plugin's cap, `OPTION_CHARS_MAX`) ran 1,784 px, in a card 361 px wide with 324 px of content at 390 px.
  Both buttons are held to the card and wrap there: the name's button 324 px wide at 390 px and 803 at 1280, the
  label's 324 and 803. Seven sample names (Arabic and Hebrew with underscores, mixed with hyphens, Arabic and English
  with spaces, English with underscores, short Arabic) and ten sample labels (short and long English, long Arabic and
  Hebrew, a URL, Chinese, one with a single Arabic letter and a word of 150 letters) took the same size and line boxes
  as before, in both engines at both widths (2026-12-15). Chromium sized the hostile ones to the card on main already.
  The name line above a text post already wrapped such a name (`word-break: break-all`).
- Revisit when: WebKit fixes its line breaking (bug 336117) and the fix ships: take the rule out (the
  bounds and the lines of `buildTextElement` that set the class in `static/js/scripts.js`, `.break-anywhere` in
  `static/css/style.css`, and the tests that pin them; `RTL_CAPABLE` stays, for `dir`), and draw the shapes above again, in
  WebKit and Safari. The buttons' width changes nothing else and can stay.

### A text post that holds that much right-to-left text wraps mid-word
- Kind: known limitation.
- What the operator sees: a text post that holds that much right-to-left text (the characters and the bounds: the
  comment above `RTL_CAPABLE` in `static/js/scripts.js`) wraps after any character, mid-word, in Chromium and WebKit
  (Firefox not measured), where it wrapped at spaces before: long Arabic and Hebrew prose, a Markdown paragraph,
  heading, list item or code block of such text, and a Markdown table cell of such text, which wraps instead of
  scrolling sideways. Copy gives the text as it was posted. Short texts, English, Chinese, a URL, a path, base64 and
  code that hold none of those characters are unchanged.
  A plain post is counted whole, so one such character is enough: a plain post longer than `MIXED_MAX_PLAIN` (1,600
  UTF-16 code units) that holds a single one wraps mid-word from end to end, where it wrapped at spaces before. Such
  posts: a chat pasted as plain text with a kaomoji such as `(๑•̀ㅂ•́)و✧` (its `و` is an Arabic letter), a code paste
  or a plain-text report that quotes one Arabic or Hebrew letter. English words split, and Chinese or Japanese
  punctuation may start a line (`line-break: anywhere` sets aside the rules that keep it off a line's start; not
  measured).
  On a private or read board, a Markdown post whose raw HTML leaves text holding one outside every block (a `<br>`,
  then a line of it with no blank line before) is counted whole too: an English note of 3,043 characters with one
  Arabic line of 13 after a `<br>` takes the class on all of it (measured 2026-12-15: 186 line boxes became
  192); with that line as its own paragraph, only the paragraph is counted, and the note is unchanged.
  On a live board of 569 posts, most of them Chinese, no post took the class (2026-12-15).
- Why: wrapping after any character is what makes such text fast in WebKit, and no other CSS we tried both wraps the
  text and is fast (the entry above holds the measured times and the places of the workaround). The plain post is
  counted whole because the narrower counts leave slow shapes: counted line by line, a mixed line beside a long unspaced
  Latin line in one `<pre>` gets no class and held WebKit 10 s (the entry above); counted whole only when one
  right-to-left line passes 200 characters, its worst shape found took 1.3 times what `a` and `ب` alternating take at
  the longest text post with the class at 390 px, and 2 to 3 times at 1280 px, and the 200 rests on a WebKit behaviour
  nobody has explained.
- Revisit when: WebKit's fix ships (the wrap goes with the rule), or a reader says the wrapped text reads badly.
- Approved: 2026-12-14, the user's pick of the option "Every board (Recommended)", in the question that showed the
  mid-word wrap ("wraps after any character, mid-word ("tha|nks"), still legible"); the option's text: "One rule; it
  also covers an accidental paste on a private board. Costs nothing unless a post holds that much right-to-left text."
  The plain post's one-character case: 2026-12-15, the user's pick of the option "Whole post, as built (Recommended)",
  in the question that named it (any plain post over 1,600 characters holding even one right-to-left character wraps
  mid-word; its example a long Chinese chat pasted with a kaomoji that holds one Arabic letter) and said it goes past
  the pick of 2026-12-14; the option's text: "No measured hole and the simplest rule. Those long posts wrap mid-word,
  written down as a known limitation. Nothing more to build; the deploy follows." The Markdown case after a `<br>`:
  chief's decision C840, 2026-12-15, which widens that pick (its question did not name this case); undo words: "count
  the text a raw <br> leaves outside every block as a part of its own".

### Open on a text file of mixed-direction letters can hold the tab of the visitor who opened it, in WebKit
- Kind: known limitation.
- What the operator sees: a text file post (a log, or a paste over 64 KiB) of letters alternating between a
  left-to-right and a right-to-left script, opened with Open (the browser's own plain-text page), holds that tab in
  WebKit while it lays the page out. In Playwright's WebKit 27.2, from navigation until the page was laid out
  (2026-12-15, medians of three, one run when over 10 s; 390 px wide, 1280 px in brackets): `a` and `ب` alternating
  took 2.1 s at 4,000 characters (0.66 s), 16 s at 8,000 (5.0 s), and was not drawn in 45 s at 43,690 (64 KiB),
  at either width. Chromium 160 drew them in 0.1 to 1.1 s. The board's own card of such a post is covered by the
  right-to-left rule; only the visitor who opens the file waits, as with Show Rendered on an HTML post.
- Why: the browser draws its own plain-text page, which wpaste's style can't reach; covering it means the text viewer
  serving a page of its own, with the rule, under its own policy.
- Revisit when: a real file meets it, or WebKit's fix (bug 336117) ships.
- Approved: 2026-12-15, chief's decision (C790), option "Known limitation (Recommended)"; undo words: "have the text
  viewer serve its own page with the rule".

### A 64 KiB post of two scripts' letters alternating takes WebKit up to about 2 s at desktop width
- Kind: known limitation.
- What the operator sees: in WebKit at 1280 px, a 64 KiB text post of Latin letters alternating with Devanagari,
  Bengali or Thai letters, or with an Arabic-Indic digit, takes about a second to draw, on every board. In Playwright's
  WebKit 27.2, the post alone on a board, from navigation until laid out (2026-12-15, medians of three, host load
  average 5 to 21): `a` alternating with `क` 0.69 s, with `ক` 1.0 s, with `ก` 0.62 s, with `٣` 1.1 s, the slowest
  single runs 2.6 s and 2.2 s; at 390 px 0.09 to 0.11 s; Chromium 160 0.1 to 0.4 s. None takes the class (none holds a right-to-left
  letter), so each draws as before the right-to-left rule; with one `ب` added the rule takes the post
  and `a` with `٣` drew in 0.38 s.
- Why: it is WebKit's own line breaking, of the same family as bug 336117, bounded by the 64 KiB text post bound,
  and only deliberate shapes reach it; the class the rule uses does not speed these.
- Revisit when: a real post meets it, or WebKit's fix ships.
- Approved: 2026-12-15, chief's decision (C791), option "Known limitation (Recommended)"; undo words: "run a design
  check on a bound for such layouts".
