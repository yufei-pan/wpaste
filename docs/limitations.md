# Known limitations and deferrals

Deferred entries are planned work; known limitations are approved by the repo's owner. "The owner" is the repo's owner,
and chief is the agent that decides for them. Reviewers read this first and don't raise these again without new
evidence.

### Successful setups and logins are not throttled
- Kind: known limitation.
- What the operator sees: anyone may make boards, as many and as fast as the server answers. One that is empty and that
  nobody uses goes by itself after `EMPTY_BOARD_LIFE` (31 days), its folder with it; its lines in the registry's file
  stay (the next entry). Any other stays until its owner or the operator deletes it. One that is never used costs its
  row in the registry and its entry in `boards/.used` until then: 400 of them took no thread, memory or CPU that could
  be measured, but for the sweep's look at them once a minute, 1.5 ms for all 400 (2026-12-27). Boards in use cost
  more: 400 of them, loaded, took 400 threads and two thirds to four fifths of a CPU core (an eighth once idle for ten
  minutes), and the slowest of 20 page loads took 50 to 470 ms, against 5 to 10 without them (2026-12-25, in a
  container on a busy host). With that many boards in use, every page of every board is slower, and with thousands the
  server reaches what its service may start (systemd's `TasksMax`) or hold in memory, and then answers slowly or not at
  all. A restart doesn't help while they are there. What the operator does: stop the service, `admin list`, `admin
  remove-board` for each board that isn't theirs, start. What logins leave behind: the next entry.
- Why: a successful setup or login needs a code that matches a secret the client holds, so it is no guess, and anyone
  may make a board by design. A limit per address needs a measured number and is only as good as the client address:
  with `TRUSTED_PROXY_HOPS` wrong, every visitor counts as one, and it would stop the owner too. The fix, if needed: a
  cap on the number of boards, no new boards from strangers, or a throttle per address, sized from real use.
- Revisit when: boards that nobody knows show up in `admin list`.
- Approved: 2026-11-19, the owner picked "Known limitation (Recommended)". Put right 2026-12-24 (what a flood does to
  the pages), when the owner chose "Leave it", with the words "warn me if people seem to be exploiting it. so far all
  good".
  Put right 2026-12-27 (empty boards go), when the owner chose "Empty and unused, 31 days (Recommended)".

### The board registry's file only grows
- Kind: deferred.
- What the operator sees: each setup, login, logout and change of settings adds a line of about 0.3 KB to the registry
  (`boards.nsv`), and the server never writes the file anew. Normal use takes years to make it large. After a flood of
  logins or setups, a tool that reads it whole may refuse it: the `wpaste` command, which reads a board's secret from
  this file on the server's host, reads at most 16 MiB, some 50,000 logins. To make it small again, stop the service,
  keep a copy of the file, and in the folder that holds it run, with the Python the server runs with:

      python -c "import TSVZ; TSVZ.TSVZed('boards.nsv', verbose=False).rewrite(force=True)"

  That leaves one line for each board (tried with TSVZ 5.21 and 5.29, 2026-12-26).
- Why: TSVZ writes a file anew over the old one, and a crash in the middle of that could cost a board its secret, which
  nothing brings back. The fix belongs in TSVZ: a rewrite that can lose no line is planned for its 5.31, and the server
  will then make the registry small by it, as it does the boards' indexes.
- Revisit when: TSVZ 5.31 is out. If it comes without that rewrite, or the file passes a few MB first (a flood of logins
  or setups), we will have the server make it small at its start instead, on a copy that then takes its place.

### The curl view shows the flags of England, Scotland and Wales with `_`
- Kind: known limitation.
- What the operator sees: in the plain-text view a terminal gets, a text post or a file name holding one of these three
  flags shows the black flag and then a `_` for each of its invisible characters: "Come on 🏴______!" for the England
  flag. The page and `/text/<id>` show and send the text as it was posted.
- Why: these three are the only emoji built from tag characters (U+E0020-E007F), which are invisible and are the known
  way to hide ASCII text inside a line. Keeping them would let an anonymous post on the public board carry text that a
  person at a terminal cannot see. Keeping them only inside a flag would make the rule depend on the characters around
  each one, where the rule, and its copy in the `wpaste` command, looks at one character at a time.
- Revisit when: the owner posts one of these flags and minds how it shows.
- Approved: 2026-11-19, the owner picked "Known limitation (Recommended)".

### A plugin that hangs (a hook or its import) holds a server thread
- Kind: known limitation.
- What the operator sees: a plugin function that never returns (a network call with no timeout, say) holds the thread
  that called it, one of the server's 128 (`gunicorn.conf.py`). Once all are held, the whole site stops answering until
  a restart. How soon depends on the function:
  - `buttons` or `can_preview`, asked while a board's list is built: that list is never finished, and every request for
    it (that board, that kind of viewer) waits for it and holds a thread too. An open page gives up on the whole list
    after 30 s and asks again at once; with more than 12 posts drawn, or none (as in a tab opened after the hang), it
    first asks for the newest ones too, given up after 4 s. So each open tab of the board takes two more threads a
    minute, or three and a half where it asks for both (counted in Chromium with 3 and 16 posts, 2026-12-26), and one
    tab stops the whole site in half an hour to an hour (from the code, not timed). `wpaste-lists`, the one background
    thread that rebuilds lists after a change, stops at that list too, so no board's list is rebuilt in the background
    any more: each list is then built by the first request that asks for it.
  - A plugin's own page or action: one thread for each request that runs it.
  - The import: one that hangs holds one thread, and no plugin is reloaded until a restart. The site goes on with the
    plugins already loaded (none, at the first load after a start) and logs nothing. One request never gets an answer:
    the first that needs the plugins after a start or a plugin change. That is a poll or a list, or a plugin's page,
    file or action (the button says after 30 s that no answer came). After a whole list or a plain poll the live dot
    reads "offline" until the next poll answers; after a poll that the server holds it stays "live". Where it is the
    newest posts, which a page asks for first, the page gives them up after 4 s without a word and asks for the whole
    list, which answers: a page just opened reads "connecting" for those 4 s.

  To take the plugin out, run `admin plugins disable NAME` or remove its folder; then restart.
- Why: plugins are trusted code like the core, where a hang does the same, and Python cannot stop a stuck thread. The
  README tells plugin writers on which threads their functions and their import run, and that they must not block.
- Revisit when: a plugin needs slow or network work, or a plugin's import has hung (the fix: load plugins in a thread of
  their own with a time limit, a stuck load abandoned).
- Approved: 2026-12-07, the user: "Accept it (Recommended)" (a hook). Widened to an import 2026-12-08 by chief's
  decision C580 (option 1 of Q-P5; the user may reverse it: "load plugins with a time limit"). Corrected 2026-12-13 by
  chief's decision C682 (the kept lists: a hung hook holds a list's build; undo words: "give a plugin's hooks a time
  limit"). The page-load clause (a browser's page load may start the load and then draws nothing until reloaded)
  accepted 2026-12-13 by chief's decision C685 (undo words: "revert the page-load plugin load"). Corrected 2026-12-15 by
  chief's decision C870 (held polls: 32 threads, up to 24 held for at most 25 s each; the live dot of a tab that holds
  its polls); undo words: "leave the plugin-hang entry's facts as approved".
  The words of an action's toast put right 2026-12-25.
  Corrected 2026-12-26 by chief's decision (C1492): accepted as described above.
  The page-load clause ended 2026-12-26: a page load no longer loads plugins.
  Corrected 2026-12-26 (the threads an open tab takes).

### While somebody means to disturb the site, a long upload or download of a visitor who is logged in to no board can be cut
- Kind: known limitation.
- What the operator sees: when all 96 places for uploads and downloads are taken, one transfer is ended for each new
  one, first those of visitors who are logged in to no board. So such a visitor's upload, on the public board too, can
  fail and must be sent again, and a download can stop part way. A browser that is logged in to one of the operator's
  boards is spared on every board, the public one too, and an agent that sends a board's code is spared on that board.
  Both hold only while the oldest board they are logged in to is older than the others'.
- Why: a visitor who is logged in to no board can't be told from a stranger. Log in to a board before anything big.
- Revisit when: it happens without anybody meaning harm.
- Approved: 2026-12-25, chief's decision (C1354), option "Known limitation (Recommended)"; undo words: "give visitors
  without a login a share of their own during a flood".

### A connection that breaks as a post is sent can leave the post there twice
- Kind: known limitation.
- What the operator sees: the same post twice, and "Sent". The page sends a post once, but Chromium and Firefox send it
  again by themselves when a connection they had kept open breaks before the answer has come; when the first one had
  arrived whole, both are stored (Chromium 160 and Firefox 162, with a relay that breaks connections, 2026-12-25).
- Why: rare, nothing is lost, and Delete takes the second one away. To know the second one the server would need a
  number the page gives each sending, which changes what a POST means.
- Revisit when: a double is seen in real use.
- Approved: 2026-12-25, chief's decision (C1398), option "Known limitation (Recommended)".

### A stranger can take every held-poll slot, and every open board then polls every 5 s
- Kind: known limitation.
- What the operator sees: with `gunicorn.conf.py`'s 128 threads the server holds at most 24 polls at once, and anyone
  who may read a board (on the public default board, anyone) can take all 24 with a few requests and keep them.
  Meanwhile every visible tab on every board of that server, private boards too, polls every 5 s as before held polls,
  so a post shows up to 5 s late. Nothing stops: every other request has threads of its own. With all 24 held, plain
  polls answered in a median of 0.38 ms (2026-12-15, a real gunicorn). A tab hidden or closed during a hold keeps its
  slot too, for at most 25 s.
- Why: the worst case is the polling every board had before held polls; a fix adds parts (a share of the slots kept for
  logged-in viewers, or a cap per client address, which needs `TRUSTED_PROXY_HOPS` right on every install).
- Revisit when: it is seen, or a board's owner needs held polls while someone floods the slots.
- Approved: 2026-12-15, chief's decision (C868), option "Known limitation (Recommended)"; undo words: "keep part of the
  held-poll slots for logged-in viewers".

### Where anyone may post, the count of a reaction is not a count of people
- Kind: known limitation.
- What the operator sees: on a Public or Append board with reactions on, one person can give a post the same emoji again
  and again: a script makes up a new id for each, and a browser whose data is cleared gets a new one. A post takes 100
  reactions in all; one that is full takes no more. The owner can't take off a single reaction, only delete the post or
  turn reactions off (Settings), which hides them all.
- Why: such a board has no accounts, so there is nothing better to count by than what each browser made up for itself. A
  reaction can be taken back only by who gave it, and none can be made to pass for somebody else's.
- Revisit when: somebody does it on a real board. Then reactions could be for those logged in to the board alone.
- Approved: 2026-12-26, chief's decision (C1570), option "Write both down as known limitations (Recommended)" (undo words:
  "reactions only for people logged in to the board").

### On a Read-only board an HTML or SVG file opens as a page for everybody who reads it
- Kind: known limitation.
- What the operator sees: where strangers may post (Public, Append) such a file downloads. On a Read-only board Open shows
  it as a page to every visitor, and so does its address for one that was sent as a file. Anyone may make a board and
  set it to Read-only, so a page that a stranger wrote can stand at the site's own address. It runs no script and sends
  no form, but it can look like any page and link to any site. The operator takes it away with its board: stop the
  service, `admin remove-board`, start. A board that strangers posted to and that its owner then sets to Read-only shows
  what they left as it shows everything else: its HTML files open, and the pictures its texts name load.
- Why: a Read-only board is how an owner shows a report to people who have no code. With the fix, HTML that opens only for
  somebody logged in to that board, all of them would get a download instead.
- Revisit when: somebody uses such a page to deceive a visitor.
- Approved: 2026-12-27, the owner picked "Leave it (Recommended)".

### A flood of requests slows every board for as long as it lasts
- Kind: known limitation.
- What the operator sees: while somebody floods a large board with requests, a new post shows seconds late on every open
  page of every board, and a page's dot says "offline" now and then. The site is quick again 4 to 11 s after they stop.
  On boards of 19,000 files and of 35 MB of texts, another page's poll took 1 to 4 s, 6.6 at worst (2026-12-25, a busy
  host).
- Why: one small server can always be slowed by somebody who means to. A limit on how many requests may wait would mean
  answering some with an old list, even the one who has just posted.
- Revisit when: it is seen.
- Approved: 2026-12-25, chief's decision (C1408), option "Known limitation (Recommended)".

### Over plain HTTP, six windows that show a board leave no connection for anything else, for up to 25 s
- Kind: known limitation.
- What the operator sees: a browser opens at most six HTTP/1.1 connections to one site, and a board's tab holds one of
  them for up to 25 s while it is in view (a tab behind another holds none). So with six windows of one browser each
  showing a board over plain HTTP, whatever comes next waits for a hold to end: a seventh window's page, and a send, a
  delete or a picture in any of the six (these by the code, not tried). A seventh page, opened 7 s after the six, took
  17.9 s in Chromium 160 and 17.6 s in Playwright's WebKit 27.2 (2026-12-15). Over HTTP/2 or 3 the requests share one
  connection and it does not arise.
- Why: the six-connection limit is the browser's; the fix (hold polls only when the page came over HTTP/2 or 3, read
  from the page's own navigation timing) adds a part, untested in Safari, and takes the instant updates from every board
  on plain HTTP, for a setup that few run with six windows.
- Revisit when: someone reports it.
- Approved: 2026-12-15, chief's decision (C869), option "Known limitation (Recommended)"; undo words: "hold polls only
  when the page came over HTTP/2 or 3".
  Corrected 2026-12-26 by chief's decision (C1492): accepted as described above.

### Over plain HTTP, an EPUB book's obfuscated fonts give way to the browser's
- Kind: known limitation.
- What the operator sees: on a board reached over plain HTTP at an address other than localhost, a book whose fonts are
  obfuscated (META-INF/encryption.xml naming the IDPF algorithm) shows its text in the browser's own fonts; over HTTPS,
  or on localhost, in the book's. A text that needs its own font (a script the device has no font for) reads badly
  there.
- Why: foliate-js undoes the obfuscation with a SHA-1 from the browser's Web Crypto, which a page served over plain HTTP
  off localhost doesn't have; the reader gives it a key of zeros, which leaves the font scrambled, so the book still
  opens. The font itself would take a SHA-1 of our own, about 20 lines.
- Revisit when: an operator serving the board over plain HTTP reports it.
- Approved: 2026-12-25, chief's decision (C1353), option "Known limitation (Recommended)"; it takes the place of the
  entry approved as C597; undo words: "unscramble such fonts with our own code".

### An EPUB book's SVG picture, opened in a tab of its own, can contact a site it names
- Kind: known limitation.
- What the operator sees: when someone copies the address of a book's SVG picture and pastes it into a tab, it opens as
  a page of no site, with no login; like any page a link of the book opens, it can run its own script and ask the sites
  it names for anything, and so tell them the reader's IP address. (An SVG page of a book goes by the same kind of
  address, which the reader offers no way to copy unless the book also shows it as a picture.) In the reader a book asks
  nothing of any site until a link in it is followed (2026-12-25, Chromium 160, WebKit 27.2 and Firefox 162; Safari
  itself unchecked).
- Why: an `<img>` can only show an SVG picture from a file that also runs as a page when opened by its address, and a
  rule written into the file against that doesn't hold in every browser.
- Revisit when: books from strangers are read on a board.
- Approved: 2026-12-08, the user: "Known limitation (Recommended)". Corrected 2026-12-09, the user: "Correct the entry
  (Recommended)". Cut down to this on 2026-12-24 by the user's pick on frames and hint links, "Take them out
  (Recommended)": what is left, a file of the book in a tab of its own reaching a site, was part of what they approved.

### A fixed-layout EPUB book with a chapter file missing shows a blank page, or passes over it
- Kind: known limitation.
- What the operator sees: in a fixed-layout book whose reading order names a chapter file that the zip doesn't hold, or
  an empty one, that page is blank, or passed over with no word. (A damaged chapter file shows the line that this part
  of the book is damaged, and so does any of these in a reflowable book.)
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

### Safari may delete the EPUB reader's saved places, and forget a visitor's name, boards and which reactions are theirs
- Kind: known limitation.
- What the operator sees: a book may open at its start again, and the board's theme choice be gone. On a board with
  names the field "Your name" is empty again, and on one with reactions those a visitor gave are no longer shown as
  theirs and can't be taken back. The list of boards they have opened is empty: a board whose name was made up at random
  and kept nowhere else can't be found again, and once it is empty it goes by itself. Safari deletes what a site's
  scripts stored after 30 days of use (days on which Safari is used) with no click, tap or key press on the site or
  another of its registrable domain; scrolling doesn't count. A web app added to the Home Screen is exempt for its own
  site.
- Why: the place is kept in the browser only, by the owner's pick ("Yes, per browser (Recommended)", 2026-12-07); this
  is WebKit's tracking prevention. Keeping it on the server would reverse that pick. The 30 days are read in WebKit's
  source (`shouldRemoveAllButCookiesFor` in `ResourceLoadStatisticsStore.cpp`, branches safari-7625 and safari-7626,
  which Safari 27.3 comes from; 2026-12-26), not timed in Safari. webkit.org/tracking-prevention still says 7, which the
  source keeps for a site reached from a tracker by a link that carries tracking data.
- Revisit when: the owner loses a place to it, or a Safari has WebKit's change e5f3353 (2026-12-10): while Safari takes
  tracking data out of links, it ends this deletion for every site but a tracker and one reached from a tracker by a
  link with tracking data. Then the entry can go.
- Approved: 2026-12-08, chief's decision (C600), option "Known limitation (Recommended)". Widened to the name and the
  reactions 2026-12-26 by chief's decision (C1570; undo words: "reactions only for people logged in to the board"), and
  to the list of boards 2026-12-27 by chief's decision (C1694, option "Known limitation (Recommended)"; undo words: "keep
  the list in the login cookie as well").

### A link in an EPUB book to a file its spine doesn't list does nothing
- Kind: known limitation.
- What the operator sees: a tap or click on a link in a book does nothing, with no message, when it leads to a file of
  the book that its spine (its reading order) doesn't list, such as a picture, a PDF or a page left out, or to a `tel:`
  or `sms:` address. Links to the book's pages (one the spine marks `linear="no"` too), to a place in a page, and to web
  and mail addresses work.
- Why: such links are rare, and the book's own error: EPUB 3.3 ("The spine element") requires that every document of the
  book a link leads to is listed in the spine. Opening one needs an address made outside foliate-js's hooked path, where
  the reader gives each file its type (`onBookFile`).
- Revisit when: a real book needs it.
- Approved: 2026-12-08, chief's decision (C601), option "Known limitation (Recommended)".

### A link in an EPUB book that the browser opens itself goes to its own address
- Kind: known limitation.
- What the operator sees: a tap or click on a book's link works as the entry above says; but a middle click, or the
  menu's Open in New Tab, opens the link's own address, read against the reader's page. So a link to another page of the
  book opens a Not Found page of the board, one to a place in the same page opens the reader again, a root-relative one
  opens that path of the board's site with the reader's login (such as `/messages`, the public board's list), and one to
  another site opens that site. Each is a GET, which changes no post or setting beyond what any visit to the board does.
- Why: a chapter has no address of its own to open in a tab: it lives in the reader's frame. A middle click could be
  turned into a page turn in the reader, but the menu's Open in New Tab can't be caught, and the turn would be a second
  path for a rare way to open a link.
- Revisit when: the owner wants a chapter in a tab of its own.
- Approved: 2026-12-09, chief's decision (C636), option "Known limitation (Recommended)".

### A frame in an EPUB book's page doesn't show
- Kind: known limitation.
- What the operator sees: where a book's page holds a frame (`<iframe>`, `<frame>`) of another file of the book, of a
  page written into it (`srcdoc`) or of another site, nothing shows in its place.
- Why: the reader takes every frame out of a chapter, because a frame reaches the site it names even when the policy
  refuses it, one written into a page has the reader's own address, and Firefox for iPhone downloads a framed file of
  the book instead of showing it (mozilla-mobile/firefox-ios#37137, open on 2026-12-26). Of 283 public books only 8
  frame anything, all of them tests of the W3C's (2026-12-24).
- Revisit when: a real book shows one.
- Approved: 2026-12-24, the user: "Take them out (Recommended)".

### A picture an EPUB book offers in several files shows the one its `src` names
- Kind: known limitation.
- What the operator sees: where a book offers one picture in several files (`srcset`, `<picture>`), the reader shows the
  one that the `<img>`'s `src` names, which on a dense screen can be less sharp than in another reader. Where the book's
  styles set no size, it is drawn at that file's own, whatever `sizes` asks for, so it can be smaller or larger than
  elsewhere. A picture with no `src` (invalid HTML) shows only its `alt` text, when it has one.
- Why: the browser would pick the file, or size it, after foliate-js has counted a chapter's pages, and then chapters
  lose their last pages, pages flicker and swipes are undone. So the reader takes `srcset`, `sizes` and `loading` out of
  each chapter (`stripBookControls`). None of 254 public books (IDPF's samples, the W3C's tests) holds any of them or a
  `<picture>`; pages converted from the web do.
- Revisit when: a real book looks blurred.
- Approved: 2026-12-22, chief's decision (C1016; undo words: "the book reader must keep the several picture sizes").

### A text file that doesn't say its encoding can open in the wrong letters
- Kind: known limitation.
- What the operator sees: Open on a text file that is neither UTF-8 nor UTF-16 with a byte-order mark shows the letters
  of the encoding the browser picks. The ASCII in it shows right, but for a letter right after one past ASCII, which a
  wrong guess can swallow. Download gives the bytes as they are.
  - Chromium and Firefox guess from the text. On real sentences (Chromium 160 and Firefox 162, 2026-12-24) they were
    right on Chinese (GBK, Big5), Japanese (Shift JIS, EUC-JP), Korean, Russian, Greek, Polish and Windows-1252 texts,
    and wrong on German in the DOS code page 850 and on Vietnamese; Chromium also on Czech in ISO-8859-2 and a short
    Thai one.
  - WebKit takes the device's own default (its guessing is off). By its source (2026-12-25) that goes by the first
    language on an iPhone (simplified Chinese: GBK; traditional Chinese: Big5; Japanese: Shift JIS; Korean: EUC-KR;
    Russian: Windows-1251; any other: Windows-1252) and by the region on a Mac. So a GBK log opens right on an iPhone
    set to simplified Chinese. Safari itself is untried; Playwright's WebKit 27.2 takes Windows-1252, and showed only
    such texts right.

  The first 8 KiB decide for the whole file. So some files show wrong letters in every browser: one that is plain ASCII
  there and holds another encoding's letters further on (each shows as �); a short text in another encoding that passes
  for broken UTF-8 (10 of 199,949 runs of 3 to 10 Chinese, Japanese or Korean letters); and a UTF-8 text with a broken
  byte there and at most four intact non-ASCII characters for each broken one (the dashes and ticks of an English log,
  say).

  Some texts get no Open, only Download: UTF-16 without a mark, or broken after it; and one that is in another encoding,
  or in broken UTF-8 with few characters past ASCII, and holds a control byte there that usually means a binary file (a
  terminal capture's bell or backspace is one). A binary file with no such byte there gets Open and shows garbage: 29 of
  some 127,000 on one host, 28 of them under 100 bytes, fuzzers' test inputs left out. (A file named `.html` or `.htm`
  on a private or Read-only board opens as a page, not here.)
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
  system whose file names are Latin-1, say, and a file named `caf\xe9.md`) gets
  `400 {"success": false, "error": "nothing to post"}`, and nothing of that POST is stored, neither its other files nor
  its message. Browsers send file names in UTF-8 (the HTML standard has them do so), so the page never meets it.
- Why: Werkzeug's multipart decoder, which reads the form, decodes each part's headers as strict UTF-8 (3.1.9, and its
  main branch on 2026-12-26), and after that error nothing of the form is kept (`PostForm`), as in Werkzeug's own form
  reader. A workaround would subclass the decoder's private `_parse_headers`, which can change in any release; such
  clients are rare, and the failure is loud, not silent.
- Revisit when: a real client meets it, or Werkzeug changes how it reads a part's headers.
- Approved: 2026-12-13, chief's decision (C720), option "Known limitation (Recommended)"; undo words: "read a part's
  headers as Latin-1 when they are not UTF-8".

### A 64 KiB post of deeply nested lists or quotes takes up to about 3 times as long to draw as a dense table
- Kind: known limitation.
- What the operator sees: a Markdown post of 64 KiB that is all lists nested 49 deep, or all quotes nested 99 deep,
  makes about 64,000 elements, twice as many as a dense table of that size. It took 1.6 to 2.7 times as long to draw as
  the table, 0.6 to 1.4 s against 0.4 to 0.5 (2026-12-12, Chromium 160, Firefox 162 and Playwright's WebKit 27.2, 390 px
  wide), and on a busy host about 3 times (2026-12-25; docs/deps.md, markdown-it). Each such post on a board costs that:
  ten of them took Chromium 4 to 6 s to draw, ten dense tables 2.5 to 4 s, ten small posts 0.05 s. Such lists followed
  by a table whose short rows the renderer fills up (at most 8,000 cells) took 2.6 to 3.7 times as long (2026-12-25, a
  busy host).
- Why: it is the browser's own layout of that many elements, and DOMPurify's walk of them. Both grow in step with the
  elements, which the 64 KiB bound on a text post caps.
- Revisit when: such a post is seen on a board, or Safari shows a long list slowly (real Safari was not measured, only
  Playwright's WebKit).
- Approved: chief's decision C667, 2026-12-12 (option 1 of the question, not the user's words; undo: "bound a post's
  element count").
  Corrected 2026-12-26 by chief's decision (C1492): accepted as described above.

### A post made to be slow can hold a tab for a few seconds
- Kind: known limitation.
- What the operator sees: on a board anyone may post to, a text post of up to 64 KiB made to be slow holds each
  visitor's tab while its card is drawn: mostly up to 5 s in Playwright's WebKit (11 s in the worst run), 5 to 8 s in
  Chromium and usually 3 s in Firefox (2026-12-22, a busy host, 390 px wide). On that busy host the nested lists of the
  entry above took, in the same browser order, 2.5 to 5.5, 1.1 to 2.4 and 1.1 to 2.3 s. One that is slow to read holds
  the tab about half a second and shows its source. Several such posts add up. The board's owner can delete one. If the
  page is too slow for that, do it from a terminal; the first line lists each post with its id, the second removes one
  (README):

      curl <the board's address>
      curl -X POST <the board's address>/delete/<post id>

  On a board that isn't public, add `-H 'X-TOTP: <code>'` to both (`<code>` is a code from the board's authenticator).
- Why: it is the browser's own layout of one long paragraph. Real files rarely come near it: of 22,427 distinct Markdown
  files, the longer ones cut to 64 KiB, three have over 500 elements in a paragraph, at most 784, and show as source,
  and none has a word over 3,701 characters (2026-12-25). Ending it means not rendering strangers' Markdown, or folding
  real posts.
- Revisit when: a real post meets it, such a post is seen on a board, or a new shape takes over three times as long as
  the nested lists in the same run.
- Approved: 2026-12-22, chief's decision (C1012; undo words: "strangers' Markdown shows as source until a click").

### An options block after a code block in a list item may get the wrong buttons
- Kind: known limitation.
- What the operator sees: an options block that the page draws gets no buttons, or an example of the syntax that the
  page draws as code gets some. It happens below one of these code blocks in a list item: one left open, one closed by a
  line outside the item, one with some of its fence lines up to three spaces in and others four or more, or a
  well-formed one that opens on the list mark's own line (`` 1. ```sh ``) and is closed up to three spaces in. In a post
  that the page shows as plain text (a `.txt` file), a line above the block that starts with three or more backticks or
  tildes hides it too, though the reader sees no code block there. The reader still sees every option and can type a
  reply.
