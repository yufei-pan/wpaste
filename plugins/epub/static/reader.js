// The EPUB reader: one book, paged by tap, swipe and keys, its place kept in
// this browser, in the board's theme. The page (templates/reader.html, under
// the plugin's epub_csp) gives the book's URL in data-book (the post's own
// file URL: foliate-js fetches it with the page's cookies, so a private board's
// login carries) and the key of its place in data-key. foliate-js (./foliate/,
// docs/deps.md) reads the book and draws it; each chapter is a frame of this
// origin, whose own document the reader fills (fillFrame, below: no chapter's
// frame goes to a blob: address), under the page's policy and its own
// (BOOK_POLICY, below), in which no script runs.

const { book, key } = document.body.dataset;
const view = document.createElement('foliate-view');
const placeText = document.getElementById('place');
const turnButtons = [document.getElementById('prev'), document.getElementById('next')];
const errorLine = document.getElementById('error');
const encryptedLine = document.getElementById('encrypted');
const unloadedLine = document.getElementById('unloaded');

// --- What a file of the book is at its own address. foliate-js makes every
// file of the book it shows (a chapter, a picture, a style sheet, a font) a
// URL, and each one passes its `data` event first (book.transformTarget: its
// Loader's createURL, the one place it makes them but a media overlay's audio,
// which the reader never plays). That URL is a blob: one of this page's origin,
// which also opens in a tab of its own, its address pasted there, where
// Chromium and Firefox give the document no policy at all (crbug.com/40053796):
// a page of the book would run its script there as wpaste, with the reader's
// login. So no file of a book is a page at its address:
// - an XHTML or HTML page goes as plain text, its type on a line before it, by
//   which fillFrame knows it: a chapter gets into its frame by fillFrame alone,
//   and a book frames nothing (stripBookControls), so no browser ever loads one
//   as a page;
// - an SVG file, a page or a picture (which an <img> takes as image/svg+xml
//   alone), goes by a data: address, not a blob: one (the line of epub.js that
//   makes the URL): opened on its own it is a page of no site. fillFrame takes
//   a page's text out of that address. Its XML declaration goes: the address
//   holds UTF-8, whatever encoding the declaration names;
// - any other file keeps its type only when no script can run from a file of
//   that type (INERT), and only the type itself, without what the book writes
//   after it, so that every browser reads the type that was checked (no file
//   needs a parameter: docs/deps.md). Else it goes as plain text too (FALLBACK),
//   and so does a sound or video that is a playlist by its first line, whatever
//   its type: a player may fetch the addresses a playlist names.

// The types of the book's pages, and the namespaces of their roots.
const PAGES = ['application/xhtml+xml', 'image/svg+xml', 'text/html'];
const XHTML_NS = 'http://www.w3.org/1999/xhtml';
const SVG_NS = 'http://www.w3.org/2000/svg';
// The types EPUB books give fonts (font/*, and EPUB 2's).
const FONT_TYPES = ['font/[a-z0-9.-]+', 'application/(?:font-woff2?|font-sfnt|vnd\\.ms-opentype|x-font-[a-z0-9-]+)'];
const anyOf = types => new RegExp(`^(?:${types.join('|')})$`);
// The types a file keeps: no script can run from a file of one, opened on its own.
const INERT = anyOf([
	'image/[a-z0-9.-]+',     // a picture, shown as one or not at all; not SVG (image/svg+xml, a document: no + here)
	// audio and video, shown in the browser's player; not a playlist (audio/mpegurl), which names addresses of its own
	// for the player to fetch, whatever the page's policy (Apple's players play one; docs/deps.md)
	'(?:audio|video)/(?!.*mpegurl)[a-z0-9.-]+',
	...FONT_TYPES,           // a font: downloaded
	'text/css',              // a style sheet, shown as text (typed otherwise, a chapter in standards mode refuses it)
	'text/plain',            // text, shown as text: no browser reads text/plain as a document that runs script
]);
// The type of any other file: plain text, in UTF-8 (a book's text formats are).
const FALLBACK = 'text/plain;charset=utf-8';

// The line that stands in for a chapter of the book that can't be shown.
const DAMAGED = "This part of the book is damaged and can't be shown.";

