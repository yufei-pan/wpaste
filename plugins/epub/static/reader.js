// The EPUB reader: one book, paged by tap, swipe and keys, its place kept in
// this browser, in the board's theme. The page (templates/reader.html, under
// the plugin's EPUB_CSP) gives the book's URL in data-book (the post's own
// file URL: foliate-js fetches it with the page's cookies, so a private board's
// login carries) and the key of its place in data-key. foliate-js (./foliate/,
// docs/deps.md) reads the book and draws it; each chapter is a frame of this
// origin (a blob: document) under the page's policy, which runs none of the
// book's scripts.
import './foliate/view.js';

const { book, key } = document.body.dataset;
const view = document.createElement('foliate-view');
const placeText = document.getElementById('place');
const turnButtons = [document.getElementById('prev'), document.getElementById('next')];

// --- The place: in this browser's own storage, never on the server. Every
// storage call is in try/catch: with storage blocked (a private window, a site
// setting) the reader works the same and opens the book at its start.
function savedPlace() {
	try { return localStorage.getItem(key); } catch (e) { return null; }
}

function keepPlace(cfi) {
	try { localStorage.setItem(key, cfi); } catch (e) { /* blocked or full: the place isn't kept */ }
}

// --- The theme in the book. The page takes the board's palette (style.css)
// and follows the theme (theme.js); a chapter's frame is a document of its own,
// so its colours are written into it (foliate's setStyles, the reflowable
// renderer's only: a fixed-layout book keeps its own) on load and again on each
// `wpaste-theme`. The first style sheet comes before the book's own, so a book
// that sets its colours keeps them in light, for which books are made; the
// second comes after, so in dark every text takes the palette's ink on no
// background (a book's black text would vanish), and a picture shows on white,
// as on the board (a transparent line drawing stays readable).
function bookStyles() {
	const css = getComputedStyle(document.documentElement);
	const colour = name => css.getPropertyValue(name).trim();
	const dark = document.documentElement.dataset.theme === 'dark';
	const before = `html { color-scheme: ${dark ? 'dark' : 'light'}; color: ${colour('--ink')}; ` +
		`background: ${colour('--surface')}; }
a:any-link { color: ${colour('--accent-ink')}; }`;
	const after = !dark ? '' : `html { background: ${colour('--surface')} !important; }
body, body * { color: inherit !important; background-color: transparent !important; ` +
		`border-color: ${colour('--border-strong')} !important; }
a:any-link, a:any-link * { color: ${colour('--accent-ink')} !important; }
img, video { background-color: #fff !important; }`;
	return [before, after];
}

function showTheme() {
	view.renderer?.setStyles?.(bookStyles());
}

// --- Paging. Keys on the page and in each chapter; a tap on the left or right
// third of the book (in a chapter, or on the margin around it); a swipe, which
// the reflowable renderer has of its own, and which the reader adds for a
// fixed-layout book. Left and right follow the book's direction (goLeft and
// goRight); previous and next don't.
function onKey(e) {
	if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
	// Space and Enter on a button or a link do what that does (a bar button turns
	// the page itself), and Shift+arrow extends a selection.
	const control = e.target.closest?.('a[href], button, input, select, textarea');
	let turn;
	if (e.key === 'ArrowLeft' && !e.shiftKey) turn = () => view.goLeft();
	else if (e.key === 'ArrowRight' && !e.shiftKey) turn = () => view.goRight();
	else if (e.key === 'PageUp') turn = () => view.prev();
	else if (e.key === 'PageDown') turn = () => view.next();
	else if (e.key === ' ' && !control) turn = () => (e.shiftKey ? view.prev() : view.next());
	else return;
	e.preventDefault();
	turn();
}

// `x` is where the tap landed on the page, in its own coordinates. A tap on a
// link, a control or a picture's media does what that does, and one that ends
// a text selection only selects.
function onTap(e, x) {
	if (e.button !== 0 || e.defaultPrevented) return;
	if (e.target.closest?.('a[href], button, input, select, textarea, label, summary, audio, video')) return;
	if (e.view?.getSelection?.()?.type === 'Range') return;
	const { left, width } = view.getBoundingClientRect();
	const at = (x - left) / width;
	if (at < 1 / 3) view.goLeft();
	else if (at > 2 / 3) view.goRight();
}