- Why: the plugin sees a fence only at a line's start and reads it by that line's indentation, where the page reads one
  in a list item from the item's indent. Reading list items as the page does needs a list parser (content indents, lazy
  continuation lines), more parts than the good it does: an options block put after each of 19,090 real Markdown files
  got the right buttons in all of them (2026-12-24). And the plugin can't know how the page will draw a paste, so it
  reads every text post the same way.
- Revisit when: a real post meets it.
- Approved: 2026-12-13, chief's decision C690 (undo words: "read list items as the page does in the options plugin").
  Corrected 2026-12-26 by chief's decision (C1492): accepted as described above.

### On a private or read board, some raw HTML in a Markdown post shows its source
- Kind: known limitation.
- What the operator sees: the source in place of the picture for an SVG, a video or a player that
  - has no attribute, or holds a backtick, or a second element of its own kind (then only the inner one is drawn);
  - has a blank line or a comment line in it, and either text before it (on its line, or on the line above) or a word
    right before its closing tag;
  - stands in a list, its opening tag filling its line and its other lines not indented under the item.

  If one was left open and a later line starts with its closing tag, it takes in all the text between. Form fields,
  buttons, `<dialog>` and `<template>` show as the text they are. A line that starts with the tag of a block is HTML
  whatever follows, so "`<details>` blocks fold now." at a line's start, without the backticks, folds what comes after
  it. Words in angle brackets whose first is a tag's name (`<a trip>`) are taken for the tag and disappear. An `.svg`
  file shows as a picture. Of 17,139 Markdown files with tags none has such an SVG, one has buttons, and about 20 have
  such a word (2026-12-25).
