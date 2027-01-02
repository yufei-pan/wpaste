// ===========================================================================
// Board context. The page is served for either the default/public board
// (data-board="") or a named board (data-board="<slug>"). Every API call is
// scoped through api() so the same code drives both.
// ===========================================================================
const BOARD = (document.body.dataset.board || '').trim();
let BOARD_PERM = BOARD ? 'private' : 'public';
let BOARD_AUTHED = false;
let BOARD_LOCKED = false;       // private board we cannot currently read
let BOARD_DISPLAY = BOARD;
let BOARD_RETENTION = '';
let BOARD_FEATURES = [];        // what its owner has turned on: names, replies, reactions (board_fields in app.py)
function has(feature) { return BOARD_FEATURES.includes(feature); }

// A named board's state, from the page (data-board-state, the state the
// server drew the page in) or from a /messages answer: the same fields in
// both. A board we can't read is locked; one that answered /messages never is.
// A board that doesn't exist comes with none, and the page treats it as
// private, as it always has (and as index.html draws it).
function takeBoardState(state) {
	if (!BOARD || !state) return;
	BOARD_PERM = state.perm || BOARD_PERM;
	BOARD_AUTHED = !!state.authed;
	BOARD_DISPLAY = state.display || BOARD;
	BOARD_RETENTION = state.retention || '';
	BOARD_FEATURES = state.features || [];
	BOARD_LOCKED = !canRead();
}
takeBoardState(JSON.parse(document.body.dataset.boardState || 'null'));

// A poll answered 401: this board is closed to us, and we are not logged in
// (a login may do everything, so a session that ended or a board made private
// elsewhere both land here). The answer carries the board's perm (_deny in
// app.py): take it, so the strip shows what the locked panel says. A 401 here
// always means private, so one without a perm (not wpaste's) says that. It says
// nothing of the board's features, which stay as the page knew them, or what is
// being written would lose its reply.
async function takeDenial(response) {
	const denial = (await response.json().catch(() => null)) || {};
	takeBoardState({ perm: denial.perm || 'private', authed: false, display: BOARD_DISPLAY, features: BOARD_FEATURES });
	BOARD_LOCKED = true;
}

function api(suffix) {
	return BOARD ? ('/b/' + BOARD + suffix) : suffix;
}

// Goes with every POST: the server takes none from a browser without it (app.py, only_our_script_writes).
const OURS = { 'X-Wpaste': '1' };

// Mirror of canonical_slug() in boards.py — keep the two in sync.
function canonicalizeSlug(raw) {
	if (!raw) return '';
	let s = String(raw).trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
	s = s.slice(0, 64).replace(/^-+|-+$/g, '');
	if (!s || s === 'default' || s === 'main') return '';
	return s;
}

// A board anyone may post to, logged in or not: the default board, and a named board that is public or append. There
// a stranger's raw HTML is not parsed until a click (buildMessage).
function openBoard() { return ['append', 'public'].includes(BOARD_PERM); }

// Mirror of can() in boards.py.
function canRead()   { return BOARD_AUTHED || ['read', 'append', 'public'].includes(BOARD_PERM); }
function canPost()   { return BOARD_AUTHED || openBoard(); }
function canDelete() { return BOARD_AUTHED || BOARD_PERM === 'public'; }

