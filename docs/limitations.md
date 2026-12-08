# Known limitations and deferrals

Deferred entries are planned work; known limitations are approved by the repo's owner. Reviewers read this first and
don't raise these again without new evidence.

### Successful setups and logins are not throttled
- Kind: known limitation.
- What the operator sees: the throttles cover `/access` lookups and wrong codes (a lockout per IP and per board). A
  client can make successful setups (each adds a board that stays until its owner or the operator deletes it, and
  writes its registry row twice) and successful logins to a board it owns (each appends the row with one more session
  token) as fast as the server answers. The registry file then grows by a few hundred bytes per request: at the worst
  (a 64-character board name, and a display name of 64 NUL characters, which TSVZ stores as its 5-byte `<sep>` each)
  a login appends 614 bytes and a setup 904, measured 2026-11-19 on wpaste's own `Boards` class (64 four-byte characters
  give 550 for a login). So about 27,000 logins or 18,000 setups reach 16 MiB, twice that with plain ASCII names, far
  more than the few KB a real registry holds, until TSVZ's periodic rewrite compacts the file (after
  `INDEX_REWRITE_INTERVAL`, 20 h by default, with no append). A tool that reads the whole registry at once can then
  refuse to read it. The display name is capped at 64 characters (2026-11-18), which removed the
  megabytes-per-request case.
- Why: a successful setup or login needs a code that matches a secret the client holds, so it was never counted as
  abuse; the failure throttles exist to stop guessing. A per-IP throttle on these needs a measured limit (every number
  has a reason) and is only as good as the client IP: with `TRUSTED_PROXY_HOPS` wrong, every visitor shares one
  bucket, and a throttle would then lock out the owner too. Reaching the sizes above takes a deliberate flood, and
  nothing fails silently: a reader that refuses says why, the page keeps working, and `admin remove-board` clears the
  junk boards. The fix, if needed: throttle successful setups and logins per IP the way `/access` is (same
  `RateLimiter`, a sliding window), sized from a measurement of real use.
- Revisit when: a registry past a few MB is seen, a flood of setups or logins is seen, or the next change to the
  throttles.
- Approved: 2026-11-19, the owner picked "Known limitation (Recommended)".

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
  controls stay until a send fails with "Login required", and after the code the page reloads and the text typed in
  the compose box is gone.
- Why: polls stopped sending the session cookie (2026-12-05), because a poll answered just after another tab's login
  wrote the old cookie back and the login was lost (reproduced 3 of 3, about 2% per other open tab per login at a
  100 ms round trip). Re-sending it from a poll once a day would bring that race back for the first poll of each day,
  and a longer lifetime is a security call. Reaching this takes 31 days with no reload, and it costs one code.
- Revisit when: the owner meets it, or a board is kept open as a long-running display.
- Approved: 2026-12-05, chief's decision (C478), option "Accept it as a known limitation (Recommended)".

### A plugin hook that hangs holds a server thread
- Kind: known limitation.
- What the operator sees: a plugin function that never returns (a network call with no timeout inside `buttons`,
  say) holds one of the server's 8 threads per request that reaches it; with 8 stuck, the whole site stops answering
  until a restart.
- Why: plugins are trusted code like the core, where a hang does the same, and Python cannot stop a stuck thread. The
  README tells plugin writers that their functions run on the request threads and must not block.
- Revisit when: a plugin needs slow or network work.
- Approved: 2026-12-07, the user: "Accept it (Recommended)".

### preview's frame page takes the theme only when it loads
- Kind: deferred.
- What the operator sees: a page a template viewer draws inside preview's frame takes the board's theme (the stored
  choice, else the device's scheme) when it loads. A flip of the theme switch on the board in another tab, or the
  device turning light or dark, shows there only after a reload. A viewer that gives its own CSP must allow wpaste's
  own scripts and styles (`'self'`: `theme.js` and the two stylesheets), or its frame page loses the theme and the
  board's look.
- Why: no viewer shipped so far draws the frame page (the PDF viewer has the browser show the file itself), so no
  operator can meet it yet. The EPUB reader is the first template viewer, and a book is read for long sessions, where
  a theme change while reading matters; following changes needs the board page's listeners (the storage event, the
  device's change, `pageshow`) in a file the frame page loads.
- Revisit when: the EPUB viewer is built, which adds them, and writes its CSP to allow the frame page's own files.

### A quick double tap on a plugin's action button runs the action twice
- Kind: deferred.
- What the operator sees: each tap on an action button sends its POST at once, so two taps before the board refreshes
  run the action twice (an options reply would be posted twice).
- Why: no plugin shipped so far gives an action button (preview's Open is a page button), so no operator can meet it
  yet. The options-reply plugin is the first with action buttons.
- Revisit when: the options-reply plugin is built: the page then holds a button disabled while its POST is in flight.
