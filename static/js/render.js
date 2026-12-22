// How the page turns a post's text into the HTML it shows: `renderHTML` and what it needs (DOMPurify's `sanitize`,
// markdown-it's renderers). A file of its own, loaded after DOMPurify and markdown-it and before scripts.js
// (templates/index.html), so that tests/markdown_shapes.js runs this very file with addScriptTag and what it times is
// what the page runs; scripts.js can't be loaded on a bare page (it reads the board's page at once).

// <style> would restyle the whole page (a pasted HTML document could blank it).
function sanitize(html) {
	return DOMPurify.sanitize(html, { FORBID_TAGS: ['style'] });
}

// Markdown is rendered by markdown-it, not marked: markdown-it's time grows with the text, and marked's grew faster
// than the text on shapes anyone can paste to a public board (a list item's long paragraph, deep nesting; docs/deps.md,
// markdown-it). Its options: `html` keeps raw HTML for DOMPurify to clean, as marked did, or shows it as text
// (`rawHTML` below); `linkify` links bare `https://`, `http://` and `ftp://` addresses and e-mail addresses (as
// `mailto:`), but not a bare `www.` address (marked linked it); `breaks` makes a line break a <br>, as before. A
// `//host` address stays text, as on the board today: the links linkify-it's `//` schema makes in real files are none
// anyone wants (registry configuration keys, pieces of paths such as `//a.py`). `maxNesting` bounds the work that
// nested constructs multiply: 30 is nearly three times the deepest of 23,369 real Markdown files (level 11; a list
// takes two levels).
// A renderer is made at the first Markdown post that needs it, not when this script runs, so one that failed to load
// (an old browser, a blocked file) costs only the Markdown cards their rendering (buildMessage shows each as plain
// text), and the rest of the page works. Two of them, by their `html` option: markdown-it's own advice (the doc comment
// of its `set`) for two configurations is two instances, not options changed on the fly.
const markdownRenderers = new Map();
// The most cells markdown-it may add to a post's table rows that are shorter than their header; over it the table ends
// and its other rows show as text. At markdown-it's own limit, 100,000, 5 KB of such a table after nested lists took
// 3.6 to 5.2 times as long as a dense 64 KiB table in the three engines, at 8,000 1.6 to 1.8 times; no real Markdown
// file of 16,300 needs more than 55 (docs/deps.md, markdown-it).
const PADDED_CELLS_MAX = 8000;
function makeMarkdownRenderer(html) {
	const md = markdownit({ html: html, linkify: true, breaks: true, maxNesting: 30 });
	md.linkify.add('//', null);
	return md;
}
// `rawHTML`: a Markdown post's raw HTML is kept for DOMPurify only when it is `true`; anything else (left out too)
// shows it as text (markdown-it's raw HTML rules are off with `html: false`, so the renderer escapes it), and the
// browser never parses it. scripts.js passes `true` on a board only its owner may post to, where a post that holds the
// tab is the owner's own (docs/limitations.md); on a board anyone may post to, the browser's parse of raw HTML can hold
// every visitor's tab for many seconds, or crash it: it rebuilds each formatting element still open in every block, so
// a Markdown post of `**x**`, then `<p>`, 4,000 `<b class=N>` tags left open and `<p>a` held Chromium 160's page 18 s,
// and one of 2,000 `<b class=N><div>`, then 2,000 `</b>`, crashed the tab (2026-12-13, the post alone on a board).
function renderHTML(content, mode, rawHTML) {
	if (mode !== 'markdown') return sanitize(content);
	const html = rawHTML === true;
	if (!markdownRenderers.has(html)) markdownRenderers.set(html, makeMarkdownRenderer(html));
	return sanitize(markdownRenderers.get(html).render(content, { tableCellBudget: PADDED_CELLS_MAX }));
}