// A text as it is written into markup, between tags or in a quoted attribute.
function esc(s) {
	const d = document.createElement('div');
	d.textContent = s == null ? '' : String(s);
	return d.innerHTML.replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

// ===========================================================================
// Light or dark: the choice stored here, else the device's own scheme. That
// rule, and following it (the device's change, another tab storing or clearing
// a choice, a page back from the back/forward cache), is the head script
// static/js/theme.js, which sets data-theme on <html> and fires `wpaste-theme`
// on window each time what shows changes. Here the switch shows it, and a
// click flips it and fires the same event, so the switch follows one path.
// ===========================================================================
const THEME_KEY = 'wpaste-theme';          // the key wpasteTheme() reads
const deviceDark = matchMedia('(prefers-color-scheme: dark)');

function deviceTheme() { return deviceDark.matches ? 'dark' : 'light'; }

// The switch says what shows: pressed in dark.
function showSwitch() {
	const theme = document.documentElement.dataset.theme;
	const btn = document.getElementById('themeToggle');
	btn.setAttribute('aria-pressed', String(theme === 'dark'));
	btn.title = theme === 'dark' ? 'Switch to the light theme' : 'Switch to the dark theme';
}

// A click flips what is showing, and fires `wpaste-theme` as theme.js does for
// any other change. Landing on the device's own scheme forgets the stored
// choice, so the page follows the device again. With storage blocked nothing
// is stored: the click lasts until the device changes or the page reloads or
// comes back from the back/forward cache.
function toggleTheme() {
	const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
	document.documentElement.dataset.theme = theme;
	try {
		if (theme === deviceTheme()) localStorage.removeItem(THEME_KEY);
		else localStorage.setItem(THEME_KEY, theme);
	} catch (e) { /* storage blocked */ }
	window.dispatchEvent(new Event('wpaste-theme'));
}

window.addEventListener('wpaste-theme', showSwitch);
document.getElementById('themeToggle').addEventListener('click', toggleTheme);
showSwitch();

// ===========================================================================
// Live updates (poll the board's own update clock).
// ===========================================================================
const POLL_INTERVAL = 5000;
// A plain poll's deadline: under POLL_INTERVAL, so a hung server reads as offline before the next tick. A held poll's
// is this and WAIT_MAX together (pollOnce), and a short list's is this (fetchMessages).
const POLL_TIMEOUT = 4000;
// The whole list's idle deadline: 30 s with nothing from the server is a stall. The
// server builds a list before it sends its headers, in a few ms for a list of
// ~1 MB, and a slow link still brings its body chunk by chunk: that list
// loaded whole in 39 s over a link throttled to 25 KB/s (both measured
// 2026-12-08, the second in Chromium).
const LIST_TIMEOUT = 30000;
let lastKnownUpdate = 0;
let listSeq = 0;                // the number of the newest whole-list request (fetchMessages)
let lastContact = 0;            // Date.now() of the last response from the server
let pollTimer = null;
let pollBusy = false;
let pollAgain = false;
// Held polls (app.py, HeldPolls): a poll that names the clock the page drew
// (?wait=) is held by the server until the board changes, at most WAIT_MAX,
// so a post made while a poll is held shows at once, and an idle tab asks
// about once in WAIT_MAX. The server's own number (data-wait, in s), in ms; 0
// when it holds no polls, and every poll is then plain, as before. One held
// poll at a time, by the loop below (setInterval, pollBusy/pollAgain): a tick
// during a hold makes the next hold go at once when it ends; so does the
// first whole list (the first hold starts when it is drawn, not at the first
// tick); so does a change a held poll brought, once per tick (rearm: a post
// and its follow-up show at once, and a board that changes all the time costs
// two to three lists per tick, on a long board each a short and a whole one).
// A poll the server answers at once for want of a
// slot is a held one to the page: a change it brings takes the tick's re-arm
// like any, and one that brings none asks for nothing before the tick: no spin.
const WAIT_MAX = (Number(document.body.dataset.wait) || 0) * 1000;
let rearm = true;               // set by each tick, taken by the first change a held poll brings in it
// A held poll the path cut (a proxy's response timeout under WAIT_MAX): the
// tab polls plainly until it is shown again, back online, or reloaded.
let waitFailed = false;
let waitCtrl = null;            // the held poll's controller while one is in flight
let justShown = false;          // the tab was shown a moment ago: the next poll is plain, and a held one follows it
let connState = 'connecting';   // the live dot's state, as setConnState last set it

function stopPolling() {
	if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
}

// Ends the held poll in flight, by a reason of the page's own: pollOnce tells
// it by its signal's reason, never by an error's name, and returns quietly.
function endWait() {
	if (waitCtrl) waitCtrl.abort('ended');
}

// A GET of the board's clock or its list: no caching, so the indicator
// reflects a real round trip to the server, and an idle deadline: it is
// aborted once `ms` pass with nothing from the server, before the headers or
// between two chunks of the body. The body is read here, whole, so one that
// stalls after its headers is caught (it would otherwise hold the poll,
// pollBusy, until the network gave up, and nothing would poll or redraw),
// while a slow link of any speed still brings a long list. So every failure
// to reach the server or to read its answer, a deadline's AbortError too,
// rejects here (markFetchError), and the answer it gives holds its body in
// memory: its json() fails only on a body that isn't JSON ("bad response").
// A caller that may end the request itself hands in its own controller.
async function fetchFresh(url, ms, ctrl = new AbortController()) {
	let timer;
	const idle = () => { clearTimeout(timer); timer = setTimeout(() => ctrl.abort(), ms); };
	idle();
	try {
		const response = await fetch(url, { signal: ctrl.signal, cache: 'no-store' });
		const reader = response.body.getReader();
		const chunks = [];
		for (;;) {
			idle();
			const { done, value } = await reader.read();
			if (done) break;
			chunks.push(value);
		}
		return new Response(new Blob(chunks), { status: response.status, headers: response.headers });
	} finally {
		clearTimeout(timer);
	}
}

// Connection indicator. live = the last request reached the server;
// offline = no response / timeout / 5xx (what a proxy returns when wpaste is
// down); error = the server answered with another failure; missing = the
// server is up but this board hasn't been set up; locked = polling stopped
// because this board needs a code; connecting = no answer yet.
const CONN_LABELS = { connecting: 'connecting', live: 'live', offline: 'offline', error: 'error', missing: 'no board', locked: 'locked' };

function setConnState(state, detail) {
	connState = state;
	const el = document.getElementById('liveDot');
	if (!el) return;
	if (state === 'live') lastContact = Date.now();
	const since = lastContact ? ' Last contact ' + new Date(lastContact).toLocaleTimeString() + '.' : '';
	el.title = {
		connecting: 'Connecting to the server…',
		live: 'Connected — watching for new messages.',
		offline: "Can't reach the server (" + detail + ').' + since + ' Retrying every few seconds.',
		error: 'The server answered with an error (' + detail + ').' + since + ' Retrying every few seconds.',
		missing: "Connected, but this board doesn't exist yet.",
		locked: 'Not updating — this board needs a code to read.',
	}[state];
	if (el.dataset.state === state) return;
	el.dataset.state = state;
	const label = el.querySelector('.live-label');
	if (label) label.textContent = CONN_LABELS[state];
}

function markHttpError(status) {
	if (status === 404) { lastContact = Date.now(); setConnState('missing'); return; }
	setConnState(status >= 500 ? 'offline' : 'error', 'HTTP ' + status);
}

function markFetchError(e) {
	setConnState('offline', e && e.name === 'AbortError' ? 'timed out' : 'network error');
}

// No answer came to a POST: the connection broke, or a proxy says so in the server's place (502 to 504, which wpaste
// itself never answers). Whether it was done is open, so the page says that and looks at once, with a plain poll: a held
// one may sit on the connection that broke, and the dot would say "live" over an old list until its deadline.
const NO_ANSWER = 'No answer. It may have arrived: check the list before you try again.';
function unanswered(status) { return !status || (status >= 502 && status <= 504); }
function lookAfresh() {
	if (!pollTimer) return;
	setConnState('connecting');
	endWait();
	checkForUpdates();
}

async function checkForUpdates() {
	// Callers (post, delete, settings, timers) can overlap; coalesce them into
	// one in-flight poll plus at most one follow-up.
	if (pollBusy) { pollAgain = true; return; }
	pollBusy = true;
	try {
		do {
			pollAgain = false;
			await pollOnce();
		} while (pollAgain && pollTimer);       // nothing is sent once stopPolling has run (a 401)
	} finally {
		pollBusy = false;
	}
}

async function pollOnce() {
	// The list carries the board's clock (last_update, read before it was built). So until a whole list has been handed
	// over (lastKnownUpdate is 0: the page's first poll, one after a first whole list that failed, or one after the
	// storage handler cleared the clock) a poll fetches the list itself: the first cards wait for no /last-update
	// round trip.
	// While no card is drawn either, the newest FIRST_CARDS posts are asked for first, as at a change (below), so a
	// long board's first screen waits for a few KB (without them the first card came 0.1 to 1.3 s later on a phone's or
	// a far link, 2026-12-26).
	// No list is fetched during an action button's hold, this first poll's either (a card of a short list may carry
	// a button): the hold's end polls again (runPluginAction).
	if (lastKnownUpdate === 0) {
		if (actionHolds.size) return;
		if (renderedMessages.size === 0) await fetchMessages(FIRST_CARDS);
		if (pollTimer) await fetchMessages();
		// The first hold starts as the first whole list is handed over, not at the first tick.
		if (WAIT_MAX > 0 && lastKnownUpdate !== 0) pollAgain = true;
		return;
	}
	// A held poll only from a tab that is shown (a hidden one's would hold a
	// server slot and a connection for a page nobody looks at, and iOS may freeze
	// such a page mid-request) and whose last poll answered (after a failure the
	// next poll is plain, so the dot reads live as soon as the server answers,
	// not after a hold). Its deadline is the hold and a plain poll's together:
	// a hung server then reads as offline only after it.
	let response;
	const wait = WAIT_MAX > 0 && !waitFailed && !justShown && !document.hidden && connState === 'live';
	if (justShown) { justShown = false; pollAgain = WAIT_MAX > 0; }
	const ctrl = new AbortController();
	const sent = Date.now();
	// A held poll that fails after a plain poll would have answered or failed
	// may have been cut on the way: the tab turns to plain polls, and polls
	// again at once, plainly, which tells whether the server is there; the dot
	// is left as it was. A failure within POLL_TIMEOUT is today's.
	const held = () => wait && Date.now() - sent > POLL_TIMEOUT;
	if (wait) waitCtrl = ctrl;
	try {
		response = await fetchFresh(api(wait ? '/last-update?wait=' + lastKnownUpdate : '/last-update'), wait ? POLL_TIMEOUT + WAIT_MAX : POLL_TIMEOUT, ctrl);
	} catch (e) {
		if (ctrl.signal.reason === 'ended') return;    // endWait: the page ended it itself
		if (held()) { waitFailed = true; pollAgain = true; return; }
		markFetchError(e);
		return;
	} finally {
		waitCtrl = null;
	}
	if (response.status >= 500 && held()) { waitFailed = true; pollAgain = true; return; }
	if (response.status === 401) {   // private board, not authed: drawn at once, a hold or not (runPluginAction)
		stopPolling();               // don't keep hammering a board we can't read
		await takeDenial(response);
		setConnState('locked');
		renderLocked();
		return;
	}
	if (!response.ok) { markHttpError(response.status); return; }
	let data;
	try {
		data = await response.json();
	} catch (e) {
		setConnState('error', 'bad response');
		return;
	}
	setConnState('live');
	// Any change of the board's clock fetches the list, one that went back too
	// (the server's clock was set back, or it restarted after that).
	if (data.last_update === lastKnownUpdate) return;
	// While a plugin action button's hold is open the list is left to the
	// refresh its end runs (runPluginAction), which also brings what the
	// action did: fetched now, it would be fetched again then.
	if (actionHolds.size) return;
	// A change a held poll brought: the next hold goes at once, the first one in each tick.
	if (wait && rearm) { rearm = false; pollAgain = true; }
	// The clock moves only once a list has come and been handed over to be drawn
	// (fetchMessages), so a failed fetch is retried on the next poll instead of
	// leaving the list stale.
	// The newest posts are asked for first, alone, and the whole list once they have answered: sent together, the whole
	// list's bytes often went ahead on the one connection. Behind frpc (538 posts, one tab, 2026-12-26) a new post then
	// showed after 240 ms on a far link and 102 on a phone's, where with the whole list alone it took 908 and 387, and
	// the whole list came 60 to 150 ms later. Where no more cards than those are drawn, the whole list is as short.
	if (renderedMessages.size > FIRST_CARDS) await fetchMessages(FIRST_CARDS);
	if (pollTimer) await fetchMessages();       // not after a 401 of the short one: the page is locked
}

// The dot's pulse starts again: its class off, and back after the next frame
// (afterNextFrame), which drew it without. Never by reading the layout in
// between: right after a list goes in that made the browser lay out the whole
// page at once, which took 121 ms of the 420 ms to the first frame on the
// largest live board at normal CPU speed (measured 2026-12-09, Chromium).
function pulseLive() {
	const el = document.getElementById('liveDot');
	if (!el) return;
	el.classList.remove('pulse');
	afterNextFrame().then(() => el.classList.add('pulse'));
}

function startPolling() {
	stopPolling();
	pollTimer = setInterval(function() { rearm = true; checkForUpdates(); }, POLL_INTERVAL);
}
startPolling();

// A login lasts 31 days from the last answer that sent its cookie, and of what an open page asks for only the page
// itself does (app.py, index()): so a logged-in board's tab left open asks for its page once a day, and stays logged in
// while it is open.
// Not the polls: an answer on its way while another tab logs in writes the old cookie over the login's, and one poll
// every 5 s lost about 2% of logins so (2026-12-05); one request a day is on its way about a millionth of the time.
setInterval(function() { if (BOARD_AUTHED) fetch(api(''), { cache: 'no-store' }).catch(() => {}); }, 24 * 60 * 60 * 1000);

// Background tabs get their timers throttled (to once a minute in Chrome), so
// re-check as soon as the tab is visible again or the network comes back.
// Either way the held poll in flight is ended (a hidden tab holds none, and a
// shown one's may be dead: a page frozen mid-request), and the tab may ask to
// hold again (waitFailed). A tab that slept may have a connection that died
// without a word, on which a held poll would wait out its whole deadline, 29 s
// over an old list: so its first poll is a plain one (justShown).
document.addEventListener('visibilitychange', function() {
	endWait();
	waitFailed = false;
	justShown = !document.hidden;
	if (!document.hidden && pollTimer) checkForUpdates();
});
window.addEventListener('online', function() { endWait(); waitFailed = false; if (pollTimer) checkForUpdates(); });
window.addEventListener('offline', function() { if (pollTimer) setConnState('offline', 'browser is offline'); });

// A login in another tab of this browser (openLoginModal writes the key once the session cookie is stored) moves the
// board's clock before the browser has the cookie, so a list this tab fetched just then was drawn logged out, and its
// held poll at the new clock would hold on it; or a 401 has locked the tab, which polls no more. The tab starts its
// polls, fetches its list again, a newer request than any still in flight (listSeq: an older answer, the first poll's
// short list too, that lands after it draws nothing), and asks afresh. The clock it drew is cleared first: until a whole
// list is handed over the poll fetches the list itself, as a first poll does, so a fetch that fails is made again at each
// tick, where the list drawn logged out would otherwise stand until the board's next change. With storage blocked nothing
// is written, and the tab goes on as before. The tab that logs in to the board it shows does the same (openLoginModal):
// loaded again, it would lose what was typed and picked.
const LOGIN_KEY = 'wpaste-login:';       // + the board's name
window.addEventListener('storage', function(e) {
	if (e.key === NAME_KEY) yourName.value = e.newValue || '';
	if (BOARD && e.key === LOGIN_KEY + BOARD) drawLoggedIn();
	// The mark of this browser's reactions, learnt in another tab, which may have drawn its list before (whoReacts).
	if (BOARD && e.key === MARK_KEY && pollTimer) fetchMessages();
});
function drawLoggedIn() {
	keepOpened();       // a board set up elsewhere while this page was open goes into the list here
	startPolling();
	endWait();
	lastKnownUpdate = 0;
	fetchMessages();
	checkForUpdates();
}

// ===========================================================================
// Compose / upload
// ===========================================================================
const PICKERS = ['image', 'video', 'file'];      // the pickers' ids, each also an upload field

// The visitor's name, one for the browser, shown with what they post where the board has names on (upload,
// runPluginAction). Kept as it is typed; with storage blocked it lasts as long as the page.
const NAME_KEY = 'wpaste-name';
const yourName = document.getElementById('yourName');
try { yourName.value = localStorage.getItem(NAME_KEY) || ''; } catch (e) { /* storage blocked */ }
yourName.addEventListener('input', () => {
	try { localStorage.setItem(NAME_KEY, yourName.value); } catch (e) { /* storage blocked */ }
});

// The post that the next one sent answers, where the board has replies on: { id, name, text }. A card's Reply sets it, and
// a line above the text box says so. Clear and the line's × drop it.
let replyTo = null;
function setReply(post) {
	replyTo = post;
	const line = document.getElementById('replyTo');
	line.hidden = !post;
	if (post) line.firstChild.replaceChildren(...quoted(post));
}
document.querySelector('#replyTo button').addEventListener('click', () => {
	setReply(null);
	document.getElementById('message').focus({ preventScroll: true });       // the button goes with its line
});
document.getElementById('messageForm').addEventListener('reset', () => { if (!sending) setReply(null); });

// `↩ Ann: “the new version is up…”`: a post that another answers, by who wrote it and its first words. Both are what
// strangers typed: text, each in its own direction (<bdi>).
function quoted({ name, text }) {
	const own = (said, of) => { const el = document.createElement('bdi'); el.className = of; el.textContent = said; return el; };
	// U+FE0E: an iPhone shows the arrow alone as an emoji.
	return ['↩\uFE0E ', ...(name ? [inItsColour(own(name, 'whose')), ': '] : []), ...(text === null ? ['a message that is gone'] : ['“', own(text, 'words'), '”'])];
}

// Gives the element that shows a name the name's colour: a help to see at a glance who wrote what, and no proof of who did,
// as a name is what somebody typed. Worked out from its text alone, whatever its capitals ("ann" on a laptop, "Ann" on a
// phone), so it is the same in every browser with nothing sent or kept. One of 360 hues in one of two shades, as by the
// hue alone nearly twice as many pairs of names look alike; style.css makes the colour of the two, one that reads in each
// theme. The hash is FNV-1a's (over characters) with one more step at its end: without it numbered names come out in a
// few colours only. It starts at a number that was searched for, by which 17 names of a board in use are all told apart
// in both themes; others fall as chance has it. Another number gives every name another colour.
function inItsColour(el) {
	let hash = 0x362ad93;
	for (const char of el.textContent.toLowerCase()) hash = Math.imul(hash ^ char.codePointAt(0), 0x01000193);
	hash = Math.imul(hash ^ (hash >>> 15), 0x01000193) >>> 0;
	el.style.setProperty('--hue', hash % 360);
	el.style.setProperty('--shade', Math.floor(hash / 360) % 2);
	return el;
}

// The first line of a text that has something on it, cut between characters where the server cuts (QUOTE_MAX in app.py).
function firstLine(text) {
	const line = Array.from(text.split('\n').map((one) => one.replace(/\s+/g, ' ').trim()).find(Boolean) || '…');
	return line.length > 100 ? line.slice(0, 99).join('') + '…' : line.join('');
}

// The bar under the text box: how far an upload is, then how it ended (a failure takes the bar's place, style.css).
function showUpload(state, said, percent) {
	document.getElementById('progress').className = 'progress active ' + state;
	document.getElementById('uploadProgress').textContent = said;
	document.getElementById('progressBar').style.width = percent + '%';
}

// Reads a file's last byte, and throws when it can't have it (upload): for a folder, one the system gives 0 bytes too
// (read whole, as an empty file is), and for a file that has become shorter since it was picked, which Firefox reads short
// with no error.
async function readLastByte(file) {
	const end = await (file.size ? file.slice(-1) : file).arrayBuffer();
	if (end.byteLength !== Math.min(file.size, 1)) throw new Error('not as picked');
}

// The one way the page sends anything: the form, a paste, a drop. Resolves, however it ends, to whether it was sent.
// "Sent" goes after a while; what went wrong stays until the next upload, and shows as a toast too, as the bar may be off
// screen or show another upload that is still going. A file that can't be read (a folder; a file changed since it was
// picked) would go as an empty one, end as no answer, or never end, so each file is read (readLastByte) before anything
// goes. `stop` is the form's Stop: while the files are read it ends the wait and nothing is sent, and after that it aborts
// the request. No answer doesn't say whether the post was stored: the page can't tell a connection lost after it was from
// one lost before (of a small post Firefox says nothing until about 50 ms after it has gone, so one lost sooner leaves no
// sign that it went: Firefox 162, 2026-12-25). Only a Stop while the post is still going (not `gone`, as far as the
// browser has said) is "Stopped". No time limit: a slow link may take any time. When the board asks for a code (its
// login has ended), `again` sends the same once the code was right.
// It goes with the visitor's name and as the answer to the post that Reply was pressed on (replyTo), whatever it is: the
// next send takes that, and it is back above the text box when the send fails. Both are put into formData the first time
// it goes, so that one sent again is what was sent, whatever was typed or pressed since.
async function upload(formData, stop = new AbortController(), again = () => upload(formData)) {
	// Whoever sends is done with a linked post: its hold (showLinked) would follow the list as the new post makes it
	// taller, and take the compose box and its "Sent" off the screen.
	letLinkedGo();
	if (!('answers' in formData)) {
		formData.answers = replyTo;      // the post it answers, or null: replyTo itself, to tell it from a later one
		if (has('names')) formData.set('name', yourName.value);
		if (replyTo) formData.set('reply', replyTo.id);
	}
	const answered = formData.answers;
	if (answered && replyTo === answered) setReply(null);
	showUpload('uploading', '0%', 0);
	const fail = (said) => {
		showUpload('upload-failed', said, 0);
		showToast(said);
		if (answered && !replyTo) setReply(answered);
	};
	try {
		const read = Promise.all(Array.from(formData, ([, part]) => typeof part === 'string' || readLastByte(part)));
		await Promise.race([read, new Promise((_, reject) => { stop.signal.onabort = reject; })]);
	} catch (e) {
		fail(stop.signal.aborted ? 'Stopped' : "Nothing was sent: a file can't be read. Pick it again (a folder can't be sent).");
		return false;
	}
	return new Promise((resolve) => {
		const xhr = new XMLHttpRequest();
		let gone = false;
		// Both: a small post makes no `progress` in some browsers, and Firefox's `load` comes only as the answer starts.
		xhr.upload.onprogress = xhr.upload.onload = (e) => {
			gone = e.loaded === e.total;
			const percent = Math.round(100 * e.loaded / e.total);
			showUpload('uploading', gone ? 'Saving…' : percent + '%', percent);
		};
		stop.signal.onabort = () => xhr.abort();
		xhr.onloadend = () => {
			if (xhr.status === 200) {
				showUpload('upload-complete', 'Sent', 100);
				setTimeout(() => {
					if (document.getElementById('uploadProgress').textContent === 'Sent') {
						document.getElementById('progress').classList.remove('active');
					}
				}, 1500);
				checkForUpdates();
			} else {
				// 400: nothing was stored (an empty send; Firefox sends nothing of a picked file that has grown since).
				fail(stop.signal.aborted && !gone ? 'Stopped' : unanswered(xhr.status) ? NO_ANSWER : {
					400: 'Nothing to send. If you picked a file, pick it again.', 401: 'Login required',
					413: 'Too large, or too many files at once', 507: "The server's disk is full",
				}[xhr.status] || 'Upload failed');
				if (xhr.status === 401) openLoginModal(BOARD, BOARD_DISPLAY, again);
				if (unanswered(xhr.status)) lookAfresh();
			}
			resolve(xhr.status === 200);
		};
		xhr.open('POST', api('/message'));
		xhr.setRequestHeader('X-Wpaste', OURS['X-Wpaste']);
		xhr.send(formData);
	});
}

// The upload field for a file, by what the file is, however it came: a Markdown file goes as text, so it shows rendered
// (past 64 KiB the server keeps it as a file), a picture as a picture under whichever picker it was chosen. What the
// browser knows no type of goes by the picker it came from. A `.ts`, which browsers call a video and which is most
// often TypeScript, goes as it is called: the server keeps as a video only what starts as one.
function uploadField(file, picker = 'file') {
	if (MARKDOWN_NAME.test(file.name)) return 'text';
	return ['image', 'video'].find((kind) => file.type.startsWith(kind + '/')) || picker;
}

// What was typed and picked stays until it has been sent. Meanwhile the pickers and Clear take no tap, the text box
// takes the next message, which is then left in it, and the Send button is Stop (upload's `stop`), once a double tap is
// over (ACTION_HOLD_MS): before that a tap on it does nothing, so a double tap on Send posts once. The form is freed that
// long after the upload ended, however it ended: a tap meant for Stop that comes just too late sends nothing, and
// neither does a second tap on Stop. At once while a dialog is over the page (a 401's login): no tap reaches Send there,
// and the login's send of the same must find the form free. `inert`, not `disabled`, which Firefox keeps across a reload.
let sending = null;         // the form's upload while it goes: { stop, at }
let goesAgain = null;       // the formData of a send that met an ended login, while the login sends it again
document.getElementById('messageForm').addEventListener('submit', async function(e) {
	e.preventDefault();
	if (sending) {
		if (performance.now() - sending.at > ACTION_HOLD_MS) sending.stop.abort();
		return;
	}
	const text = document.getElementById('message');
	let formData = goesAgain;
	if (!formData) {
		formData = new FormData();
		formData.append('message', text.value);
		for (const id of PICKERS) {
			for (const file of document.getElementById(id).files) formData.append(uploadField(file, id), file);
		}
	}
	const message = formData.get('message');
	const send = this.querySelector('[type=submit]');
	const others = this.querySelectorAll('.uploads, [type=reset]');
	for (const part of others) part.inert = true;
	sending = { stop: new AbortController(), at: performance.now() };
	const showStop = setTimeout(() => { send.textContent = 'Stop'; }, ACTION_HOLD_MS);
	// After a 401's login the same goes again, as it was sent; what was typed since stays in the box.
	const sent = await upload(formData, sending.stop, () => {
		goesAgain = formData;
		this.requestSubmit();       // the submit is handled at once, above
		goesAgain = null;
	});
	clearTimeout(showStop);
	if (sent) {
		const typed = text.value;
		this.reset();
		if (typed !== message) text.value = typed;
	}
	if (!modalOpen()) await new Promise((resolve) => setTimeout(resolve, ACTION_HOLD_MS));
	sending = null;
	send.textContent = 'Send message';
	for (const part of others) part.inert = false;
});

// The names of the picked files; Clear, and a form that was sent, take them away. Written as the page shows too: Firefox
// keeps the picked files across a reload, and they would go, unseen, with the next message.
for (const id of PICKERS) {
	const picker = document.getElementById(id), names = document.getElementById(id + '-name');
	const showNames = () => { names.textContent = Array.from(picker.files, (file) => file.name).join('; '); };
	picker.addEventListener('change', showNames);
	window.addEventListener('pageshow', showNames);
	document.getElementById('messageForm').addEventListener('reset', () => { names.textContent = ''; });
	showNames();
}

// ===========================================================================
// Rendering helpers (HTML / Markdown / plain)
//
// Text renders only on clear signs: code and configs share '<', '#' and '-'
// with HTML and Markdown, and must stay plain. Copy always returns the
// original text, whatever is shown.
// ===========================================================================
// Text that may run right to left. WebKit lays out text that runs in both directions in time that grows about with the
// cube of its length, or faster (bug 336117), and no rule we know tells the slow texts from the fast ones. So the
// parts of a text post (its units, below) that hold a character of RTL_CAPABLE get the class `break-anywhere`
// (style.css: `line-break: anywhere`, which wraps after any character, mid-word) when those parts come to more than a
// bound. The text itself is untouched: Copy gives it as it was posted. Each block of a Markdown post that holds such a
// character, however short, takes its direction from its own text (`dir="auto"`): the blocks alone, so that text outside
// every block turns none of them, and in an HTML post the HTML says it. This comment is the one place
// that states the rule's scope (the characters, the bounds, what is counted, what stays outside); tests/test_page_load.py
// checks RTL_CAPABLE against Unicode 15.1; docs/limitations.md says what the rule is for, what it measured and what the
// operator sees.
//
// RTL_CAPABLE (Unicode 15.1, Python 3.13's unicodedata): every code point of the ranges below, which hold the
// characters of bidi class R and AL, so also those
// blocks' marks, punctuation (the Arabic comma, U+060C) and unassigned code points, and no strong left-to-right
// letter:
//   U+0590-08FF   Hebrew, Arabic, Syriac, Thaana, N'Ko, Samaritan, Mandaic and the Arabic extensions, but not their
//                 digits and number signs of bidi class AN and EN: U+0600-0605, 0660-0669, 066B-066C, 06DD,
//                 06F0-06F9, 0890-0891, 08E2. The number signs U+0609, 060A and 066A (bidi ET) stay in with the rest of
//                 their block (no measured shape holds one), and so do the N'Ko digits (bidi R).
//   U+FB1D-FDFF   the Hebrew letters of the Alphabetic Presentation Forms block (from U+FB1D: its U+FB00-FB1C are
//                 Latin and Armenian ligatures, bidi L) and Arabic Presentation Forms-A
//   U+FE70-FEFE   Arabic Presentation Forms-B, but not U+FEFF (the byte order mark)
//   U+10800-10FFF and U+1E800-1EFFF   the astral blocks of right-to-left letters, whole, their digits too: the class
//                 reads only the high surrogate, which cannot tell them from those blocks' letters (Hanifi Rohingya's
//                 digits and the Rumi numerals, bidi AN; Adlam's digits are R)
//   U+200F, U+202B, U+202E, U+2067   RLM and the explicit starts of a right-to-left run (RLE, RLO, RLI)
// The AN and EN digits and number signs above are left out because they are no right-to-left letters and the class
// did not speed them:
// `a` and `٣` alternating to the longest text post (TEXT_POST_MAX in app.py, 64 KiB of UTF-8) took WebKit the same time
// with the class and without it (1.1 s at 1280 px, one run in three 2.1 to 2.2 s), and in the class they only made a
// long post that holds one (a kaomoji such as ٩(◕‿◕｡)۶) wrap mid-word.
//
// RTL_CAPABLE reads a string's UTF-16 code units (no `u` flag): an astral character is found by its high surrogate,
// D802 and D803 for U+10800-10FFF, D83A and D83B for U+1E800-1EFFF. The bounds count code units too (`.length`: an
// astral character counts two), of the units that hold such a character, each unit whole as `textContent` reads it
// (the newlines the renderer writes between nested blocks count):
//   - a plain post is one unit, its <pre>, and wraps past MIXED_MAX_PLAIN; Show Raw of a Markdown or HTML post, and an
//     open board's HTML post, which shows its source first, follow the same rule;
//   - a Markdown post's units are its top-level blocks: when the blocks that hold such a character come to more than
//     MIXED_MAX_RENDERED together, each of those takes the class and a block with none does not (a table's cell then
//     wraps with the rest, instead of scrolling sideways); when text that holds one stands outside every block (raw
//     HTML kept on a private or read board: `<br>`, then text with no blank line, which markdown-it passes through as
//     it is) the whole div is the one unit;
//   - an HTML post's unit is its rendered div, past MIXED_MAX_RENDERED.
// Outside the rule: a text with none of these characters, though it may still run right to left (a neutral between
// two Arabic-Indic digits does, UAX #9 rule N1; raw HTML can set the direction, `dir`: a private or read board's
// post renders its raw HTML, and a Show Rendered click renders an HTML post's on every board); and the raw HTML of a
// poster logged in to a private or read board beyond the stray text above, which is that poster's own markup (an inline
// element at the top level beside long text, markup that sets the direction), as raw HTML there already is for the
// known limitation "On a private or read board, raw HTML whose formatting tags the browser rebuilds in every block can
// hold the tab" (docs/limitations.md).
// Defined here, not in render.js: a plain post's card runs this and nothing of render.js, so a render.js that failed
// to load costs the Markdown and HTML posts their rendering (the fallback in buildMessage) and a plain post nothing.
// Above isHTML, outside the lines tests/test_text_detection.py reads for the detection's patterns.
const RTL_CAPABLE = /[\u0590-\u05FF\u0606-\u065F\u066A\u066D-\u06DC\u06DE-\u06EF\u06FA-\u088F\u0892-\u08E1\u08E3-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFE\u200F\u202B\u202E\u2067\uD802\uD803\uD83A\uD83B]/;
// Each bound is where the texts found just under it draw in no more than about the time of `a` and `ب` alternating at
// TEXT_POST_MAX (64 KiB of UTF-8) with the class. Playwright's WebKit 27.2, 390 px wide, the post alone on a board, from navigation
// until laid out (medians of up to three, a run over 3 s not repeated, 2026-12-14 and 15): that post 0.32 s; without
// the class, `1` and a Samaritan letter alternating on one line, 1,600 units, 0.31 s (one of the shapes tried); the
// same letters as a heading in 12 nested quotes, 476 of them, the most that takes no class there, 0.25 s, and 477,
// which takes the class, 0.26 s without it and 0.05 s with it (the text in nested quotes was narrower then: style.css
// has kept it 8em wide since 2026-12-22).
// A plain post is counted whole, as narrower counts miss slow ones: by lines, such a line above 60,800 Latin letters
// with no space got no class and took 10 s; whole only when one right-to-left line passes 200, the worst shape found took
// 1.3 times as long as that post with the class, and 2 to 3 times at 1280 px. Of other CSS, `overflow-wrap: normal` was
// fast but leaves a long word unwrapped, and `word-break: break-all` was as slow as none (2026-12-13).
const MIXED_MAX_PLAIN = 1600;
const MIXED_MAX_RENDERED = 500;

function isHTML(str) {
	const s = str.trim();
	if (!s.startsWith('<')) {
		return false;
	}
	const doc = new DOMParser().parseFromString(s, 'text/html');
	const elements = [...doc.head.querySelectorAll('*'), ...doc.body.querySelectorAll('*')];
	// `<int>` in `vector<int>` parses as a made-up tag; real HTML uses known ones. A name with a hyphen, a custom
	// element's, passes too, but not alone: `<system-reminder>` around an agent's note is no HTML.
	return elements.some((el) => !el.localName.includes('-')) && !elements.some((el) => el instanceof HTMLUnknownElement);
}

// These patterns run on every pasted text, on every page load and every poll that brings it, in the visitor's tab,
// and anyone may post to a public board. Where a pattern means blank space on one line it says `[ \t]`, never `\s`:
// `\s` also matches a newline, so a run of blank lines let `^\s*` start again at each of them and read on to the end
// (quadratic), and two `\s*` side by side shared out one run every way it could be split (cubic: a 3 KB paste of blank
// lines held the tab for 4 s, 64,000 spaces for 1.5 s, measured in Chromium and WebKit). So no pattern has two optional
// runs side by side that can match the same characters, and a link's text may not hold `[` (the old `\[[^\]\n]+\]` could,
// restarted at each of 64,000 of them: 0.4 s in WebKit and in Firefox, 26 ms in Chromium; least of five runs on
// 2026-12-12). `\s` stays only where its run ends at the next character that isn't blank and can't start again (a
// marker's `\s+\S`, an underline's `\s*$`, `[;{}]\s*$`, a key's `(\s|$)`), in the fence's `[\s\S]`, and in a link's
// address, which stops at the next `](`, the start of the next link's address, so no two address scans overlap and an
// address may still hold brackets (`?filter[name]=x`, `?ids[]=1`, `http://[::1]/`, `/a[0]`): the old address `[^)\s]*`
// read on to the end of the post from each of 13,107 unclosed links (`[a](/` repeated: 164, 158 and 153 ms in Chromium,
// Firefox and WebKit, least of five runs, and 1.1 s in Python's re). A `[` inside an address starts a scan of link text,
// which runs to the next `[`, `]` or line end, so no two text scans overlap either, and each character is read at most
// once by each kind of scan: still linear.
// tests/test_text_detection.py times every one of them in a backtracking engine on the long runs it lists and on those
// it makes from its list of tokens and from the kinds of character the patterns themselves hold.

// Signs that rarely appear outside Markdown.
const MARKDOWN_STRONG = [
	/```[\s\S]*?```/,                                       // fenced code block
	/\[[^\[\]\n]+\]\((https?:\/\/|\/|#|\.\.?\/)(?:(?!\]\()[^)\s])*\)/,  // [link](url)
	/^[ \t]*(?:\|[ \t]*)?:?-{3,}:?[ \t]*(?:\|[ \t]*:?-{3,}:?[ \t]*)+(?:\|[ \t]*)?$/m,   // table separator row
	/(^|[\s(])\*\*\S(?:[^*\n]*\S)?\*\*/m,                   // **bold**
];
// Signs that code and configs share ('# comment', '- item'): two are needed,
// and none of the code hints below.
const MARKDOWN_WEAK = [
	/^#{1,6}\s+\S/m,
	/^[ \t]*[-*+]\s+\S/m,
	/^[ \t]*\d+\.\s+\S/m,
	/^[ \t]*>\s+\S/m,
	/`[^`\n]+`/,
	/^\S.*\n(={3,}|-{3,})\s*$/m,
];

function looksLikeCode(str) {
	return /^#!/.test(str)                                       // shebang
		|| /[;{}]\s*$/m.test(str)                                // statement / block ends
		|| (str.match(/^[ \t]*[\w.-]+:(\s|$)/gm) || []).length >= 2; // YAML-style keys
}

// How a text starts that is no Markdown, whatever signs it holds: a whole HTML page, which may hold some in a script or an
// example, and the output of git and diff, whose `-`, `+`, `>` and `#` lines are no lists, quotes and headings: `git diff` and `diff -r` (`diff -...`), a commit of `git show` or `git log`, a
// patch of `git format-patch`, the two file lines of a unified or a context diff, the first change of a plain `diff`.
const NO_MARKDOWN = /^\s*(?:<!doctype\s|<html[\s>]|diff -\S|commit [0-9a-f]{7,64}(?: \(.*\))?\n(?:author|merge): |from [0-9a-f]{40} |--- \S.*\n\+\+\+ \S|\*\*\* \S.*\n--- \S|\d+(?:,\d+)?[acd]\d+(?:,\d+)?\n[<>] )/i;
function isJSON(str) {
	try {
		return typeof JSON.parse(str) === 'object';
	} catch (e) {
		return false;
	}
}

// Markdown inside HTML (a report wrapped in <details>, a README with a tag at both ends): a fence, a heading, a list, a
// table or bold text after a blank line. The log in a <pre>, a style sheet and a script may hold such lines (`* {`), so
// where one of them is closed the text is HTML, and so is a whole page; but not where only code in a report names them.
function holdsMarkdown(str) {
	const text = str.replace(/^[ \t]*```[\s\S]*?^[ \t]*```|`[^`\n]*`/gm, '');
	return /\n[ \t]*\n(?:```|#{1,6} |[-*+] |1\. |\||\*\*)/.test(str) && !/<(?:!doctype|html|\/(?:pre|style|script))[\s>]/i.test(text);
}

function looksLikeMarkdown(str) {
	if (NO_MARKDOWN.test(str)) return false;
	const signs = MARKDOWN_STRONG.some((re) => re.test(str))
		|| (MARKDOWN_WEAK.filter((re) => re.test(str)).length >= 2 && !looksLikeCode(str));
	return signs && !isJSON(str);
}

// `renderHTML` and what it needs (`sanitize`, the Markdown renderers) are in render.js, loaded before this script.

// A post that sets its own colours (an inline style, a color or bgcolor
// attribute) or holds an inline SVG (black unless it says otherwise) was made
// for a light page. It keeps the light palette in the dark theme too
// (.own-colours in style.css).
const OWN_COLOURS = '[style*="color" i], [style*="background" i], [color], [bgcolor], svg';

// `trusted`, `id` and `ms`: renderHTML's, whether the post may keep raw HTML and pictures (the card's `view.trusted`), the
// post's id, which its ids and names are prefixed with, and how long its parse may run.
function buildTextElement(content, mode, trusted, id, ms) {
	if (mode === 'plain') {
		const pre = document.createElement('pre');
		pre.textContent = content;
		if (RTL_CAPABLE.test(content)) {
			pre.dir = 'auto';       // each line its own
			if (content.length > MIXED_MAX_PLAIN) pre.classList.add('break-anywhere');
		}
		return pre;
	}
	const div = document.createElement('div');
	if (mode !== 'html') {
		div.classList.add('markdown-body');
	}
	div.innerHTML = renderHTML(content, mode, trusted, id, ms);
	if (div.querySelector(OWN_COLOURS)) div.classList.add('own-colours');
	// Each block's direction, and the units and the bounds they are counted against: the comment above RTL_CAPABLE.
	if (mode !== 'html') {
		for (const block of div.children) if (RTL_CAPABLE.test(block.textContent)) block.dir ||= 'auto';    // raw HTML may say its own
	}
	const strayText = Array.from(div.childNodes).some((node) => node.nodeType === Node.TEXT_NODE && RTL_CAPABLE.test(node.data));
	const units = (mode !== 'html' && !strayText ? Array.from(div.children) : [div]).filter((unit) => RTL_CAPABLE.test(unit.textContent));
	const long = units.reduce((sum, unit) => sum + unit.textContent.length, 0) > MIXED_MAX_RENDERED;
	if (long) for (const unit of units) unit.classList.add('break-anywhere');
	return div;
}

// A pasted text is stored as `<id>.txt`; a text file keeps the name it was
// sent with (the `text` upload field).
function isPaste(message) {
	return !message.filename || message.filename === `${message.id}.txt`;
}

const MARKDOWN_NAME = /\.(md|markdown)$/i;       // uploadField sends such a file as text

// A named text file is shown by its name, which the sender chose: a Markdown
// file renders even when it holds only headings and paragraphs (a mode of its
// own: a line end is a space there, a line break in a paste, render.js), and
// code stays plain. Only a paste, where nothing else is known, is guessed from
// its content.
// Where raw HTML is kept (not `open`), a paste that starts with `<`, ends with
// `>` and isHTML takes is HTML, whatever Markdown signs it holds (a log in a
// <pre>, a page led by a comment), or Markdown when it holdsMarkdown. For every
// other paste, and every paste of an open board, whether it is Markdown is asked
// first: a README often starts with an HTML tag (`<h1 align="center">`) or a
// comment, and its signs (a strong one, or two weak ones and no code hint) say
// what it is.
// On an open board (`open`) any other paste that starts with `<` is taken for
// HTML without isHTML's parse, which is itself the browser's slow work on a
// hostile post (DOMParser alone: 13.7 s in Chromium 160 on `<p>`, 4,000
// `<b a=N>` left open and `<p>a`, 2026-12-13): its card shows the source, and
// the parse waits for Show Rendered, which reads it as HTML (PHP, XML,
// `<int> ...`, a comment and one heading too).
function detectTextMode(content, message, open) {
	if (message && !isPaste(message)) {
		if (MARKDOWN_NAME.test(message.filename)) return 'markdown-file';
		if (/\.html?$/i.test(message.filename)) return 'html';
		return 'plain';
	}
	if (!open && content.trimEnd().endsWith('>') && isHTML(content)) return holdsMarkdown(content) ? 'markdown' : 'html';
	if (looksLikeMarkdown(content)) return 'markdown';
	if (open ? content.trim().startsWith('<') : isHTML(content)) return 'html';
	return 'plain';
}

// The board's list, drawn; then its clock is the one drawn, which the poll
// compares, and the live dot pulses. A list that fails leaves both as they
// were, so the next poll tries again. With `limit`, the newest posts only
// (?limit=), the short list a poll asks for first: it sets neither the clock nor
// the pulse, has a poll's deadline, so that one that stalls holds little, and
// says nothing when it fails (but a 401), as the whole one follows and tells.
// An answer is dropped, whatever it is (a list, an error), once it can no longer
// change the page: once a 401 has locked the page (stopPolling: pollTimer is
// null from then until a login), or once a newer whole list was asked for
// (listSeq: a login in another tab fetches the list again, and the answer of one
// fetched before the browser had the session cookie, drawn logged out, must not
// land after it). A short list has no number of its own: it takes the newest
// whole one's as it is asked, so any asked for after it drops it. The check
// comes after every wait.
async function fetchMessages(limit) {
    const mine = limit ? listSeq : ++listSeq;
    const dropped = () => !pollTimer || listSeq > mine;
    let response;
    try {
        response = await fetchFresh(api(limit ? '/messages?limit=' + limit : '/messages'), limit ? POLL_TIMEOUT : LIST_TIMEOUT);
    } catch (e) {
        if (limit || dropped()) return;
        markFetchError(e);
        return;
    }
    if (dropped() || (limit && !response.ok && response.status !== 401)) return;
    if (response.status === 401) {   // drawn at once, a hold or not, as pollOnce's
        stopPolling();
        await takeDenial(response);
        setConnState('locked');
        renderLocked();
        return;
    }
    if (!response.ok) { markHttpError(response.status); return; }
    let result;
    try {
        result = await response.json();
    } catch (e) {
        if (limit || dropped()) return;
        setConnState('error', 'bad response');
        return;
    }
    if (dropped()) return;
    setConnState('live');   // the page's first poll fetches the list without the clock's poll, which says it too

    // The one place a list is handed over to be drawn (renderMessages draws
    // its first cards, the rest follow a chunk at a time), and never inside a
    // plugin action button's hold (runPluginAction): a list already on its way
    // when a tap opens one waits for it to end (a poll that finds one open
    // fetches none). The action's own refresh then polls again, and fetches the list
    // again when the board's clock moved after this poll read it.
    await actionHoldsEnded();
    if (dropped()) return;
    // Refresh board state from the response and re-skin the UI accordingly.
    takeBoardState(result);
    applyPermUI();
    renderMessages(result.messages, limit);
    // The clock is the whole list's alone: a poll after a short list alone
    // still fetches the whole one.
    if (limit) return;
    lastKnownUpdate = result.last_update;
    pulseLive();
}

// Rendered messages by id: an update only adds and removes what changed, so a
// playing video or a Show Raw toggle survives someone else posting, a login or
// logout in another tab, and a permission change.
const renderedMessages = new Map();

// A list is drawn from the top a part at a time, so a long board's first cards
// show without waiting for the rest: the first FIRST_CARDS new cards at once (or
// as many as MARKDOWN_MS lets), then, after each frame the browser draws, a chunk
// of about CHUNK_MS, each in a task of its own, so no chunk holds the page for
// long. A card already built is only put in place, so a list that comes while
// another is being drawn (a poll, a login in another tab) replaces it and starts
// again from the top: what ends up drawn is what drawing it whole would draw, in
// its order, and no card is built twice. Cards are put in the list's order from
// the top, a new one in front of the old card that sits at its place, and each
// chunk waits, like any draw of the list, while an action button's hold is open
// (runPluginAction).
//
// 12: the shortest card measured is 164 px tall with a 16 px gap (2026-12-09,
// a board shaped like the largest live one, at 390 and 1280 px), so 12 cards
// fill a screen 2,160 px tall (a 4K screen at 100%) even when every one is that
// short; at 390 px the list starts 431 px down (a private board, 2026-12-25), so
// a phone's first screen shows a card or two. At the median card's cost
// (0.4 ms in Chromium at 3x CPU) the 12 take about 5 ms; the first task as a
// whole, which also parses the list and lays the page out, took 61 to 90 ms at
// 3x CPU (Chromium, 6 runs).
const FIRST_CARDS = 12;
// 30 ms: a chunk builds no card once this has passed, so it runs over by one
// card at most; the slowest card measured took 10 ms in Chromium at 3x CPU
// (2 ms in WebKit at full speed), which keeps a chunk under 50 ms, a long task
// (the Long Tasks API's threshold): no chunk after the first was one, at 3x CPU
// on that board. Smaller chunks would add a frame's wait each for nothing the
// visitor sees: the cards they add are below the screen.
const CHUNK_MS = 30;
// 500 ms: how long a card's first drawing may parse its Markdown, as a stranger's post could make that run for seconds;
// a post past it shows its source, with Show Rendered (a click, there or on Copy, has no limit: the visitor asked).
// Real posts of 64 KiB took up to 106 ms on a fresh page in the three engines and 206 ms in Chromium at 6x CPU
// (2026-12-21); a dense table of 64 KiB takes the page about 500 ms as a whole. The first draw stops there too, and the
// chunks go on with the rest, so that several such posts are not one long hold.
const MARKDOWN_MS = 500;
let drawing = null;     // the list being drawn: { list, at, next, deleteDisplay, time }; null once it is all in place
let drawingLoop = false;    // whether drawRest is running: one at a time, however many lists come

function clearMessages() {
	drawing = null;
	renderedMessages.clear();
	document.getElementById('messages').innerHTML = '';
}

// With `limit` the list is a short one, which knows only the newest posts: it adds, on top, those that are newer than
// every card drawn (all of them on a page with none), and leaves the rest to the whole list, asked for next: which cards
// go, a post that came in below, the buttons of the cards there are. What was still being drawn goes on under them.
function renderMessages(list, limit) {
	const messagesDiv = document.getElementById('messages');
	if (limit) {
		const old = list.findIndex((m) => renderedMessages.has(m.id));
		list = [...(old < 0 ? list : list.slice(0, old)), ...(drawing ? drawing.list : [])];
	} else {
		const live = new Set(list.map((m) => m.id));
		for (const [id, entry] of renderedMessages) {
			if (!live.has(id)) {
				entry.el.remove();
				renderedMessages.delete(id);
			}
		}
	}
	drawing = { list: list, at: 0, next: messagesDiv.firstChild,
		// Every card has its Delete button; it shows where this visitor may delete, as of this answer.
		deleteDisplay: canDelete() ? '' : 'none',
		// A card's time, in the visitor's own locale and time zone, as of this answer: a formatter fixes the zone
		// when it is made, so a laptop that changes zone with the page open shows its new cards in the new one.
		// One per list, not toLocaleString per card, which makes such a formatter on every call (18.5 ms over 477
		// cards on the largest board, against 0.4 ms with one, measured 2026-12-09), with the same text.
		time: new Intl.DateTimeFormat([], { dateStyle: 'medium', timeStyle: 'short' }) };
	if (!drawCards(drawing, FIRST_CARDS, MARKDOWN_MS)) drawRest();
}

// Puts the cards of the list being drawn in place, in order from where it
// stands (`next` is the node the next card goes before), building each card not
// built yet, until `cards` cards have been built or `ms` have passed. True once
// the whole list is in place.
function drawCards(state, cards, ms) {
	const messagesDiv = document.getElementById('messages');
	const end = performance.now() + ms;
	while (state.at < state.list.length) {
		const message = state.list[state.at];
		let entry = renderedMessages.get(message.id);
		if (!entry) {
			if (cards === 0 || performance.now() >= end) return false;
			entry = buildMessage(message, state.time);
			renderedMessages.set(message.id, entry);
			cards--;
		} else {
			// A plugin reload, a login or logout in another tab, or a permission change can change a card's
			// buttons: redraw only its button span, so Show Raw, a playing video and the card itself stay.
			const key = JSON.stringify(message.buttons || []);
			if (key !== entry.buttonsKey) {
				drawPluginButtons(entry.pluginButtons, message);
				entry.buttonsKey = key;
			}
		}
		entry.deleteButton.style.display = state.deleteDisplay;
		drawFeatures(entry, message);
		if (entry.el === state.next) {
			state.next = state.next.nextSibling;
		} else {
			messagesDiv.insertBefore(entry.el, state.next);
			if (location.hash === '#' + entry.el.id) showLinked(entry.el);
		}
		state.at++;
	}
	drawing = null;
	return true;
}

// What the board's features add to a card, as of this list: its writer's name, the post it answers, its reactions, and for
// who may post Reply and ＋. Each part is made anew only when what it shows has changed, so a list that changes nothing in
// it leaves it alone (what ＋ has opened stays open), and is taken out when the feature is turned off.
function drawFeatures(entry, message) {
	const part = (name, shows, make) => {
		const key = JSON.stringify(shows || '');
		if (key === (entry.parts[name]?.key || '""')) return;
		entry.parts[name]?.el?.remove();
		entry.parts[name] = { key: key, el: shows ? make(shows) : null };
	};
	part('name', message.name, (name) => {
		const el = document.createElement('bdi');
		el.className = 'msg-name';
		el.textContent = name;
		entry.el.firstChild.prepend(inItsColour(el));        // the card's head line
		return el;
	});
	const content = entry.el.querySelector('.content-container');       // the first: no element of the post itself
	const buttons = entry.deleteButton.parentNode;
	part('answers', message.reply, (post) => {
		const el = document.createElement(post.text === null ? 'div' : 'a');
		el.className = 'answers';
		if (post.text !== null) el.href = '#message-' + post.id;       // goes there as any link to a card does (showLinked)
		el.append(...quoted(post));
		content.before(el);
		return el;
	});
	part('reply', has('replies') && canPost(), () => {
		const el = document.createElement('button');
		el.textContent = 'Reply';
		el.onclick = () => {
			// What the line above the box says, as near to the server's words (quote() in app.py) as the card allows: of a
			// pasted text its first line as shown (as typed where it shows a picture alone), of anything else its file's name;
			// and the name the card shows now.
			const text = message.type === 'text' && isPaste(message) ? firstLine(content.innerText.trim() || message.content) : message.filename;
			setReply({ id: message.id, name: entry.parts.name?.el?.textContent, text: text });
			document.getElementById('messageForm').scrollIntoView({ block: 'nearest' });
			document.getElementById('message').focus({ preventScroll: true });
		};
		buttons.querySelector('.copy-button').before(el);
		return el;
	});
	const may = has('reactions') && canPost();
	// What has the focus in the reactions may be made anew below: the emoji it stands for, or '' on ＋.
	const held = entry.parts.reactions?.el?.contains(document.activeElement) ? document.activeElement.value : null;
	part('reactions', (may || message.reactions) && { may: may }, () => {
		const el = reactionRow(entry, may);
		buttons.prepend(el);
		return el;
	});
	// Each emoji given, with how many gave it, and whether this browser is one of them.
	const mine = myMark();
	const given = message.reactions?.map(({ emoji, by }) => [emoji, by.length, by.includes(mine)]);
	part('given', given && { may: may, all: given }, ({ all }) => {
		const el = document.createElement('span');
		el.className = 'given';
		el.append(...all.map(([emoji, count, own]) => reactionButton(emoji, `${emoji} ${count}`, own, may)));
		entry.parts.reactions.el.prepend(el);
		return el;
	});
	if (held !== null && document.activeElement === document.body) keepFocus(entry.parts.reactions.el, held);
}

// The focus stays in the reactions when what had it is made anew, or goes: on the same emoji's button, else on ＋.
function keepFocus(row, emoji) {
	(row?.querySelector(`.given [value="${emoji}"]`) || row?.querySelector('[aria-expanded]'))?.focus({ preventScroll: true });
}

// ===========================================================================
// Reactions: a button for each emoji a post has been given, with how many gave
// it, and ＋, which opens all that can be given (REACTIONS in app.py), inside
// the card, as a card cuts what hangs over its edge. A tap gives one, or takes
// one's own back. Who may not post sees them and can't tap.
// ===========================================================================
// Who gives them: what this browser made up for itself, for this board alone, so nobody can tell it is the same one on
// another board, and takes a reaction back only for who has it. The list shows its mark instead, which the server says
// with each reaction it takes: this browser knows its own by that, and a page over plain HTTP can't work it out.
const MARK_KEY = 'wpaste-reacts-mark:' + BOARD;
let reactsMark = '';
function myMark() {
	try { reactsMark = localStorage.getItem(MARK_KEY) || reactsMark; } catch (e) { /* storage blocked: as long as the page */ }
	return reactsMark;
}
function keepMark(mark) {
	reactsMark = mark;
	try { localStorage.setItem(MARK_KEY, mark); } catch (e) { /* storage blocked */ }
}
let reactsAs = '';
function whoReacts() {
	const key = 'wpaste-reacts-as:' + BOARD;
	try { reactsAs = localStorage.getItem(key) || reactsAs; } catch (e) { /* storage blocked: as long as the page */ }
	if (!reactsAs) {
		// Not crypto.randomUUID, which a page over plain HTTP doesn't have.
		const bytes = crypto.getRandomValues(new Uint8Array(16));
		reactsAs = btoa(String.fromCharCode(...bytes)).slice(0, 22).replace(/\+/g, '-').replace(/\//g, '_');
		try { localStorage.setItem(key, reactsAs); } catch (e) { /* storage blocked */ }
	}
	return reactsAs;
}

function reactionButton(emoji, says, mine, may) {
	const el = document.createElement(may ? 'button' : 'span');
	el.className = 'reaction';
	el.textContent = says;
	if (may) el.value = emoji;
	if (may) el.setAttribute('aria-pressed', String(mine));
	return el;
}

// How long a tap that may be the second of a double one is not taken: 500 ms is Windows' default double-click time;
// Android's double-tap timeout is 300 ms.
const ACTION_HOLD_MS = 500;

// Where the opening scrolled the page, something else stands where ＋ did, an emoji or the card's Delete, and the second tap
// of a double tap would press it: until then no tap on the list counts, nor on the board's strip. So too on a page
// reached from this site, from the start of its loading: the second tap of a double tap on a line of the list of boards
// may land on what this page draws there, a Delete or Log out, and a phone may not count it as a second one (Delete,
// below). A key's click has no `detail`: it goes to what has the focus, however far the page has scrolled.
let scrolledUntil = document.referrer.startsWith(location.origin + '/') ? ACTION_HOLD_MS : 0;
for (const id of ['messages', 'boardContext']) document.getElementById(id)?.addEventListener('click', (e) => {
	if (!e.detail || performance.now() >= scrolledUntil) return;
	e.preventDefault();
	e.stopPropagation();
}, true);

function reactionRow(entry, may) {
	const row = document.createElement('div');
	row.className = 'reactions';
	if (!may) return row;
	const more = document.createElement('button'), all = document.createElement('div');
	more.className = 'reaction';
	more.textContent = '＋';
	more.setAttribute('aria-label', 'React');
	more.setAttribute('aria-expanded', 'false');
	all.className = 'all';
	const open = (yes) => {
		all.replaceChildren(...(yes ? document.body.dataset.reactions.split(' ') : []).map((emoji) => {
			const given = row.querySelector(`.given [value="${emoji}"]`);
			return reactionButton(emoji, emoji, given?.getAttribute('aria-pressed') === 'true', true);
		}));
		more.setAttribute('aria-expanded', String(yes));
		if (!yes) return;
		const from = scrollY;
		all.scrollIntoView({ block: 'nearest' });         // at the screen's end it would open unseen
		if (scrollY !== from) scrolledUntil = performance.now() + ACTION_HOLD_MS;
	};
	row.append(more, all);
	row.onclick = (e) => {
		const el = e.target.closest('button');
		if (el === more) open(!all.firstChild);
		else if (el) react(entry, row, el, () => open(false));
	};
	return row;
}

// The tapped one shows at once what it will be; nothing else changes and nothing moves before the hold is over (holdTap),
// so a double tap is one, and no neighbour comes under its second tap. The list that follows brings the count.
function react(entry, row, el, ended) {
	const on = el.getAttribute('aria-pressed') !== 'true';
	el.setAttribute('aria-pressed', String(on));
	const body = new FormData();
	for (const [field, value] of Object.entries({ emoji: el.value, on: on ? '1' : '0', me: whoReacts() })) body.append(field, value);
	let taken = false;
	const focused = document.activeElement === el;      // the row takes no focus while it is held (inert)
	holdTap(row, api('/react/' + entry.message.id), body, async (response) => {
		const answer = await response.json().catch(() => ({}));
		taken = response.ok;
		if (!taken) showToast(answer.error || 'Action failed');
		else if (answer.mark) keepMark(answer.mark);
	}, () => {
		ended();
		if (!taken) el.setAttribute('aria-pressed', String(!on));
		if (focused && document.activeElement === document.body) keepFocus(row, el.value);
	});
}

// The card a link names (`#message-<id>`; the ids are /message's answer), once it is in place: scrolled to, marked for
// a moment (.linked in style.css) and given the focus when nothing has it, so that Tab goes on from there. The
// browser's own jump came at the load, before there was a card. The cards and pictures above it take their real heights
// only as they are drawn and loaded, and not every Safari keeps the scroll on what is in view meanwhile, so the page
// goes to the card again each time the list's height changes, until the address names another place or the visitor
// sends something (upload), presses a Show Raw or scrolls: the scroll is then not where this left it (to a pixel, as a
// browser may round it). Until the next go-to the page stays at least as tall as that scroll needs (its min-height), so
// a list that gets shorter moves nothing, and every move is the visitor's. The browsers that do keep the scroll are
// told not to for as long: what they keep in view need not be that card.
let leaveLinked = () => {};     // ends the hold on the card a link named last
// The visitor is done with a linked post, by a send, a Show Raw (its button stays, so the page scrolls) or a scroll of
// their own: its hold ends, and the address lets go of it, or every reload of the tab would jump back to it. An address
// that names another place ends the hold without this.
function letLinkedGo() {
	leaveLinked();
	if (location.hash.startsWith('#message-')) history.replaceState(history.state, '', location.pathname + location.search);
}
function showLinked(card) {
	leaveLinked();
	const page = document.documentElement;
	const named = () => location.hash === '#' + card.id;
	let at = null;
	const go = () => {
		if (!named()) return;       // the hold has been left, or is about to be (hashchange)
		if (at === null && document.activeElement === document.body) {
			card.tabIndex = -1;
			card.focus({ preventScroll: true });
		}
		page.style.minHeight = '';
		card.scrollIntoView();
		at = scrollY;
		page.style.minHeight = at + innerHeight + 'px';
	};
	// Each report is answered twice, at once and two frames on. A go-to changes which cards are near the screen, and WebKit
	// draws or skips them (content-visibility) late in the next frame: a card drawn for a moment can take its height and
	// give it back between two reports, so that the list is as tall as last reported, nothing more is said, and the linked
	// card has moved. Two frames on, that has settled, and a scroll of the visitor's own has been heard first. Going to
	// the card at every card drawn or skipped instead never ends there: each go-to has WebKit skip and draw some anew.
	const hold = new ResizeObserver(() => {
		go();
		requestAnimationFrame(() => requestAnimationFrame(go));
	});
	const moved = () => {
		if (at === null || Math.abs(scrollY - at) <= 1) return;
		if (named()) letLinkedGo(); else leaveLinked();    // else another `#` was followed in this very frame: it stays
	};
	leaveLinked = () => {
		hold.disconnect();
		window.removeEventListener('scroll', moved);
		page.style.overflowAnchor = page.style.minHeight = '';
	};
	// Off and on again after the next frame, as pulseLive does: a card linked before is ringed again.
	card.classList.remove('linked');
	afterNextFrame().then(() => card.classList.add('linked'));
	page.style.overflowAnchor = 'none';
	hold.observe(card.parentNode);
	window.addEventListener('scroll', moved);
}
// A link to another post of this board, followed on the open page (one in a post, say).
window.addEventListener('hashchange', () => {
	leaveLinked();
	const entry = renderedMessages.get(location.hash.replace('#message-', ''));
	if (entry) showLinked(entry.el);
});

// The rest of the list being drawn, a chunk after each frame, until it is all
// in place. One loop, which reads `drawing` at each step: a newer list
// (renderMessages) takes the place of the one being drawn and the loop goes on
// with it, so at most one wait is ever pending and a list that was replaced is
// held by nothing (a page in a background tab draws no frames, so its wait
// lasts until the tab is shown, and a list kept by each wait would pile up
// meanwhile). The locked panel (clearMessages) ends it.
async function drawRest() {
	if (drawingLoop) return;
	drawingLoop = true;
	try {
		while (drawing) {
			await afterNextFrame();
			await actionHoldsEnded();
			if (drawing) drawCards(drawing, Infinity, CHUNK_MS);
		}
	} finally {
		drawingLoop = false;
	}
}

// Resolves once the browser has drawn its next frame: a timer set in a frame's
// own callback runs after that frame is drawn.
function afterNextFrame() {
	return new Promise((resolve) => requestAnimationFrame(() => setTimeout(resolve, 0)));
}

// The link that saves a post's file.
function fileLink(message) {
	const a = document.createElement('a');
	a.href = message.content;
	a.textContent = message.filename || 'Download File';
	a.download = '';
	return a;
}

// One message card. `view` is what the content area shows right now (Show Raw
// swaps it); Copy works from the message itself, never from the rendering.
// On a board anyone may post to (openBoard, read as the card is built: a card
// keeps it until the page reloads, or until a 401 clears the list; cards are
// not built again when the board's permission changes) nothing parses a
// post's raw HTML until a click: an HTML post shows its source, Show Rendered
// renders it (and a hostile one then holds the tab: the visitor asked), and
// Markdown shows raw HTML as text, Show Rendered too. Nor is anything fetched
// that a post's text names: a picture there is a link to it, before a click
// and after (`view.trusted`, which Copy's rendering follows).
function buildMessage(message, time) {
	const messageElement = document.createElement('div');
	messageElement.classList.add('message');
	messageElement.id = `message-${message.id}`;
	messageElement.dataset.id = message.id;

	const contentContainer = document.createElement('div');
	contentContainer.classList.add('content-container');

	const open = openBoard();
	const textMode = message.type === 'text' ? detectTextMode(message.content, message, open) : 'plain';
	const view = { el: null, mode: open && textMode === 'html' ? 'plain' : textMode, trusted: !open };

	if (message.type === 'text') {
		if (!isPaste(message)) {
			const textName = document.createElement('p');
			textName.textContent = message.filename;
			contentContainer.appendChild(textName);
		}
		try {
			view.el = buildTextElement(message.content, view.mode, view.trusted, message.id, MARKDOWN_MS);
		} catch (e) {
			// Rendering can throw: markdown-it may not have loaded (an old browser, a blocked file), and anyone may post to
			// a public board (a parse that ran past MARKDOWN_MS, a paragraph of too many parts; marked, before 2026-12-12,
			// overflowed its stack on 20,000 nested `> `). That one card shows its source, with Show Rendered; the
			// others, and the draw, go on (a throw here, among the first FIRST_CARDS new cards, left the whole list
			// undrawn and every poll fetched it again; a later one stopped the cards after it until the list changed).
			console.error('Showing a post as plain text, its rendering failed:', e);
			view.mode = 'plain';
			view.el = buildTextElement(message.content, 'plain');
		}

	} else if (message.type === 'image') {
		if (message.filename && message.filename !== 'image.png') {
			const imgName = document.createElement('p');
			imgName.textContent = message.filename;
			contentContainer.appendChild(imgName);
		}
		const img = document.createElement('img');
		img.loading = 'lazy';	// fetched as it nears the viewport: a long board opens without fetching every picture
		// One this browser can't draw (HEIC, TIFF, a camera's raw file) is a file to it: its link, as a file post's.
		img.onerror = () => { view.el = fileLink(message); contentContainer.replaceChildren(view.el); };
		img.src = message.content;
		img.alt = message.filename || 'Picture';
		img.style.maxWidth = '100%';
		view.el = img;

	} else if (message.type === 'video') {
		if (message.filename) {
			const videoName = document.createElement('p');
			videoName.textContent = message.filename;
			contentContainer.appendChild(videoName);
		}
		const video = document.createElement('video');
		// Asks for its length and size until played, not the whole file. Measured 2026-12-09: Chromium fetched only
		// that already (this changes nothing there); Playwright's WebKit 27.2 fetched the whole file (26.9 MB) with
		// it set; real Safari not checked. Kept as asked for.
		video.preload = 'metadata';
		video.src = message.content;
		video.controls = true;
		video.style.maxWidth = '100%';
		// One this browser can't play keeps its player, which says nothing and saves nothing: its file's link under it.
		video.addEventListener('error', () => contentContainer.appendChild(fileLink(message)), { once: true });
		view.el = video;

	} else if (message.type === 'file') {
		// The server keeps an SVG as a file (its image check doesn't know
		// SVG). Shown as an image, it runs no script; the download stays.
		// On an open board only the download: drawing one takes the browser
		// as long as its maker likes, in every visitor's tab, with no click
		// (as raw HTML there, above). The server sends it there as a plain
		// download too (send_post_file).
		if (!open && /\.svg$/i.test(message.filename || '')) {
			const svg = document.createElement('img');
			svg.loading = 'lazy';
			svg.src = message.content;
			svg.alt = message.filename;
			contentContainer.appendChild(svg);
		}
		view.el = fileLink(message);

	} else {
		console.error('Unknown message type:', message.type);
		const pre = document.createElement('pre');
		pre.textContent = 'Unknown message type';
		view.el = pre;
	}
	contentContainer.appendChild(view.el);
	messageElement.appendChild(contentContainer);

	const meta = document.createElement('div');
	meta.classList.add('message-meta');
	const typeTag = document.createElement('span');
	typeTag.classList.add('msg-type');
	typeTag.textContent = message.type;
	const timeTag = document.createElement('span');
	timeTag.classList.add('msg-time');
	timeTag.textContent = time.format(new Date(message.timestamp * 1000));
	meta.appendChild(typeTag);
	meta.appendChild(timeTag);
	messageElement.insertBefore(meta, messageElement.firstChild);

	const buttonsContainer = document.createElement('div');
	buttonsContainer.classList.add('buttons-container');

	const copyButton = document.createElement('button');
	copyButton.textContent = 'Copy';
	copyButton.classList.add('copy-button');
	copyButton.onclick = function() { copyMessage(message, view); };
	buttonsContainer.appendChild(copyButton);

	const copyLinkButton = document.createElement('button');
	copyLinkButton.textContent = 'Copy Links';
	copyLinkButton.classList.add('copy-link-button');
	copyLinkButton.onclick = function() {
		const url = messageRawUrl(message);
		if (!url) { showToast('No link available'); return; }
		copyLinkToClipboard(url, contentContainer, view);
	};
	buttonsContainer.appendChild(copyLinkButton);

	// The buttons plugins give this post (the server computed them, with this visitor's permission applied).
	const pluginButtons = document.createElement('span');
	pluginButtons.classList.add('plugin-buttons');
	drawPluginButtons(pluginButtons, message);
	buttonsContainer.appendChild(pluginButtons);

	// Shown only where the viewer may delete: renderMessages sets that on every
	// list it draws, so a login or a permission change never redraws the card.
	const deleteButton = document.createElement('button');
	deleteButton.textContent = 'Delete';
	deleteButton.classList.add('delete-button');
	// The second press of a double click deletes nothing: the first may have brought another card under it (a double click
	// on Delete took two posts), and one on a line of the list of boards lands here on the board it led to.
	deleteButton.onclick = function(e) { if (e.detail < 2) deleteMessage(message.id); };
	buttonsContainer.appendChild(deleteButton);

	if (textMode !== 'plain') {
		const showRawButton = document.createElement('button');
		showRawButton.textContent = view.mode === 'plain' ? 'Show Rendered' : 'Show Raw';
		showRawButton.classList.add('show-raw-button');
		messageElement.setAttribute('data-show-raw', view.mode === 'plain' ? 'true' : 'false');

		// Both are kept once built: Firefox first draws a picture that is built anew with no height, though it has loaded it.
		const built = { [view.mode]: view.el };
		showRawButton.onclick = function() {
			const isCurrentlyRaw = view.mode === 'plain';
			const newMode = isCurrentlyRaw ? textMode : 'plain';
			const newElement = built[newMode] ||= buildTextElement(message.content, newMode, view.trusted, message.id);
			const stood = showRawButton.getBoundingClientRect().top;
			letLinkedGo();
			contentContainer.style.marginBottom = '';
			contentContainer.replaceChild(newElement, view.el);
			view.el = newElement;
			view.mode = newMode;
			messageElement.setAttribute('data-show-raw', isCurrentlyRaw ? 'false' : 'true');
			showRawButton.textContent = isCurrentlyRaw ? 'Show Raw' : 'Show Rendered';
			// Out of the page, one that plays by itself has stopped, and may have no button to start it again.
			for (const video of newElement.querySelectorAll('video[autoplay]')) video.play().catch(() => {});
			// Pressed by a key, from further up the page: nothing in view has moved. (Two heights: Safari's innerHeight may
			// shrink as the page is zoomed by a pinch, and the other is without what its folded toolbar leaves free.)
			if (stood >= Math.max(innerHeight, document.documentElement.clientHeight)) return;
			// The button stands under the post, whose height has changed: the page scrolls by as much, so that it is where it
			// was pressed. The cards that this brings into view above are laid out first: one never drawn counts as 1000 px
			// (.message in style.css), and would move the button again as it is drawn (in Playwright's WebKit 27.2; the others
			// keep in place what is on the screen). At its top the page can't scroll back any further: the rest of what the
			// post lost stays as room below it.
			const moved = () => showRawButton.getBoundingClientRect().top - stood;
			scrollBy(0, moved());
			let above = messageElement;
			while ((above = above.previousElementSibling) && above.getBoundingClientRect().bottom > 0) {
				above.style.contentVisibility = 'visible';
				scrollBy(0, moved());
			}
			if (moved() < 0) contentContainer.style.marginBottom = -moved() + 'px';
		};

		buttonsContainer.appendChild(showRawButton);
	}

	messageElement.appendChild(buttonsContainer);
	return { el: messageElement, message: message, view: view, deleteButton: deleteButton,
		pluginButtons: pluginButtons, buttonsKey: JSON.stringify(message.buttons || []), parts: {} };
}

// ===========================================================================
// Plugin buttons: a page button opens the plugin's page for the post in a new
// tab; an action button posts to it and the board refreshes. Labels are set as
// text, never as HTML.
// ===========================================================================
function pluginUrl(button, id) {
	return api('/p/' + encodeURIComponent(button.plugin) + '/' + encodeURIComponent(id));
}

function drawPluginButtons(container, message) {
	container.replaceChildren();
	for (const b of message.buttons || []) {
		let el;
		if (b.kind === 'page') {
			el = document.createElement('a');
			el.href = pluginUrl(b, message.id) + (b.value != null ? '?value=' + encodeURIComponent(b.value) : '');
			el.target = '_blank';
			el.rel = 'noopener';
		} else if (b.kind === 'action') {
			el = document.createElement('button');
			el.type = 'button';
			el.onclick = function() { runPluginAction(el, b, message.id); };
		} else {
			continue;
		}
		el.classList.add('plugin-button');
		el.textContent = b.label;
		container.appendChild(el);
	}
}

// An action button's hold lasts from the tap until its POST has answered and
// at least ACTION_HOLD_MS has passed. The card's plugin buttons ignore taps
// for that long (their row is inert, the tapped one shows it), so a double tap
// runs the action once even when the answer comes back at once (a few ms on a
// LAN), and one that slips onto the next option sends no second answer. And while any
// hold is open the board isn't redrawn (a poll fetches no list, and
// fetchMessages waits for actionHoldsEnded before it draws one already on its
// way): a redraw could put another button under the second tap (the action's
// new reply card pushes the tapped card down, or the card's row is drawn anew
// with a button that takes taps). The one exception is a board that answers
// 401, cleared at once for its locked panel. When the hold ends the board
// refreshes, whatever the answer was: every answer of an action moves the
// board's clock, since it may have stored before it failed. But not once a 401
// has stopped polling: the page then waits for a login, which starts it again, and
// a refresh would draw a list and say "live" while nothing polls again.
//
// ACTION_TIMEOUT bounds the wait for the answer (for its headers alone where
// it is a plugin's, whose body is never read). An action is plugin code the
// visitor waits on: one that stores a paste answers in a few ms, and the
// README asks writers to answer well within 30 s. A tap still unanswered by then is a hung action or a POST lost with the
// device's connection, which fetch sets no deadline for: the button would stay
// disabled and the board undrawn. So it counts as no answer (NO_ANSWER, which
// holds for one that succeeds later too): its hold ends and the board redraws
// again.
const ACTION_TIMEOUT = 30000;
const actionHolds = new Set();      // the holds open now; a hold leaves it however it ends

// Resolves once no hold is open, one that opens while it waits included.
async function actionHoldsEnded() {
	while (actionHolds.size) await Promise.allSettled(actionHolds);
}

function runPluginAction(el, button, id) {
	const body = new FormData();
	if (button.value != null) body.append('value', button.value);
	if (has('names')) body.append('name', yourName.value);
	el.disabled = true;
	holdTap(el.parentNode, pluginUrl(button, id), body,
		(response) => showToast(response.ok ? 'Sent' : 'Action failed'),        // what it posted may be off screen
		() => { el.disabled = false; });
}

// What a tap on one of a card's buttons POSTs, under a hold (above): `row`, the buttons beside it, takes no tap
// meanwhile. `answered` is handed the server's answer when there is one but a 401, and `ended` is called as the hold ends.
function holdTap(row, url, body, answered, ended) {
	row.inert = true;
	const minimum = new Promise(resolve => setTimeout(resolve, ACTION_HOLD_MS));
	const ctrl = new AbortController();
	const deadline = setTimeout(() => ctrl.abort(), ACTION_TIMEOUT);
	const hold = fetch(url, { method: 'POST', headers: OURS, body: body, signal: ctrl.signal })
		.then(response => {
			if (response.status === 401) openLoginModal(BOARD, BOARD_DISPLAY);
			else if (unanswered(response.status)) throw new Error('HTTP ' + response.status);
			else return answered(response);
		})
		.catch(error => { console.error('Error:', error); showToast(NO_ANSWER); lookAfresh(); })
		.finally(() => clearTimeout(deadline))
		.then(() => minimum);
	actionHolds.add(hold);
	hold.finally(() => {
		actionHolds.delete(hold);
		row.inert = false;
		ended();
		if (pollTimer) checkForUpdates();
	});
}

// ===========================================================================
// Clipboard
//
// Text goes through execCommand('copy') with our own copy-event data: unlike
// navigator.clipboard it also works over plain HTTP (a LAN address), and it
// sets plain text and HTML in one go. Only images need navigator.clipboard.
// The hidden textarea it selects holds one character, never the text: the copy event sets every format from
// `pendingCopy` and calls `preventDefault`, so what the textarea holds is never copied. A textarea that holds the whole
// text has the browser lay out its lines at each Copy: with the post alone on a board (32,000 lines of `a`, best of
// three, 2026-12-12) `copyFormats` took 82 ms in Chromium 160, 109 in Playwright's WebKit 27.2 and 38 in Firefox 162,
// against 0 with one character, and 8,000 lines took 22, 28 and 10: about in proportion to the lines. The selection
// stays because WebKit's `execCommand('copy')` returns false with nothing selected, though the copy event fires (it
// returns true with one character selected; Chromium and Firefox return true either way; real Safari was not checked).
// In Chromium a listener that sets no data but prevents the default leaves the clipboard as it was, and one that sets
// the data and does not prevent the default copies the selection, `x`.
// ===========================================================================
let pendingCopy = null;      // formats for the copy event copyFormats() fires

function copyFormats(formats) {
	const previous = document.activeElement;
	// One character selected: with nothing selected WebKit's execCommand returns false (above).
	const ta = document.createElement('textarea');
	ta.value = 'x';
	ta.setAttribute('readonly', '');
	ta.style.position = 'fixed';
	ta.style.opacity = '0';
	document.body.appendChild(ta);
	ta.select();
	pendingCopy = formats;
	let ok = false;
	try {
		ok = document.execCommand('copy');
	} catch (e) {
		ok = false;
	}
	pendingCopy = null;
	ta.remove();
	if (previous && previous.focus) previous.focus({ preventScroll: true });      // the linked card may be far away
	return ok;
}

// What Copy puts on the clipboard: a text message's original text (plus its
// rendering as HTML while rendered), or a link to anything else.
function messageFormats(message, view) {
	if (message.type === 'text') {
		const formats = { 'text/plain': message.content };
		if (view.mode !== 'plain') formats['text/html'] = renderHTML(message.content, view.mode, view.trusted, message.id);
		return formats;
	}
	return { 'text/plain': messageRawUrl(message) || '' };
}

function copiedLabel(message) {
	return message.type === 'text' ? 'Text copied to clipboard!' : 'Link copied to clipboard!';
}

// Whether Copy on this card copies a picture: it shows one, and the page may use the clipboard (HTTPS). Else it is the
// link, as for any other file.
function copiesPicture(view) {
	return view.el instanceof HTMLImageElement && typeof ClipboardItem !== 'undefined' && !!navigator.clipboard;
}

// The clipboard is asked for in the tap itself and the picture follows as a promise: Safari refuses a page that asks once
// the tap is over, after a fetch, say (webkit.org/blog/10855; Playwright's WebKit lets it, real Safari was not checked).
// For the same reason a refusal is not followed by a copy of the link: it says which button copies that.
async function copyMessage(message, view) {
	if (!copiesPicture(view)) {
		showToast(copyFormats(messageFormats(message, view)) ? copiedLabel(message) : 'Copy failed');
		return;
	}
	try {
		await navigator.clipboard.write([new ClipboardItem({ 'image/png': pngOf(view.el) })]);
		showToast('Image copied to clipboard!');
	} catch (e) {
		console.error('A picture could not be copied:', e);
		showToast('The picture could not be copied. Copy Links copies its link.');
	}
}

// The picture a card shows, drawn again as a PNG, the one kind of picture that every browser's clipboard takes.
async function pngOf(img) {
	img.loading = 'eager';       // one that has not been near the screen has not been fetched yet
	await img.decode();
	const canvas = document.createElement('canvas');
	canvas.width = img.naturalWidth;
	canvas.height = img.naturalHeight;
	canvas.getContext('2d').drawImage(img, 0, 0);
	return new Promise((resolve, reject) => canvas.toBlob((png) => png ? resolve(png) : reject(new Error('no PNG')), 'image/png'));
}

function absoluteUrl(pathOrUrl) {
	if (/^https?:\/\//i.test(pathOrUrl)) return pathOrUrl;
	return window.location.origin + (pathOrUrl.startsWith('/') ? pathOrUrl : '/' + pathOrUrl);
}

function messageRawUrl(message) {
	if (message.type === 'text') {
		return absoluteUrl(api('/text/' + message.id));
	}
	if (message.type === 'image' || message.type === 'video' || message.type === 'file') {
		return absoluteUrl(message.content);
	}
	return null;
}

function showRawLinkFallback(url, contentContainer, view) {
	showToast('Clipboard unavailable — copy the link below');
	const pre = document.createElement('pre');
	pre.classList.add('raw-link');
	pre.textContent = url;
	if (view.el && view.el.parentNode === contentContainer) {
		contentContainer.replaceChild(pre, view.el);
	} else {
		contentContainer.prepend(pre);
	}
	view.el = pre;
}

function copyLinkToClipboard(url, contentContainer, view) {
	if (copyFormats({ 'text/plain': url })) {
		showToast('Link copied to clipboard!');
	} else {
		showRawLinkFallback(url, contentContainer, view);
	}
}

// True when focus is in any editable field (the compose box, the board name
// box, a TOTP/code input, etc.) — those should keep native copy/paste. A file
// picker, which keeps the focus after a pick, has none.
function inEditableField() {
	return isEditable(document.activeElement);
}

// The setup, login or Settings dialog is over the page: while it is shown, a paste, a drop or a Ctrl+C with nothing
// selected posts to and copies from nothing behind it (a paste into its own field is the field's).
function modalOpen() {
	return !document.getElementById('modal').hidden;
}

function isEditable(el) {
	return !!el && (el.matches('input:not([type=file]), textarea') || el.isContentEditable);
}

document.addEventListener('copy', function(e) {
	if (pendingCopy) {                 // fired by copyFormats()
		for (const [type, data] of Object.entries(pendingCopy)) {
			e.clipboardData.setData(type, data);
		}
		e.preventDefault();
		return;
	}
	if (modalOpen() || inEditableField() || window.getSelection().toString().trim()) {
		return;
	}
	// Nothing selected: copy the newest message, as its Copy button would.
	const newest = document.querySelector('#messages > .message');
	const entry = newest && renderedMessages.get(newest.dataset.id);
	if (!entry) {
		return;
	}
	e.preventDefault();
	if (copiesPicture(entry.view)) {
		copyMessage(entry.message, entry.view);
		return;
	}
	for (const [type, data] of Object.entries(messageFormats(entry.message, entry.view))) {
		e.clipboardData.setData(type, data);
	}
	showToast(copiedLabel(entry.message));
});

function showToast(message) {
	const toast = document.createElement('div');
	toast.textContent = message;
	toast.className = 'toast';
	document.getElementById('toasts').appendChild(toast);
	setTimeout(() => {
		toast.remove();
	}, 3000);
}

// ===========================================================================
// Paste / drag-drop (respect post permission; prompt login when blocked)
// ===========================================================================
// One paste or drop makes one upload: the files if there are any (that are
// meant: a paste says), otherwise the plain text (a rich copy also carries an
// HTML twin of the same text).
function postTransfer(transfer, files = transfer.files) {
	const formData = new FormData();
	if (files.length) {
		for (const file of files) formData.append(uploadField(file), file);
	} else {
		const text = transfer.getData('text/plain') || transfer.getData('text/html');
		if (!text.trim()) return;
		formData.append('message', text);
	}
	upload(formData);
}

// Whether a paste into the text box is for the board, not for the box: it holds files, and no text but their names, which
// a file manager copies beside them. Text copied in Word or Excel comes with a picture of itself: that text is for the box.
function pastesFiles(transfer) {
	const files = Array.from(transfer.files);
	const lines = transfer.getData('text/plain').split(/[\r\n]+/).filter((line) => line.trim());
	return files.length > 0 && lines.every((line) => files.some((file) => line.trim().endsWith(file.name)));
}

// Whether the text of a paste is what was copied, though a picture comes with it, as it does from Excel and Word: their
// HTML holds the text too. That of a picture copied in a browser is an <img> alone, though Firefox gives the picture's
// address as text beside it; a file manager gives no HTML.
function pastesText(transfer) {
	const html = new DOMParser().parseFromString(transfer.getData('text/html'), 'text/html');
	return !!transfer.getData('text/plain').trim() && !!html.body.textContent.trim();
}

document.body.addEventListener('paste', function(e) {
	const inTextBox = document.activeElement === document.getElementById('message');
	if (modalOpen() || (inEditableField() && !(inTextBox && pastesFiles(e.clipboardData)))) {
		return;   // let the focused field (compose, board name, TOTP code…) paste normally
	}
	if (!canPost()) return;
	e.preventDefault();
	postTransfer(e.clipboardData, pastesText(e.clipboardData) ? [] : e.clipboardData.files);
});

// Whether what is dragged is the page's own, which is no post: a link pressed as the mouse moves a few pixels is a drag to
// the browser. Heard from the dragged element itself, a drag's end comes even when that has left the page meanwhile. Not a
// mark on what is dragged: WebKit then leaves a link's text and a picture's file out of it, for any other window too.
let ownDrag = false;
document.addEventListener('dragstart', function(e) {
	ownDrag = true;
	e.target.addEventListener('dragend', function() { ownDrag = false; }, { once: true });
});

// Words or a link dragged onto a field are the field's, where the browser puts them if the page leaves the drag alone.
function draggedToField(e) { return isEditable(e.target) && !e.dataTransfer.types.includes('Files'); }

// The element under a dragged file is marked (.drag-over, a colour per scheme).
document.body.addEventListener('dragover', function(e) {
	if (draggedToField(e)) return;
	e.preventDefault();
	e.stopPropagation();
	e.target.classList.add('drag-over');
});

document.body.addEventListener('dragenter', function(e) {
	if (draggedToField(e)) return;
	e.preventDefault();
	e.stopPropagation();
	e.target.classList.add('drag-over');
});

document.body.addEventListener('dragleave', function(e) {
	e.preventDefault();
	e.stopPropagation();
	e.target.classList.remove('drag-over');
});

document.body.addEventListener('drop', function(e) {
	e.target.classList.remove('drag-over');
	if (draggedToField(e)) return;
	e.preventDefault();
	e.stopPropagation();
	// After preventDefault: else the browser opens a dropped file, or in Firefox a link, in the page's place.
	if (modalOpen() || ownDrag) return;
	if (!canPost()) { showToast('This board is read-only.'); return; }
	postTransfer(e.dataTransfer);
});

// A POST of the page's buttons and dialogs. When no answer comes (no network, the server down, a proxy's 502 to 504) it
// says so, in the open dialog when that has a line for it, looks whether it was done all the same (lookAfresh), and
// throws: its caller ends there.
async function post(url, body) {
	try {
		const response = await fetch(url, { method: 'POST', headers: OURS, body: body });
		if (unanswered(response.status)) throw new Error('HTTP ' + response.status);
		return response;
	} catch (e) {
		const said = 'No answer from the server. Try again.';
		const line = document.getElementById('modalErr');
		if (line) line.textContent = said; else showToast(said);
		lookAfresh();
		throw e;
	}
}

async function deleteMessage(messageIndex) {
	const r = await post(api(`/delete/${messageIndex}`));
	if (r.status === 401) { openLoginModal(BOARD, BOARD_DISPLAY); return; }
	if (!r.ok) showToast((await r.json().catch(() => ({}))).message || 'Delete failed');   // says why the post stays
	checkForUpdates();
}

async function deleteAllMessages() {
	if (!confirm('Delete all messages on this board?')) return;
	const r = await post(api('/delete_all'));
	if (r.status === 401) { openLoginModal(BOARD, BOARD_DISPLAY); return; }
	if (!r.ok) showToast((await r.json().catch(() => ({}))).message || 'Delete all failed');
	checkForUpdates();
}
document.getElementById('deleteAllBtn').onclick = deleteAllMessages;

// ===========================================================================
// Modal infrastructure
// ===========================================================================
function openModal(node) {
	const modal = document.getElementById('modal');
	const body = document.getElementById('modalBody');
	body.innerHTML = '';
	body.appendChild(node);
	modal.hidden = false;
	// A field before any button: what is typed or pasted then has a place to go (the setup dialog's first control is the
	// secret's Copy button, not the code's field). Without one the first link, else the dialog's Close, never a button of
	// what it shows: a second Enter, meant for what opened the dialog, would press it.
	(body.querySelector('input') || body.querySelector('a') || modal.querySelector('.modal-close')).focus();
}

function closeModal() {
	document.getElementById('modal').hidden = true;
	document.getElementById('modalBody').innerHTML = '';
}

document.getElementById('modal').addEventListener('click', function(e) {
	if (e.target.hasAttribute('data-close')) closeModal();
});
document.addEventListener('keydown', function(e) {
	if (e.key === 'Escape' && !document.getElementById('modal').hidden) closeModal();
});

// An address ending in `#name` can move the focus to what has that id, so the keyboard would act on what the address
// picked, not the reader. None of the page's own buttons takes the focus that way (a click still presses it); a place
// inside a post does, and so does a field to type in: a key there types, or sends what the reader typed, and blurred, a
// click could not type in it either (the page's such fields are the ones with no `type`). Nor is a post's card one of
// them: a link names it, showLinked focuses it, and no key presses it. Looked at once at the start too, as the browser
// may have moved the focus before this ran.
// The reader's own Tab does reach such a button (blurred, WebKit's next Tab started from the page's top): `tabbing`
// says that the focus's next move is a Tab's. A Tab moves it as its keydown is dealt with, and that move takes the flag
// down; one that moves nothing here (it leaves the page for the browser's own bar, which sends the page no keyup) is
// forgotten a task later.
let tabbing = false;
document.addEventListener('keydown', function(e) {
	if (e.key !== 'Tab') return;
	tabbing = true;
	setTimeout(() => { tabbing = false; });
});
function dropAddressFocus() {
	const el = document.activeElement, byTab = tabbing;
	tabbing = false;
	if (!byTab && el && el.matches(':target:not(textarea, input:not([type]), .message)') && !el.closest('.content-container')) el.blur();
}
document.addEventListener('focusin', dropAddressFocus);
dropAddressFocus();

function renderQR(container, text) {
	try {
		const qr = qrcode(0, 'L');   // type 0 = auto-size, EC level L for capacity
		qr.addData(text);
		qr.make();
		container.innerHTML = qr.createImgTag(5, 8);
		const img = container.querySelector('img');
		if (img) { img.removeAttribute('width'); img.removeAttribute('height'); img.alt = 'TOTP QR code'; }
	} catch (e) {
		container.textContent = 'Could not render QR code — use the secret below.';
	}
}

// ===========================================================================
// Board: switch / setup / login / settings / logout
// ===========================================================================
document.getElementById('boardForm').addEventListener('submit', async function(e) {
	e.preventDefault();
	const field = document.getElementById('boardInput'), slug = canonicalizeSlug(field.value);
	if (!slug) { showToast('A board\'s name needs a letter a to z or a digit, and “main” and “default” are the public board.'); return; }
	// The board that is shown needs no going to, unless it is gone, or the page can't tell: a locked one polls no more.
	if (slug === BOARD && !boardMissing() && !BOARD_LOCKED) { field.value = ''; return; }
	goToBoard(slug);
});

// Whether the board of this page is not there, by the server's last answer: never set up, or removed.
function boardMissing() { return connState === 'missing'; }

// Leads to a board by its name: there, to its login, or, for a name that is free, to its setup.
async function goToBoard(slug) {
	let r;
	try {
		r = await fetch('/b/' + slug + '/access');
	} catch (err) { showToast('Network error'); return; }
	const j = await r.json().catch(() => ({}));
	if (!j.ok) { showToast(j.message || 'The server answered with an error. Try again.'); return; }
	if (j.action === 'open') {
		window.location = '/b/' + slug;
	} else if (j.action === 'setup') {
		openSetupModal(j.slug, j.display, j.secret, j.otpauth);
	} else if (j.action === 'login') {
		openLoginModal(j.slug, j.display);
	}
}

// ===========================================================================
// The boards this browser has opened: each is kept in it under a key of its own, with the time it was last opened, so
// that pages which load at the same moment lose none of them. A board goes in as its page is loaded and as a login to
// it is drawn, and out by its × or once the server says that it is gone. A line shows the name in the board's address:
// the one it calls itself is its maker's, and may read like another's. With storage blocked the list is empty.
// ===========================================================================
const OPENED_KEY = 'wpaste-opened:';       // + the board's name
function openedBoards() {
	try {
		const when = (slug) => localStorage.getItem(OPENED_KEY + slug);
		return Object.keys(localStorage).filter((key) => key.startsWith(OPENED_KEY))
			.map((key) => key.slice(OPENED_KEY.length))
			.filter((slug) => slug && canonicalizeSlug(slug) === slug).sort((a, b) => when(b) - when(a));
	} catch (e) { return []; }
}
function keepOpened() {
	try { localStorage.setItem(OPENED_KEY + BOARD, Date.now()); } catch (e) { /* storage blocked */ }
}
if (document.body.dataset.boardState) keepOpened();

document.getElementById('boardsBtn').onclick = function() {
	const boards = openedBoards(), node = document.createElement('div');
	// The board one is on is no link: that would load the page anew, and a text half typed would go.
	const lines = boards.map((slug) => `<li>
			${slug === BOARD ? `<span><b>${slug}</b> (this board)</span>` : `<a href="/b/${slug}"><b>${slug}</b></a>`}
			<button type="button" aria-label="Forget ${slug}" title="Forget">×</button></li>`);
	node.innerHTML = `
		<h3 class="modal-title">Boards you have opened</h3>
		${lines.length ? `<ul class="opened-boards">${lines.join('')}</ul>`
			: '<p class="modal-sub">Boards you open show up here.</p>'}
		<p class="modal-sub">This list is kept in this browser only.</p>`;
	openModal(node);
	node.querySelectorAll('li').forEach((line, i) => {
		const slug = boards[i], forget = line.lastElementChild;
		// Off the list. Its line stays, struck out and dead, and says why where the × was, so that nothing moves under
		// a finger: a second tap on × would forget the next board.
		const strike = (said) => {
			localStorage.removeItem(OPENED_KEY + slug);
			if (!line.inert) forget.textContent = said;
			line.inert = true;
		};
		forget.onclick = () => strike('forgotten');
		// Only the server's own word takes a board off: a proxy in front of one that is down answers too, and a name made
		// up at random is lost for good.
		fetch(`/b/${slug}/access`).then((r) => r.json()).then((j) => {
			if (j.ok === true && j.slug === slug && j.exists === false) strike('removed');
		}).catch(() => {});
	});
	// Not closed at the tap on a line, or the second click of a double one would land on what lies under the list, but
	// as the page is left, so that Back shows no list.
	onpagehide = () => { if (node.isConnected) closeModal(); };
};

function openSetupModal(slug, display, secret, otpauth) {
	const node = document.createElement('div');
	node.innerHTML = `
		<h3 class="modal-title">Create board “${esc(display)}”</h3>
		<p class="modal-sub">This name is free. Protect it with an authenticator app — no password.</p>
		<div class="qr" id="qrBox"></div>
		<p class="modal-sub">Scan with your authenticator, or
			<a href="${esc(otpauth)}" class="otp-link">add it on this device</a>.</p>
		<div class="secret-row">
			<code id="secretText">${esc(secret)}</code>
			<button type="button" id="copySecret" class="btn">Copy</button>
		</div>
		<p class="warn">⚠ Save this secret. It is the <strong>only</strong> backup — lose it and the board is gone forever.</p>
		<form id="codeForm" class="code-form">
			<input id="codeInput" inputmode="numeric" autocomplete="one-time-code"
			       placeholder="6-digit code" aria-label="Authenticator code">
			<button type="submit" class="btn btn-primary">Create &amp; enter</button>
		</form>
		<div class="modal-err" id="modalErr" role="alert"></div>`;
	openModal(node);
	renderQR(document.getElementById('qrBox'), otpauth);
	document.getElementById('copySecret').onclick = function() {
		showToast(copyFormats({ 'text/plain': secret }) ? 'Secret copied' : 'Copy failed — select the secret and copy it');
	};
	document.getElementById('codeForm').onsubmit = async function(e) {
		e.preventDefault();
		const code = document.getElementById('codeInput').value.trim();
		const fd = new FormData();
		fd.append('secret', secret);
		fd.append('code', code);
		fd.append('display', display);
		const r = await post('/b/' + slug + '/setup', fd);
		if (r.ok) {
			closeModal();	// first: Back would show this page as it was left, the secret on it
			if (slug !== BOARD) { window.location = '/b/' + slug; return; }
			// On that board's own page nothing is loaded anew, as at a login, so a text half typed stays.
			announceLogin(slug);
			drawLoggedIn();
			return;
		}
		const j = await r.json().catch(() => ({}));
		document.getElementById('modalErr').textContent = j.message || 'Setup failed.';
	};
}

// Tells the other tabs of this browser that the session cookie for `slug` is stored (their storage handler, above):
// a new value each time, as a write of the value already there fires nothing. Nothing with storage blocked.
function announceLogin(slug) {
	try { localStorage.setItem(LOGIN_KEY + slug, String(Date.now())); } catch (e) { /* storage blocked */ }
}

// `again`: what the visitor was doing when the board asked for the code, done once it was right. What waits for a code is
// the dialog's own, so closing it drops it. A 401 while this board's dialog is open leaves it as it is, the digits typed
// with it, and adds to what waits.
function openLoginModal(slug, display, again = () => {}) {
	const shown = document.getElementById('modalBody').firstElementChild;
	if (shown?.loginTo === slug) { shown.waiting.push(again); return; }
	const node = document.createElement('div');
	node.loginTo = slug;
	node.waiting = [again];
	node.innerHTML = `
		<h3 class="modal-title">Board “${esc(display || slug)}”</h3>
		<p class="modal-sub">Enter the current code from your authenticator app.</p>
		<form id="codeForm" class="code-form">
			<input id="codeInput" inputmode="numeric" autocomplete="one-time-code"
			       placeholder="6-digit code" aria-label="Authenticator code">
			<button type="submit" class="btn btn-primary">Log in</button>
		</form>
		<div class="modal-err" id="modalErr" role="alert"></div>`;
	openModal(node);
	let before = '';	// the codes typed before this one, the last two, once the board has asked for three in a row
	document.getElementById('codeForm').onsubmit = async function(e) {
		e.preventDefault();
		const input = document.getElementById('codeInput'), typed = input.value.replace(/\s/g, '');
		const fd = new FormData();
		fd.append('code', typed.length > 6 ? typed : before + typed);
		const r = await post('/b/' + slug + '/login', fd);
		if (r.ok) {
			announceLogin(slug);
			if (slug === BOARD) drawLoggedIn();
			// Closed while the code was on its way, or a double tap on Log in, the first answer of which has done the rest.
			if (!node.isConnected) return;
			closeModal();
			if (slug !== BOARD) { window.location = '/b/' + slug; return; }
			node.waiting.forEach((send) => send());
			return;
		}
		// Removed since this page learnt of it: on to where the field leads for a free name, its setup.
		if (r.status === 404) { if (node.isConnected) goToBoard(slug); return; }
		const j = await r.json().catch(() => ({}));
		if (j.next_code) {
			if (!before.endsWith(typed)) before = (before + typed).slice(-12);	// one sent twice counts once
			input.value = ''; input.focus();
		}
		document.getElementById('modalErr').textContent = j.message || 'Login failed.';
	};
}

// It opens once the server has said what can be switched on this board, so that nothing in it moves under a tap; without
// that when no answer comes, or the board is gone.
async function openSettingsModal() {
	const answer = await fetchFresh(api('/settings'), POLL_TIMEOUT).catch(() => ({}));
	if (modalOpen()) return;        // a double tap
	if (answer.status === 401) { openLoginModal(BOARD, BOARD_DISPLAY); return; }
	const { switches } = answer.ok ? await answer.json().catch(() => ({})) : {};
	const levels = [
		['private', 'Private', 'No public access. Code required to read or write.'],
		['read',    'Read-only', 'Anyone can read. Code required to post or delete.'],
		['append',  'Append', 'Anyone can read and post. Code required to delete.'],
		['public',  'Public', 'Anyone can read, post, and delete.'],
	];
	const radios = levels.map(([val, label, desc]) => `
		<label class="perm-option">
			<input type="radio" name="perm" value="${val}" ${val === BOARD_PERM ? 'checked' : ''}>
			<span><strong>${label}</strong> — ${desc}</span>
		</label>`).join('');
	const boxes = (switches || []).map(({ name, label, on }) => `
		<label class="perm-option">
			<input type="checkbox" name="switch" value="${esc(name)}" ${on ? 'checked' : ''}>
			<span>${esc(label)}</span>
		</label>`).join('');
	const node = document.createElement('div');
	node.innerHTML = `
		<h3 class="modal-title">Settings — “${esc(BOARD_DISPLAY)}”</h3>
		<form id="settingsForm">
			<fieldset class="perm-set"><legend>Who can access this board</legend>${radios}</fieldset>
			<label class="field">
				<span>Auto-delete messages after</span>
				<input id="retentionInput" placeholder="inherit site default (e.g. 4h, 7d, 0=never)"
				       value="${esc(BOARD_RETENTION)}">
			</label>
			${boxes && `<fieldset class="perm-set switches"><legend>Features on this board</legend>${boxes}</fieldset>`}
			<div class="modal-err" id="modalErr" role="alert">${switches ? '' : "The board's features could not be read. Close this and try again."}</div>
			<div class="modal-actions">
				<button type="submit" class="btn btn-primary">Save</button>
				<button type="button" id="logoutBtn" class="btn">Log out</button>
				<button type="button" id="deleteBoardBtn" class="btn btn-danger">Delete board</button>
			</div>
		</form>`;
	openModal(node);
	document.getElementById('settingsForm').onsubmit = async function(e) {
		e.preventDefault();
		const perm = node.querySelector('input[name="perm"]:checked').value;
		const retention = document.getElementById('retentionInput').value.trim();
		const fd = new FormData();
		fd.append('perm', perm);
		fd.append('retention', retention);
		// Only what was switched here: another owner may have switched something else meanwhile.
		const switched = Array.from(node.querySelectorAll('[name=switch]')).filter((box) => box.checked !== box.defaultChecked);
		for (const state of ['on', 'off']) {
			fd.append(state, switched.filter((box) => box.checked === (state === 'on')).map((box) => box.value).join(','));
		}
		// First only what it would delete now, which the server counts (`30` is seconds, `3M` three minutes): asked once.
		fd.append('dry_run', '1');
		let r = await post(api('/settings'), fd);
		if (r.ok) {
			const { deletes } = await r.json();
			if (deletes && !confirm(`This deletes ${deletes} ${deletes === 1 ? 'message' : 'messages'} now. Save?`)) return;
			fd.delete('dry_run');
			r = await post(api('/settings'), fd);
		}
		if (r.ok) { closeModal(); checkForUpdates(); showToast('Settings saved'); return; }
		const j = await r.json().catch(() => ({}));
		document.getElementById('modalErr').textContent = j.message || 'Could not save.';
	};
	document.getElementById('logoutBtn').onclick = doLogout;
	document.getElementById('deleteBoardBtn').onclick = async function() {
		if (!confirm('Delete this board and everything in it? This cannot be undone.')) return;
		const r = await post(api('/delete_board'));
		// 404: the board is gone already, as a second try finds it when the answer to the first one was lost.
		if (r.ok || r.status === 404) { window.location = '/'; return; }
		if (r.status === 401) { openLoginModal(BOARD, BOARD_DISPLAY); return; }
		const j = await r.json().catch(() => ({}));
		document.getElementById('modalErr').textContent = j.message || 'Could not delete the board.';
	};
}

async function doLogout() {
	await post(api('/logout'));
	window.location = '/b/' + BOARD;
}

// ===========================================================================
// Board context strip + permission-driven visibility. index.html draws the
// page in the same state first (the strip, the locked panel, and compose and
// Delete all hidden by an inline display: none), so each first redraw here
// makes the markup already there and moves nothing; keep the two the same.
// ===========================================================================
function renderLocked() {
	applyPermUI();
	const panel = document.getElementById('lockedPanel');
	clearMessages();
	panel.hidden = false;
	panel.innerHTML = `
		<div class="locked-inner">
			<div class="locked-icon">🔒</div>
			<p>This board is private.</p>
			<button type="button" class="btn btn-primary" id="lockedLogin">Enter code</button>
		</div>`;
	document.getElementById('lockedLogin').onclick = function() { openLoginModal(BOARD, BOARD_DISPLAY); };
	renderBoardContext();
}

function applyPermUI() {
	const compose = document.getElementById('messageForm');
	if (compose) compose.style.display = (canPost() && !BOARD_LOCKED) ? '' : 'none';
	yourName.style.display = has('names') ? '' : 'none';
	if (replyTo && !has('replies')) setReply(null);
	const delAll = document.getElementById('deleteAllBtn');
	if (delAll) delAll.style.display = (canDelete() && !BOARD_LOCKED) ? '' : 'none';
	const panel = document.getElementById('lockedPanel');
	if (panel && !BOARD_LOCKED) panel.hidden = true;
	renderBoardContext();
}

function renderBoardContext() {
	const ctx = document.getElementById('boardContext');
	if (!ctx) return;        // the default board: index.html draws no strip
	const permLabel = { private: 'private', read: 'read-only', append: 'append', public: 'public' }[BOARD_PERM] || BOARD_PERM;
	let actions = `<a class="board-home" href="/">← Public board</a>`;
	if (BOARD_AUTHED) {
		actions += `<button type="button" class="board-action" id="ctxSettings">Settings</button>`;
		actions += `<button type="button" class="board-action" id="ctxLogout">Log out</button>`;
	} else {
		actions += `<button type="button" class="board-action" id="ctxLogin">Log in</button>`;
	}
	ctx.innerHTML = `
		<span class="board-name">${esc(BOARD_DISPLAY)}</span>
		<span class="perm-badge perm-${BOARD_PERM}">${permLabel}</span>
		<span class="board-actions">${actions}</span>`;
	const s = document.getElementById('ctxSettings');
	if (s) s.onclick = openSettingsModal;
	const lo = document.getElementById('ctxLogout');
	if (lo) lo.onclick = doLogout;
	const li = document.getElementById('ctxLogin');
	if (li) li.onclick = function() { if (boardMissing()) goToBoard(BOARD); else openLoginModal(BOARD, BOARD_DISPLAY); };
}

// The page came drawn in the board's state (index.html), taken above: draw it
// again now, which binds the strip's and the locked panel's buttons; the polls
// then keep it current. The first poll runs now, not at window.onload, which
// waits for every file the page loads: it fetches the list (pollOnce). Not a
// <link rel="preload" as="fetch"> in index.html, though Chromium took its
// answer (40-60 ms sooner on an emulated 40 ms link): Playwright's WebKit 27.2
// never did, whatever the options (plain, no-store, no-cache, with a signal,
// with credentials, without crossorigin), and fetched the list twice (measured
// 2026-12-09, before commit 57ba39e, which moved the first poll here; the output
// was not kept); real Safari is not checked.
if (BOARD_LOCKED) renderLocked(); else applyPermUI();
checkForUpdates();