// A tap inside a chapter: its frame's document gives where in the frame, and
// the frame (its own document's frameElement) where the frame is on the page,
// scaled as a fixed-layout page is.
function onChapterTap(e) {
	const frame = e.view?.frameElement;
	if (!frame) return;
	const box = frame.getBoundingClientRect();
	onTap(e, box.left + e.clientX * (frame.offsetWidth ? box.width / frame.offsetWidth : 1));
}

// The fixed-layout renderer has no swipe of its own. A finger that moves
// sideways by 30 px or more, more than it moves up or down, turns the page: a
// tap drifts a few pixels (Android counts 8 dp as a tap's slop), and a flick
// on a phone covers more. Not while the page is zoomed (pinch), where a swipe
// pans.
const SWIPE_PX = 30;
let swipe = null;

function onTouchStart(e) {
	swipe = e.touches.length === 1 ? { x: e.touches[0].screenX, y: e.touches[0].screenY } : null;
}

function onTouchEnd(e) {
	const start = swipe;
	swipe = null;
	if (!start || !view.isFixedLayout || (window.visualViewport?.scale ?? 1) > 1) return;
	const touch = e.changedTouches[0];
	const dx = touch.screenX - start.x, dy = touch.screenY - start.y;
	if (Math.abs(dx) < SWIPE_PX || Math.abs(dx) <= Math.abs(dy)) return;
	if (dx < 0) view.goRight();
	else view.goLeft();
}

// A chapter loaded: its document gets the keys, the taps and (for a fixed
// layout) the swipe; the reflowable renderer writes the book's colours into it
// itself.
function onLoad({ detail: { doc } }) {
	doc.addEventListener('keydown', onKey);
	doc.addEventListener('click', onChapterTap);
	doc.addEventListener('touchstart', onTouchStart, { passive: true });
	doc.addEventListener('touchend', onTouchEnd);
}

// A link out of the book opens in a new tab that can't reach this one (no
// opener, no referrer), and only to a web or mail address: foliate counts any
// scheme as external, javascript: too, and opens it with no noopener.
function onExternalLink(e) {
	e.preventDefault();
	let url;
	try { url = new URL(e.detail.href_); } catch (err) { return; }
	if (['http:', 'https:', 'mailto:'].includes(url.protocol)) window.open(url.href, '_blank', 'noopener,noreferrer');
}

let shown = false;      // a page of the book has been shown (its first relocate)

function onRelocate({ detail }) {
	shown = true;
	if (detail.cfi) keepPlace(detail.cfi);
	placeText.textContent = Number.isFinite(detail.fraction) ? `${Math.round(detail.fraction * 100)}%` : '';
}

// A book that can't be read (a broken zip behind the right first bytes, a
// chapter foliate can't load): one line, and the bar's Download stays.
function fail(error) {
	console.warn('wpaste epub: this book could not be shown', error);
	document.getElementById('book').hidden = true;
	document.getElementById('error').hidden = false;
	placeText.textContent = '';
	for (const button of turnButtons) button.disabled = true;
}

async function start() {
	document.getElementById('book').append(view);
	try {
		await view.open(book);
		view.addEventListener('load', onLoad);
		view.addEventListener('relocate', onRelocate);
		view.addEventListener('external-link', onExternalLink);
		showTheme();
		// The reflowable renderer measures itself (a ResizeObserver) once it is
		// laid out, and lays out the chapter it holds; a chapter still loading
		// then has no body yet, and foliate throws (an uncaught TypeError, in 5
		// of 10 openings at 1280 px in Chromium). Two frames let that first
		// measure pass before the first chapter loads.
		await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
		// The saved place; else the start (the first chapter in the reading
		// order): when there is none, it's blocked, or it doesn't resolve (a
		// place foliate can't find shows nothing, and says nothing).
		const place = savedPlace();
		if (place) {
			try { await view.init({ lastLocation: place }); } catch (e) { console.warn('wpaste epub: the saved place', e); }
		}
		if (!shown) await view.goTo(Math.max(0, view.book.sections.findIndex(s => s.linear !== 'no')));
		if (!shown) throw new Error('no page of the book could be shown');
	} catch (error) {
		fail(error);
		return;
	}
	for (const button of turnButtons) button.disabled = false;
}

window.addEventListener('wpaste-theme', showTheme);
document.addEventListener('keydown', onKey);
view.addEventListener('click', e => onTap(e, e.clientX));
view.addEventListener('touchstart', onTouchStart, { passive: true });
view.addEventListener('touchend', onTouchEnd);
turnButtons[0].addEventListener('click', () => view.prev());
turnButtons[1].addEventListener('click', () => view.next());
start();