- Why: to draw them, the tags of a whole post would have to be matched with each other, and then a tag named in a report
  hides what follows it.
- Revisit when: the owner meets one of them in a post of their own.
- Approved: 2026-12-25, chief's decision (C1412), option "Known limitation (Recommended)".

### On a private or read board, raw HTML whose formatting tags the browser rebuilds in every block can hold the tab
- Kind: known limitation.
- What the operator sees: on a private or read board, where only someone logged in posts, an HTML post, or raw HTML in a
  Markdown post, that leaves hundreds of formatting tags open holds or crashes the tab of everyone who opens the board,
  on every load. 7 KB of it took Chromium 160 about 4.5 s and Playwright's WebKit 27.2 about 1 s; 17 KB was not drawn in
  60 s in Chromium and took WebKit 7 to 10 s; 45 KB of tags nested another way crashed Chromium's tab (2026-12-13, on a
  public board, which rendered raw HTML by the same code then).
  On a board anyone may post to, no post does this: nothing parses its raw HTML before a click (HTML shows its source,
  Markdown shows raw HTML as text), and a click on Show Rendered holds, or crashes, only the tab of whoever clicked. But
  a board switched from public or append to read or private renders the strangers' posts already on it, for whoever may
  read it, from the next load of the page: delete such a post to clear it. If the page hangs, do it from a terminal; the
  first line lists each post with its id, the second removes one (`<code>` is a code from the board's authenticator):

      curl -H 'X-TOTP: <code>' <the board's address>
      curl -X POST -H 'X-TOTP: <code>' <the board's address>/delete/<post id>

- Why: on a board only its owner may post to, a post that holds the tab is the owner's own. The cost is the browser's
  own HTML parser, which makes each tag left open anew in every block. A bound ahead of it needs a scan of our own that
  mirrors the parser's rules: a prototype of about 60 lines would have left 0.36% of 41,466 real HTML files unrendered.
- Revisit when: a new permission level lets visitors post without logging in and `openBoard()` (`static/js/scripts.js`;
  public and append today, and a test holds it to `can()` in `boards.py`) doesn't list it, or Chromium fixes its parser
  (https://issues.chromium.org/issues/597027015, reported 2026-12-14, open on 2026-12-26).
- Approved: 2026-12-13, chief's decision C697 (option 1 of the question, not the user's words; undo words: "also show
  source on a Read-only board"), as the user's pick of the same day implies, "Open boards show source (Recommended)":
  "On a public or append board an HTML post shows its source (Show Rendered renders it on a click) and Markdown shows
  raw HTML as text; private and read boards unchanged."

### On a private or read board, raw HTML a logged-in poster writes can hold a WebKit tab past the right-to-left rule
- Kind: known limitation.
- What the operator sees: on a private or read board, a Markdown or HTML post holds the tab of everyone who opens the
  board in WebKit, on every load, when its own markup sets a direction (`dir`) on long text, or puts long text beside an
  inline element that holds a right-to-left character. The workaround of the next entry doesn't count such text. 8,000
  characters of `1` and `!` alternating in it took Playwright's WebKit 27.2 about 2 s, 16,000 took 30 to 35 s (13 s at
  1280 px wide), and Chromium 160 at most 0.12 s (2026-12-15, 390 px wide).
- Why: as above, such a post is a poster's own; counting more of a poster's markup met the next shape each time it was
  tried.
- Revisit when: a board where strangers post renders raw HTML, or a real post meets it.
- Approved: 2026-12-15, chief's decision (C789), option "Known limitation (Recommended)"; undo words: "count raw HTML's
  inline nodes and direction-setting markup too".

### WebKit's line breaking of mixed-direction text
- Kind: deferred.
- What the operator sees: a text post of letters alternating between a left-to-right and a right-to-left script would,
  without a workaround, hold every WebKit tab that shows it, on any board: `a` and the Arabic letter U+0628 took
  Playwright's WebKit 27.2 5.7 s at 4,000 characters, 44 s at 8,000, and were not drawn in 45 s at 64 KiB, the longest
  text post (2026-12-14, 390 px wide; real Safari was not checked; Chromium 160 took 0.5 s at 64 KiB). The workaround is
  a class, `break-anywhere`, which `buildTextElement` sets on the text that the comment above `RTL_CAPABLE` in
  `static/js/scripts.js` names. With it these take 0.05, 0.07 and 0.3 s, and the slowest shape found that takes the
  class 0.7 s. Long text that holds a right-to-left character then wraps mid-word (the next entry).
- Why: the fault is WebKit's, and so is the proper fix (https://bugs.webkit.org/show_bug.cgi?id=336117, open on
  2026-12-26): the time its line breaking takes grows about with the cube of the text's length, or faster.
  `line-break: anywhere` is the only CSS found that wraps a long word and is fast, and no rule we could state tells the
  slow texts from the fast ones, so a text is counted by its size.