// foliate-js awaits the data and the type it is handed back. A file the zip
// can't give (a damaged entry) gets DAMAGED in its place, as a file of its own
// kind, which a damaged chapter shows: left to fail, it failed its chapter's
// load, and the chapter before was shown again in its place (one damaged
// picture or style sheet hid a chapter, in the first one the whole book).
function onBookFile({ detail }) {
	const data = detail.data = Promise.resolve(detail.data).catch(e => {
		console.warn('wpaste epub: a file of the book could not be read', e);
		return DAMAGED;
	});
	const essence = String(detail.type ?? '').split(';')[0].trim().toLowerCase();
	const text = () => data.then(given => (given instanceof Blob ? given.text() : given ?? DAMAGED));
	if (essence === 'image/svg+xml') {
		detail.data = text().then(svg => svg.replace(/^<\?xml\s[^>]*\?>/, ''));
		detail.type = essence;
	} else if (PAGES.includes(essence)) {
		detail.data = text().then(page => `${essence}\n${page}`);
		detail.type = FALLBACK;
	} else {
		const type = INERT.test(essence) ? essence : FALLBACK;
		detail.type = !/^(?:audio|video)\//.test(type) ? type : data.then(async given =>
			(given instanceof Blob && await given.slice(0, 7).text() === '#EXTM3U' ? FALLBACK : type));
	}
}

// --- A chapter in its frame. foliate-js sends each chapter's frame to the
// chapter's blob: address, and Firefox for iPhone makes any frame's move to a
// blob: address a download (its own navigation rule decides before WebKit
// does), so no book showed there. Its two load sites (paginator.js,
// fixed-layout.js: docs/deps.md) call this instead, as
// globalThis.wpasteFillFrame (below), with the frame and that address: the
// frame keeps its own blank document, of this origin, and the reader fills it
// from the chapter's file, read back from its blob: URL (epub_csp's
// connect-src), or, for an SVG page, out of its data: address.
//
// Nothing of the book reaches the frame before it is all parsed and stripped. A
// page (PAGES) is parsed first, by DOMParser, into a tree that loads and runs
// nothing (parsePage), and what a book may not choose is taken out of it
// (stripBookControls). Then the frame's document is opened and its parser meets
// the book's policy (BOOK_POLICY), no-referrer, and no look-up of a link's site
// ahead of a click (over plain HTTP Firefox looks up each one), so they hold
// over everything the frame then shows (a policy put in by script doesn't:
// Chromium and WebKit let a style sheet named after it load; a book's own <meta
// http-equiv> is stripped, so none turns that look-up on again), and a copy of
// the tree's root takes the place of the parser's: XML as the XML parser made
// it (its namespaced attributes and empty elements as they are), HTML as the
// HTML parser made it. A copy (importNode), not the tree moved: WebKit loads no
// <source> of a sound or video moved from another document. A picture, sound or
// video goes in its own element, with no margin around it (a picture that is a
// page of a fixed-layout book shows whole), anything else as its text. Closing
// the document fires the frame's load, which foliate-js waits for as after a
// move, once the chapter's pictures and style sheets have loaded. The document
// is in standards mode and has the page's policy too (a frame's blank document
// takes its parent's). A file that can't be fetched leaves the frame blank.
//
// The chapter's document has the page's address, where a blob: document had
// its own. So a relative address foliate-js left as it was (a link, or a file
// the book lacks) names a path of the board's site: a link relative to the book
// (most are) opens a Not Found page, a root-relative one opens that path of the
// site (such as /messages, the public board's list as JSON), and //host opens
// that host. The book's policy refuses to fetch it, but a browser opens a
// link's address itself in a new tab (a middle click, the menu's Open in New
// Tab; foliate-js takes clicks only): a GET, which changes no post or setting
// (docs/deps.md). And a document at that address sends the reader's whole
// address as its referrer when its policy says so, which a book may set. So
// stripBookControls takes out what a book may not choose.
const BOOK_POLICY = [
	"default-src 'none'",                     // anything not named below: no script, no request, no worker, no frame, no
	                                          // <object>. Nothing here names this origin: a chapter asks the board for
	                                          // nothing of its own accord (a fetch, a form, a picture, a style sheet)
	"style-src blob: data: 'unsafe-inline'",  // the book's style sheets, its <style> and style="", and the reader's
	                                          // colours in each chapter (foliate-js's setStyles)
	"img-src blob: data:",                    // the book's pictures (blob: once foliate-js has read them from the zip)
	"font-src blob: data:",                   // its fonts, the same way
	"media-src blob: data:",                  // its audio and video, the same way
	"form-action 'none'",                     // no form posts (form-action has no fallback to default-src)
	"base-uri 'none'",                        // no <base> (base-uri has no fallback to default-src either)
].join('; ');