- Revisit when: a Safari with WebKit's fix is out. Draw these three without the class first, in WebKit and Safari: 64
  KiB of `a` and U+0628 alternating; U+0628, a space, then `1!` repeated to 64 KiB; and a line of 1,600 characters of
  `1` and U+0800 alternating above a line of 60,800 Latin letters. When they are quick, take out the two bounds
  (`MIXED_MAX_PLAIN`, `MIXED_MAX_RENDERED`), the lines of `buildTextElement` that set the class, `.break-anywhere` in
  `static/css/style.css`, and what the docs say of them; `RTL_CAPABLE` stays, for `dir`. In Chromium the class speeds
  one shape too, a Markdown table cell of 43,500 letters of `a` and U+0628 alternating (2.1 s without it, 0.47 s with
  it, Chromium 160): draw that there before taking the class out. The download and plugin buttons' `max-width: 100%` is
  for another WebKit bug (https://bugs.webkit.org/show_bug.cgi?id=336291, fixed in WebKit on 2026-12-17, after Safari
  27.3); it changes nothing else and can stay.

### A long text post that holds right-to-left text wraps mid-word
- Kind: known limitation.
- What the operator sees: a plain post longer than 1,600 characters that holds even one right-to-left character (a
  letter, mark or punctuation sign of Arabic, Hebrew and the like, or an invisible direction mark such as U+200F; the
  comment above `RTL_CAPABLE` in `static/js/scripts.js` lists them) wraps after any character, mid-word, from end to end
  (in Chromium and WebKit; Firefox not measured): long Arabic or Hebrew prose, but also a chat with a kaomoji that has
  an Arabic letter for an arm, or code or a report that quotes one such character. In a Markdown post, the blocks that
  hold one (a paragraph, a whole list, a code block, a table, which then no longer scrolls sideways) wrap so once
  together they pass 500 characters; an HTML post that holds one wraps so all through once it passes 500. It stays
  legible, though Chinese or Japanese punctuation may start a line. In WebKit, Arabic letters at such a break also
  change shape: the letter before the break takes its final form, the letter after the break its initial form (seen in
  one Arabic word, 2026-12-14; Chromium keeps the whole word's forms). Copy gives the text as it was posted, and a post
  with no such character is not touched. Of 569 posts on a live board, most of them Chinese, none wrapped so
  (2026-12-15).
  On a private or read board, a Markdown post whose raw HTML leaves such a character outside every block (a `<br>`, then
  a line holding it with no blank line before) is counted whole: an English note of 3,043 characters with one Arabic
  line after a `<br>` wraps so all through, where with a blank line before that line it would not at all.
- Why: this wrap is what makes such text fast in WebKit (the entry above). A plain post is counted whole because
  narrower counts miss slow ones: counted by lines, a short mixed line above a long unspaced Latin one held WebKit 10 s.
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
- What the operator sees: a text file (a log, or a text over 64 KiB) of letters alternating between a left-to-right and
  a right-to-left script, opened with Open, holds that tab in WebKit: 2 s at 4,000 characters, 16 s at 8,000, not drawn
  in 45 s at 43,690 (Playwright's WebKit 27.2, 390 px wide, 2026-12-15; Chromium 160 took at most 1.1 s). Nobody else
  waits: the board shows a file as a link and draws none of its text.
- Why: the browser draws its own plain-text page, which wpaste's style can't reach; covering it means the text viewer
  serving a page of its own, with the rule, under its own policy.
- Revisit when: a real file meets it, or WebKit's fix (bug 336117) ships.
- Approved: 2026-12-15, chief's decision (C790), option "Known limitation (Recommended)"; undo words: "have the text
  viewer serve its own page with the rule".

### A 64 KiB post of two scripts' letters alternating takes WebKit up to about 2 s at desktop width
- Kind: known limitation.
- What the operator sees: in WebKit at 1280 px, a 64 KiB text post of Latin letters alternating with Devanagari, Bengali
  or Thai ones, or with Arabic-Indic digits, takes about a second to draw, on every board (0.6 to 1.1 s, single runs up
  to 2.6 s; 0.1 s at 390 px; Playwright's WebKit 27.2, 2026-12-15). Chromium 160 took 0.1 to 0.4 s.
- Why: it is WebKit's own line breaking, of the same family as bug 336117. The class of the right-to-left rule doesn't
  speed these, only deliberate shapes reach it, and the 64 KiB bound on a text post caps it.
- Revisit when: a real post meets it, or WebKit's fix ships.
- Approved: 2026-12-15, chief's decision (C791), option "Known limitation (Recommended)"; undo words: "run a design
  check on a bound for such layouts".