const BOOK_CONTROLS = ['referrerpolicy', 'ping', 'srcset', 'sizes', 'loading', 'preload', 'tabindex'];
// Element's own, to call on a book's elements: a <form>'s control named
// getAttribute or removeAttribute answers for the form's method.
const { getAttribute, removeAttribute } = Element.prototype;

// Takes out of a chapter's parsed tree what no policy stops, so that a book asks
// nothing of any site but by a link its reader follows:
// - every frame (<iframe>, <frame>): one to another site, though refused, opened
//   a connection to it in Chromium, and one of the book's own (srcdoc) had the
//   page's address and a policy the book set;
// - every <link> but to a file of the book (blob:, or data:): a prerender hint
//   sent a GET (to the board with the reader's login), a preconnect hint opened
//   a connection, and a dns-prefetch hint has a name looked up;
// - every <meta http-equiv>, which speaks to the browser in the server's name. A
//   refresh sent the frame to the reader's page, the board or another site,
//   which the page's frame-src refuses, and Chromium put its error page in the
//   chapter and paging stopped there. And one can have WebKit send requests
//   that no policy stops. No chapter needs one: its text has been decoded by
//   then, and foliate-js gives its root a language;
// - its choice of referrer (every <meta name="referrer"> and referrerpolicy);
// - every ping: the book's policy stops one only where a browser applies it to
//   pings. Playwright's WebKit sent one from a chapter's frame (seen once,
//   2026-12-08; Safari unchecked).
// querySelectorAll doesn't enter a <template>'s content: a declarative shadow
// root's link and hint stay in that <template>, inert.
// Its srcset, sizes and loading go too, so a picture shows the file its src
// names, loaded before the renderer counts the chapter's pages (a <picture>'s
// <source> without a srcset is passed over; a sound's or video's needs none). A
// picture the browser picks or sizes later moved them: a chapter's end out of
// reach, a swipe undone, a picture of no size. sizes also goes for a reason of
// its own: sizes="auto, ..." has a browser style of its own, with or without a
// srcset, which draws a picture without width and height 300 x 150.
// A sound's or video's preload goes for the count of pages too: a video with
// preload="none" and no size grew when it was played, which Firefox's count
// doesn't see, and the chapter's last page was then out of reach.
// Its tabindex goes too, the root's as well, so that its text can't take the
// focus: the paginator scrolls back to the start of what a tap focused, and a
// tap on such text turned nothing or went pages back.
// And a name that is a property of a document (close, body, documentElement):
// an img, form, embed or object of that name (an object of that id too; an
// img's id only beside a name) answers for the chapter document's own,
// so that <img name="close"> made doc.close() throw and the chapter never
// loaded. Other ids stay (<img id="title">): links and styles go by them.
function stripBookControls(root) {
	for (const el of root.querySelectorAll('iframe, frame, link:not([href^="blob:"], [href^="data:"]), '
		+ 'meta[http-equiv], meta[name="referrer" i]')) el.remove();
	for (const attribute of BOOK_CONTROLS) {
		for (const el of [root, ...root.querySelectorAll(`[${attribute}]`)]) removeAttribute.call(el, attribute);
	}
	for (const el of root.querySelectorAll('img, form, embed, object')) {
		const hides = a => getAttribute.call(el, a) in document;
		if (hides('name') || hides('id')) removeAttribute.call(el, 'name');
		if (el.localName === 'object' && hides('id')) removeAttribute.call(el, 'id');
	}
}

// The style sheet an xml-stylesheet instruction (`node`) names, when it names
// one of the book: of a CSS type (exactly text/css, or none, as browsers have
// it) and a blob: URL (a file of the book: foliate-js put the URL in the place
// of the href of the first instruction that has data, when only instructions
// come before it, and of no other); else null. Its pseudo-attributes must read
// as XML reads attributes (name="value" or name='value'), as browsers read them,
// but for the spaces between them, which may be none: foliate-js's rewrite of an
// instruction whose href doesn't come first drops the space before the href
// (type="text/css"href="blob:...").
const PSEUDO = /\s*([^\s=]+)\s*=\s*(?:"([^"]*)"|'([^']*)')/gy;

function styleSheetOf(node) {
	if (node.nodeType !== Node.PROCESSING_INSTRUCTION_NODE || node.target !== 'xml-stylesheet') return null;
	const pseudo = {};
	let end = 0;
	for (const m of node.data.matchAll(PSEUDO)) {
		pseudo[m[1]] = m[2] ?? m[3];
		end = m.index + m[0].length;
	}
	const css = !node.data.slice(end).trim() && ['', 'text/css'].includes(pseudo.type ?? '');
	return css && /^blob:/.test(pseudo.href ?? '') ? pseudo : null;
}

// The root of a page of the book, from its file's text, its type on the first line (onBookFile; for an SVG page,
// fillFrame), in a tree that loads and runs nothing; null for any other file. Only the root goes on into the frame, so
// a style sheet that an instruction of the document names becomes a <link> in it; any other instruction (an XSL
// transform, a sheet of another address) goes. An SVG document goes inside an XHTML page in a reflowable book, whose
// paginator needs a <body>, and an XHTML page with none gets one for the same reason, holding all its root held but
// the head, as the paginator sizes a page by what its body holds. XHTML and SVG that isn't well-formed, or has another
// root, is read as HTML.
function parsePage(text) {
	const type = PAGES.find(type => text.startsWith(`${type}\n`));
	if (!type) return null;
	const parse = type => new DOMParser().parseFromString(text.slice(text.indexOf('\n') + 1), type);
	if (type !== 'text/html') {
		const doc = parse(type);
		let root = doc.documentElement;
		const is = (namespace, name) => root?.namespaceURI === namespace && root.localName === name;
		if ((is(XHTML_NS, 'html') || is(SVG_NS, 'svg')) && !doc.querySelector('parsererror')) {
			const element = name => doc.createElementNS(XHTML_NS, name);
			const links = [...doc.childNodes].map(styleSheetOf).filter(Boolean).map(({ href, media }) => {
				const link = element('link');
				link.setAttribute('rel', 'stylesheet');
				link.setAttribute('href', href);
				if (media) link.setAttribute('media', media);
				return link;
			});
			if (root.localName === 'svg' && !view.isFixedLayout) {
				const page = element('html');
				root.replaceWith(page);
				page.appendChild(element('body')).append(root);
				root = page;
			}
			if (root.localName === 'html' && !doc.head) root.prepend(element('head'));
			if (root.localName === 'html' && !doc.body) {
				const body = element('body');
				for (const node of [...root.childNodes]) if (node !== doc.head) body.append(node);
				root.append(body);
			}
			(doc.head ?? root).prepend(...links);
			return root;
		}
	}
	// The root by Document's own getter: in a parsed HTML tree too a named element answers .documentElement (Firefox,
	// WebKit), and would be stripped and copied in place of the chapter.
	const root = Reflect.get(Document.prototype, 'documentElement', parse('text/html'));
	// The frame's own parser reads HTML with scripting on, where a noscript holds text; DOMParser reads it with
	// scripting off, as elements (a <link> in one would apply).
	for (const el of root.querySelectorAll('noscript')) el.textContent = el.innerHTML;
	return root;
}

// Fills a chapter's frame: how, and why, is the comment above ("A chapter in its frame").
async function fillFrame(frame, url) {
	const svg = url.startsWith('data:');         // an SVG page, whose address holds its text (onBookFile)
	let response = null;
	try {
		if (!svg) response = await fetch(url);
	} catch (e) { console.warn('wpaste epub: a chapter could not be read', e); }
	const essence = String(response?.headers.get('Content-Type') ?? '').split(';')[0].trim().toLowerCase();
	const media = { image: 'img', audio: 'audio', video: 'video' }[essence.split('/')[0]];
	const text = svg ? `image/svg+xml\n${decodeURIComponent(url.slice(url.indexOf(',') + 1))}`
		: response && !media ? await response.text().catch(() => '') : '';
	const doc = frame.contentDocument;
	if (!doc) return;                   // the frame left the page meanwhile
	const parsed = parsePage(text);
	if (parsed) stripBookControls(parsed);
	// A fixed-layout page is drawn on white, in the light scheme, whatever the reader's theme. In WebKit a filled
	// frame is transparent, where a document of its own had a white page: a page of no colour of its own would show
	// its text on the dark page. And a page that can be dark had light text on that white: its frame says light for
	// its media queries, and its root for its colours, which Playwright's WebKit takes from the device whatever the
	// frame says (color-scheme: light dark; docs/deps.md says what that costs a page that says dark alone).
	if (view.isFixedLayout) {
		Object.assign(frame.style, { backgroundColor: '#fff', colorScheme: 'light' });
		parsed?.style.setProperty('color-scheme', 'light', 'important');
	}
	doc.open();
	doc.write(`<!DOCTYPE html><meta http-equiv="Content-Security-Policy" content="${BOOK_POLICY}">`
		+ '<meta name="referrer" content="no-referrer"><meta http-equiv="x-dns-prefetch-control" content="off">');
	try {
		if (parsed) doc.replaceChild(doc.importNode(parsed, true), doc.documentElement);
		else if (response) {
			const root = doc.createElement('html');
			const body = doc.createElement('body');
			root.append(doc.createElement('head'), body);
			if (media) {
				body.style.margin = '0';
				const el = body.appendChild(doc.createElement(media));
				el.src = url;
				if (media !== 'img') el.controls = true;   // the browser's player, as when it shows such a file
			} else {
				const pre = body.appendChild(doc.createElement('pre'));
				pre.style.cssText = 'white-space: pre-wrap; overflow-wrap: break-word';   // as browsers show text
				pre.textContent = text;
			}
			doc.replaceChild(root, doc.documentElement);
		}
	} finally {
		doc.close();
	}
}
globalThis.wpasteFillFrame = fillFrame;

// --- The place: in this browser's own storage, never on the server. Every
// storage call is in try/catch: with storage blocked (a browser set to block
// site data) the reader works the same and opens the book at its start.
function savedPlace() {
	try { return localStorage.getItem(key); } catch (e) { return null; }
}

// A place holds the ids of the elements on its way, as long as the book makes them: one could fill the site's storage,
// and from then on no other book's place was kept, nor the theme. The longest place 70 public books can give is 439
// characters (2026-12-24), so a longer one than this is no real book's, and isn't kept.
const PLACE_MAX = 4000;

function keepPlace(cfi) {
	if (cfi.length > PLACE_MAX) return;
	try { localStorage.setItem(key, cfi); } catch (e) { /* blocked or full: the place isn't kept */ }
}

// --- The theme in the book. The page takes the board's palette (style.css)
// and follows the theme (theme.js); a chapter's frame is a document of its own,
// so its colours are written into it (foliate's setStyles, the reflowable
// renderer's only: a fixed-layout book keeps its own) on load and again on each
// `wpaste-theme`. The first style sheet comes before the book's own, so a book
// that sets its colours keeps them in light, for which books are made; the
// second comes after, so in dark every text takes the palette's ink on no
// background (a book's black text would vanish), and a picture (an image, an
// inline SVG, a video) shows on white in the light palette's ink, as on the
// board (a transparent line drawing stays readable, and so does an SVG drawn
// in the text's colour or a broken image's alt text).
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
img, svg, video { background-color: #fff !important; color: #1d232e !important; }`;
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
//
// Every one of them, and the links, goes through go(): nothing moves while the
// book opens, nor while a chapter of a reflowable book loads (watchLoads).
// Only the paginator's own next() and prev() take its lock: goTo looks at it,
// and the snap at the end of a touch does neither, so either can load a chapter
// beside one that is loading, and the second load takes away the frame the
// first one waits on: a chapter skipped, or the lock held for good and no turn
// until a reload.
// A fixed-layout book's renderer has no lock at all: two turns at once each
// showed their pages, and the later to load stayed, which could be the first
// one's, behind the place the book was then at. So there nothing moves until the
// turn before is done.
let loading = false, turning = false;
const held = () => loading || turning || !shown;

function go(move) {
	if (held()) return;
	const turn = move();
	if (!view.isFixedLayout) return;
	turning = true;
	turn.finally(() => { turning = false; });
}

// A chapter is loading from the paginator's call of its section's load until a
// frame after its document has loaded (onLoad). A load that gives no file (the
// zip lacks the chapter's, or it is empty) or throws (foliate-js's loader on a
// chapter it can't take) gives the page that says so: with no file the paginator
// showed the chapter before again and lost the place, and its own catch loses
// where it is in the book, so that soon no turn works.
// The snap at the end of a touch goes through go() too: it runs a frame after
// the touch's end, so one queued just before the load is held as well.
function watchLoads() {
	const { renderer } = view;
	const damaged = URL.createObjectURL(new Blob([`text/html\n${DAMAGED}`], { type: FALLBACK }));
	const snap = renderer.snap.bind(renderer);
	renderer.snap = (vx, vy) => go(() => snap(vx, vy));
	for (const section of view.book.sections) {
		const load = section.load;
		section.load = async () => {
			loading = true;
			let src = null;
			try {
				src = await load();
			} catch (e) {
				console.warn('wpaste epub: a chapter could not be loaded', e);
			}
			return src || damaged;
		};
	}
}

function onKey(e) {
	if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
	// Space and Enter on a button or a link do what that does (a bar button turns
	// the page itself), and Shift+arrow extends a selection.
	const control = e.target.closest?.('a[href], button, input, select, textarea');
	// Space plays or stops the player that has the focus, and the arrows seek in it.
	if (/^( |Arrow)/.test(e.key) && e.target.closest?.('audio[controls], video[controls]')) return;
	let turn;
	if (e.key === 'ArrowLeft' && !e.shiftKey) turn = () => view.goLeft();
	else if (e.key === 'ArrowRight' && !e.shiftKey) turn = () => view.goRight();
	else if (e.key === 'PageUp') turn = () => view.prev();
	else if (e.key === 'PageDown') turn = () => view.next();
	else if (e.key === ' ' && !control) turn = () => (e.shiftKey ? view.prev() : view.next());
	else return;
	e.preventDefault();
	go(turn);
}

// `x` is where the tap landed on the page, in its own coordinates. A tap on a
// link, a control or a picture's media does what that does, and one that ends
// a text selection only selects.
function onTap(e, x) {
	if (e.button !== 0 || e.defaultPrevented) return;
	if (e.target.closest?.('a[*|href], area[href], button, input, select, textarea, label, summary, audio, video')) return;
	if (e.view?.getSelection?.()?.type === 'Range') return;
	const { left, width } = view.getBoundingClientRect();
	const at = (x - left) / width;
	if (at < 1 / 3) go(() => view.goLeft());
	else if (at > 2 / 3) go(() => view.goRight());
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

// A finger moving more sideways than up or down in a fixed-layout book is the
// reader's swipe, so the browser gets none of it (but a touch on a player, which
// onPlayerTouch stops before this): left to the browser, a swipe to the right
// sends the tab back in Chromium on a phone. Two fingers (a pinch), a move up or
// down, and any move on a zoomed page stay the browser's.
function onTouchMove(e) {
	if (!swipe || !view.isFixedLayout || e.touches.length !== 1 || !e.cancelable) return;
	if ((window.visualViewport?.scale ?? 1) > 1) return;
	const touch = e.touches[0];
	if (Math.abs(touch.screenX - swipe.x) > Math.abs(touch.screenY - swipe.y)) e.preventDefault();
}

function onTouchEnd(e) {
	const start = swipe;
	swipe = null;
	if (!start || !view.isFixedLayout || (window.visualViewport?.scale ?? 1) > 1) return;
	const touch = e.changedTouches[0];
	const dx = touch.screenX - start.x, dy = touch.screenY - start.y;
	if (Math.abs(dx) < SWIPE_PX || Math.abs(dx) <= Math.abs(dy)) return;
	go(() => (dx < 0 ? view.goRight() : view.goLeft()));
}

// A touch on a player (a sound or video with its controls) is the player's: a
// drag along its slider must not turn the page, as the renderer's swipe and the
// reader's own both did (Firefox's controls let their touches through to the
// chapter; Chromium's and WebKit's keep most to themselves). Both listen on the
// chapter's document, so the touch stops at the root, after the player has had
// it. A swipe that starts beside a player still turns the page, and a video
// without controls swipes as a picture does. A drag the browser gets itself is
// kept from going back to the board by reader.css.
function onPlayerTouch(e) {
	if (e.target.closest?.('audio[controls], video[controls]')) e.stopPropagation();
}

// A link out of the book opens in a new tab that can't reach this one (no
// opener, no referrer), and only to a web or mail address: foliate counts any
// scheme as external, javascript: too, and opens it with no noopener.
function openOutside(href) {
	let url;
	try { url = new URL(href); } catch (err) { return; }
	if (['http:', 'https:', 'mailto:'].includes(url.protocol)) window.open(url.href, '_blank', 'noopener,noreferrer');
}

function onExternalLink(e) {
	e.preventDefault();
	openOutside(e.detail.href_);
}

// A link is followed a frame later, after the paginator's own move in that
// frame (the scroll back to the link the tap or click focused): followed at
// once, a link within its chapter did nothing.
function goSoon(target) {
	requestAnimationFrame(() => go(() => view.goTo(target)));
}

function onLink(e) {
	e.preventDefault();
	goSoon(e.detail.href);
}

// The links foliate-js leaves to the browser (it takes a[href] only): an SVG
// link by xlink:href and an image map's area, each with its own address (the
// vendored epub.js leaves a link's address as the book has it: docs/deps.md).
// The browser would send the chapter's frame to the link's target, which the
// policy refuses (frame-src; Chromium then shows its error page in the chapter,
// and paging stops there). An address outside the book opens as foliate's links
// do; a place in the book is followed when foliate-js finds it there; anything
// else does nothing.
const XLINK = 'http://www.w3.org/1999/xlink';

function onChapterLink(e, index) {
	if (e.defaultPrevented) return;              // foliate-js's link
	const link = e.target.closest?.('a[*|href], area[href]');
	if (!link) return;
	e.preventDefault();
	const href = link.getAttribute('href') ?? link.getAttributeNS(XLINK, 'href') ?? '';
	if (view.book.isExternal(href)) {
		openOutside(href);
		return;
	}
	const target = view.book.sections[index]?.resolveHref?.(href);
	if (target && view.book.resolveHref(target)?.index >= 0) goSoon(target);
}

// A chapter loaded: its document gets the keys, its links, the taps, its
// players' touches (above) and (for a fixed layout) the swipe; the reflowable
// renderer writes the book's colours into it itself. Each player gets an empty
// text first: foliate-js goes back to a place on a player by the player's first
// element, its <source>, which has no box, and so opened the chapter at its
// start. With a text first it takes the player, and no step of a CFI moves.
function onLoad({ detail: { doc, index } }) {
	// The paginator has placed the chapter by the next frame, and a snap queued while it loaded runs before this.
	requestAnimationFrame(() => { loading = false; });
	for (const player of doc.querySelectorAll('audio, video')) player.prepend('');
	for (const type of ['touchstart', 'touchmove', 'touchend']) {
		doc.documentElement.addEventListener(type, onPlayerTouch, { passive: true });
	}
	doc.addEventListener('keydown', onKey);
	doc.addEventListener('click', e => onChapterLink(e, index));
	doc.addEventListener('click', onChapterTap);
	doc.addEventListener('touchstart', onTouchStart, { passive: true });
	doc.addEventListener('touchmove', onTouchMove, { passive: false });
	doc.addEventListener('touchend', onTouchEnd);
}

// The place line says "Opening…" (the page as sent) until the first page
// shows, which takes a while for a big book on a phone's link, or a long
// chapter, and then how far in the page is.
let shown = false;      // a page of the book has been shown (its first relocate)
let seen = null;        // the range of the last page that had something on it

function onRelocate({ detail }) {
	shown = true;
	// A page of pictures or a player alone can give a place whose range covers no box: foliate-js finds no page for it
	// and opens the chapter at its start. So the range's end is kept instead: in storage (collapse, foliate-js's own),
	// and in the range itself, which foliate-js holds after a turn within a chapter and goes back to when the screen is
	// turned. A range with boxes is kept whole: its end may be on a later page at another width. A page on which
	// foliate-js sees nothing (no element wholly in view, no text) gives the chapter's body, which opens at the start:
	// the place kept before it stays, and the range goes back to that place too (in the same chapter).
	const { cfi, range } = detail;
	const noBox = range?.getClientRects().length === 0;
	const nothing = noBox && range.collapsed && range.endContainer.localName === 'body';
	if (noBox) range.collapse(false);
	if (!nothing) {
		seen = range;
		if (cfi) keepPlace(noBox ? collapse(cfi, true) : cfi);
	} else if (seen?.startContainer.ownerDocument === range.startContainer.ownerDocument) {
		range.setStart(seen.startContainer, seen.startOffset);
		range.setEnd(seen.endContainer, seen.endOffset);
	}
	placeText.textContent = Number.isFinite(detail.fraction) ? `${Math.round(detail.fraction * 100)}%` : '';
}

// A book that can't be read (a zip that isn't a book, a broken one), or didn't
// load: one line, below the bar, whose Download stays.
function fail(error, line = errorLine) {
	console.warn('wpaste epub: this book could not be shown', error);
	document.getElementById('book').hidden = true;
	line.hidden = false;
	placeText.textContent = '';
	for (const button of turnButtons) button.disabled = true;
}

// The two ways a book may hide a font, which foliate-js undoes: the IDPF's (EPUB
// 3.3, Open Container Format, "Resource obfuscation") and Adobe's. A file that
// META-INF/encryption.xml names with any other method shows as the noise it is:
// a font so hidden only falls back to another font, but anything else (a
// chapter, a picture) is a book's content encrypted (DRM). A file is a font by
// its type in the book's manifest or its name's extension. encryption.xml names
// a file by a URI, percent-encoded (My%20Font), where foliate-js has decoded
// the manifest's paths (My Font); a URI that doesn't decode (a stray %) is
// taken as written.
const ENC = 'http://www.w3.org/2001/04/xmlenc#';
const FONT_OBFUSCATIONS = ['http://www.idpf.org/2008/embedding', 'http://ns.adobe.com/pdf/enc#RC'];
const FONT = anyOf(FONT_TYPES);
const FONT_NAME = /\.(?:[ot]tf|ttc|woff2?)$/i;

async function encrypted(epub) {
	const xml = await epub.loadText('META-INF/encryption.xml');
	if (!xml) return false;
	const entries = new DOMParser().parseFromString(xml, 'application/xml').getElementsByTagNameNS(ENC, 'EncryptedData');
	return [...entries].some(entry => {
		const method = entry.getElementsByTagNameNS(ENC, 'EncryptionMethod')[0]?.getAttribute('Algorithm');
		if (FONT_OBFUSCATIONS.includes(method)) return false;
		let path = entry.getElementsByTagNameNS(ENC, 'CipherReference')[0]?.getAttribute('URI') ?? '';
		try { path = decodeURI(path); } catch (e) { /* taken as written */ }
		const type = epub.resources.manifest.find(item => item.href === path)?.mediaType ?? '';
		return !FONT.test(type.toLowerCase()) && !FONT_NAME.test(path);
	});
}

// foliate-js makes the key of a font hidden the IDPF's way with crypto.subtle, which a page over plain HTTP off
// localhost doesn't have, and without it the whole book failed to open. There this key of zeros leaves the font as it
// is, noise: no browser takes it, and the text shows in the next font.
crypto.subtle ??= { digest: async () => new ArrayBuffer(20) };

// All that comes over the network comes first: the book, and every module of
// foliate-js the reader uses (view.js would ask for four of them later). So a
// lost connection is told from a book that can't be read, and a reload helps.
let collapse;

async function load() {
	const [answer, cfi] = await Promise.all([
		fetch(book), import('./foliate/epubcfi.js'), import('./foliate/view.js'), import('./foliate/vendor/zip.js'),
		import('./foliate/epub.js'), import('./foliate/paginator.js'), import('./foliate/fixed-layout.js'),
	]);
	if (!answer.ok) throw new Error(`the book's address answered ${answer.status}`);
	collapse = cfi.collapse;
	return new File([await answer.blob()], 'book.epub');
}

async function start() {
	document.getElementById('book').append(view);
	let file;
	try {
		file = await load();
	} catch (error) {
		fail(error, unloadedLine);
		return;
	}
	try {
		await view.open(file);
		// onBookFile says what each file of the book is at its address: a
		// foliate-js without the hook would leave each file as the book types it,
		// so no book opens.
		if (!view.book.transformTarget) throw new Error('foliate-js gives no book.transformTarget');
		view.book.transformTarget.addEventListener('data', onBookFile);
		if (await encrypted(view.book)) {
			fail(new Error('its content is encrypted'), encryptedLine);
			return;
		}
		// The pages of a book in Arabic, Hebrew or Persian are laid right to left by its language (view.js), whatever its
		// page-progression-direction says (none, or `default`), so the keys, taps and arrows go that way too. A fixed-layout
		// book's pages lie by book.dir alone.
		if (!view.isFixedLayout && view.language.direction === 'rtl') view.book.dir = 'rtl';
		if (view.book.dir === 'rtl') {
			// The next page is to the left there, as the arrow keys and a tap have it: its button too.
			const [prev, next] = turnButtons;
			next.after(prev);
			[prev.textContent, next.textContent] = ['\u203a', '\u2039'];
		}
		view.addEventListener('load', onLoad);
		view.addEventListener('relocate', onRelocate);
		view.addEventListener('link', onLink);
		view.addEventListener('external-link', onExternalLink);
		showTheme();
		if (!view.isFixedLayout) watchLoads();      // the fixed-layout renderer has no lock and no snap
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
view.addEventListener('touchmove', onTouchMove, { passive: false });
view.addEventListener('touchend', onTouchEnd);
turnButtons[0].addEventListener('click', () => go(() => view.prev()));
turnButtons[1].addEventListener('click', () => go(() => view.next()));
start();
