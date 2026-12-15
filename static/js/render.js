// How the page turns a post's text into the HTML it shows: `renderHTML` and what it needs (DOMPurify's `sanitize`,
// markdown-it's renderer, the two caps a Markdown post must pass). A file of its own, loaded after DOMPurify and
// markdown-it and before scripts.js (templates/index.html), so that tests/markdown_shapes.js runs this very file with
// addScriptTag and what it times is what the page runs; scripts.js can't be loaded on a bare page (it reads the
// board's page at once).

// <style> would restyle the whole page (a pasted HTML document could blank it).
function sanitize(html) {
	return DOMPurify.sanitize(html, { FORBID_TAGS: ['style'] });
}

// Markdown is rendered by markdown-it, not marked: markdown-it's time grows with the text, and marked's grew faster
// than the text on shapes anyone can paste to a public board (a list item's long paragraph, deep nesting; docs/deps.md,
// markdown-it). Its options: `html` keeps raw HTML for DOMPurify to clean, as marked did, or shows it as text
// (`rawHTML` below); `linkify` links bare `https://`, `http://` and `ftp://` addresses and e-mail addresses (as
// `mailto:`), but not a bare `www.` address (marked linked it); `breaks` makes a line break a <br>, as before. A
// `//host` address stays text, as marked left it: linkify-it's `//` schema reads up to 10,000 characters at every `//`
// before it rejects one that follows `:` or `/`, so `a` and `://a.b/` repeated held a tab (markdown-it's parse,
// 2026-12-12) 1.2 s at 64 KiB in Chromium, 0.3 s in Firefox, and 32 s at 16 KiB in WebKit, where without the schema it
// takes 0 to 3 ms in all three; the schema linked 7 addresses in 1 of 3,200 real Markdown files, all pieces of one
// configuration example. Removing it is a workaround (docs/limitations.md): the fix belongs in linkify-it.
// A renderer is made at the first Markdown post that needs it, not when this script runs, so one that failed to load
// (an old browser, a blocked file) costs only the Markdown cards their rendering (buildMessage shows each as plain
// text), and the rest of the page works. Two of them, by their `html` option: markdown-it's own advice (the doc comment
// of its `set`) for two configurations is two instances, not options changed on the fly.
const markdownRenderers = new Map();
// The most tokens a Markdown post may make: the length of markdown-it's `parse` list (a paragraph is three tokens, a
// table cell three; the inline parts inside them are not counted). It bounds the block elements a post makes (the
// inline ones, links, emphasis and code, are bounded by the text), and DOMPurify's time follows the elements (a dense
// 64 KiB table, 32,766 elements: 5.4 microseconds each, 83% of its 215 ms in Chromium). It is checked as the blocks are
// read, so that a post of many tables stops at the block after the first padded one (19 of them in 64 KiB, 3.8 million
// tokens: markdown-it's parse alone took 0.9 s in Chromium, and with the rule `renderHTML` cuts the post in 26 ms), and
// again when `parse` is done, as one table's tokens come all at once. A post over it throws, and its card shows its
// text as plain text (buildMessage's catch), as when the renderer is missing. markdown-it pads every row of a table to
// the width of its header, and ends the table (the rows after it are text) once the cells it has padded, net of the
// cells that wider rows have over the header, pass 65,536: a header of 64 columns with rows of one cell is full at
// 1,040 rows, 3.4 KB, with 201,960 tokens (about 60 a character) and 67,700 elements, passes TOKENS_MAX at 2.6 KB, and
// with 256 columns at 1.6 KB (16 columns: 9.1 KB), so no limit on the text's size could stop it. Real posts make far
// fewer: 3,200 Markdown files of 2 to 64 KB came to at most 5,060 tokens (0.22 a character). Nesting makes about 2
// tokens a character, about 131,072 at the 64 KiB bound (lines of 49 nested `- ` make 129,037, and blocks of 99 nested
// `>` with a blank line between 129,042), and a dense table of two cells a row (`table rows` of
// tests/markdown_shapes.js) makes 87,374: they render.
// A table of empty cells makes more, with no padding to stop it: 148,420 tokens at 10,600 rows of 4 columns (the cap
// lets 10,712 rows through), and a table of 64 columns 2.9 tokens a character, which is cut past 50 KiB or so too;
// nobody posts one. 150,000 is under 201,960 and over 131,072. 196,608 (3 a character) was weighed and not taken: in
// Chromium the slowest post under it (nested lists, then padded cells) took 533 ms, against 452 ms at 150,000, and the
// `table rows` shape 215.
const TOKENS_MAX = 150000;
// The most characters (UTF-16 code units: `.length`) of attributes a Markdown post may make, summed over the parsed
// tokens and their children, before anything is rendered. markdown-it copies a link definition's address and title
// into every use of it, and the renderer then writes them out and escapes them each time, so a post's output grows
// with the square of its text from few tokens: `[a]: /` and an address of 32,768 `x`, then `[a] ` 8,190 times (64 KiB)
// is 3 tokens and came to 268 million characters of attributes and of HTML, which held a tab 0.7 to 1.1 s in Chromium
// and WebKit and 0.9 to 7.2 s in Firefox when only a bound on the HTML stood in the way (the post alone on a board at
// 390 px, three runs, measured before this cap) and crashed Firefox on Copy. An `&` in the address, or a `"` or an `&`
// in the title, is worse, as each is escaped to five or six characters at every use (Chromium: 1.4 s of rendering,
// then `Invalid string length`; a `"` in an address is percent-encoded once, to three characters, when the address is
// parsed, and does not grow per use), and so are reference images. Counting the attributes before the render
// stops all of them in 3 to 8 ms in the three engines (the walk takes 0.1 to 0.3 ms for a 64 KiB post in Chromium). A
// post that reuses no definition writes each address and title once, and makes the attributes of its table cells (17
// characters of `text-align:center` on each of the at most 50,000 cells that TOKENS_MAX allows: 850,000) plus up to
// three characters for each byte of its own text (an address is percent-encoded: a `{` is `%7B`, and each byte of a
// character outside ASCII is three characters too). A probe reached 883,582 (772 body rows under an aligned header of
// 64 columns, no text in the cells, then one link whose address is 14,186 `{`, in 64 KiB); among the shapes of
// tests/markdown_shapes.js that reuse no definition and that TOKENS_MAX lets through, the largest is 720,868 (a table
// of 42,404 aligned cells with no text); real documents come to at most 19,156 (99th percentile 1,590: the 3,200
// files). So 1 MiB lets through every such post that TOKENS_MAX does not cut. The slowest post just under it (a
// definition with a title of 100 `"`, used 10,280 times: 1,048,560 characters of attributes, 6.5 million code units of
// HTML, 3 tokens; a use more is cut) took 308 and 316 ms in Chromium in two quiet runs, 1.5 times the `table rows`
// shape, and 1.2 to 1.5 times it in the three engines. A number, not a ratio to the text: the references' 4,000 times
// the text is what held the tab, and quotes nested 99 deep with a blank line between (26 times their text) are only
// slow.
const ATTRS_MAX = 1024 * 1024;
function checkTokens(tokens) {
	if (tokens.length > TOKENS_MAX) throw new RangeError(`Markdown made ${tokens.length} tokens, over ${TOKENS_MAX}`);
}
// `String`, as an ordered list's `start` is a number.
function attrChars(tokens) {
	let sum = 0;
	for (const token of tokens) {
		for (const [, value] of token.attrs || []) sum += String(value).length;
		if (token.children) sum += attrChars(token.children);
	}
	return sum;
}
function makeMarkdownRenderer(html) {
	const md = markdownit({ html: html, linkify: true, breaks: true });
	md.linkify.add('//', null);
	// The first rule tried at every block, so a post of many tables stops at the block after the first padded one.
	md.block.ruler.before('table', 'tokens_max', (state) => {
		checkTokens(state.tokens);
		return false;
	});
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
	const md = markdownRenderers.get(html);
	const env = {};
	const tokens = md.parse(content, env);
	checkTokens(tokens);
	const attrs = attrChars(tokens);
	if (attrs > ATTRS_MAX) throw new RangeError(`Markdown made ${attrs} characters of attributes, over ${ATTRS_MAX}`);
	return sanitize(md.renderer.render(tokens, md.options, env));
}

// WebKit's line breaking of text that runs in both directions grows about with the cube of its length (`a` and `ب`
// alternating, wrapped by .content-container's `overflow-wrap: break-word`: 4,000 of them took Playwright's WebKit 27.2
// about 3 s, 8,000 20 to 33 s, and a 12 KB paste was not drawn in 45 s), and no rule we could state tells the slow
// texts from the fast ones. With `line-break: anywhere` it is fast at any length (`.break-anywhere`, style.css), so a
// post that holds much text that may run right to left gets that class (scripts.js, buildTextElement): it wraps
// mid-word, and its text is untouched (Copy, selection and shaping as before). The fault is WebKit's (bug 336117); this
// is the one workaround (docs/limitations.md).
// The characters that can make right-to-left text: every code point of the blocks that hold Unicode's bidi classes R
// and AL (so their digits, marks and unassigned code points too, and no strong left-to-right one), U+200F (RLM) and the
// three explicit starts of a right-to-left run (RLE, RLO, RLI). A bidi paragraph that holds none of them has no
// right-to-left run (unless its markup sets its direction: raw HTML, which only a board's owner's post renders). An
// astral one is found by its high surrogate: no `u` flag, so the class reads a string's UTF-16 code units, and
// U+10800-10FFF are D802 and D803, U+1E800-1EFFF D83A and D83B. tests/test_page_load.py checks it against Unicode.
const RTL_CAPABLE = /[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFE\u200F\u202B\u202E\u2067\uD802\uD803\uD83A\uD83B]/;
// The most characters (UTF-16 code units, `.length`) a post may hold and still wrap as usual, counted over the blocks
// that hold an RTL_CAPABLE character, each block whole: a plain post's <pre> (whose width no post sets), a rendered
// post's top-level blocks (with the newlines between their elements; nested quotes or lists narrow a block to a
// character a line from 12 deep at 390 px, where the same text takes far longer). Whole, as WebKit lays out a block's
// lines together: a line of 1,600 of `1` and a Samaritan letter alternating took 0.3 s, and with a line of 60,800 Latin
// letters and no space below it 5.0 s, a line of `x` between them too; that line in a paragraph of its own (Markdown)
// cost nothing more. Each bound is where the slowest text found just under it draws in about the time of `a` and `ب`
// alternating at the 64 KiB bound with the class: in Playwright's WebKit 27.2, the post alone on a board, 390 px wide,
// from navigation until laid out (medians of three, 2026-12-14, host load 3 to 8), that post took 317 to 367 ms; the
// line above, the slowest per code unit of 33 shapes of two to four characters repeated, 300 to 313 ms at 1,600 (and
// cheaper split into lines or followed by Latin letters, 1,600 in all) and 351 at 1,700; a heading in 12 nested quotes
// of the same, 223 at 450 and 285 to 298 at 500 (with its 24 newlines, 524 counted: over), 370 to 398 at 550. A
// text's first load takes about twice as long, the 64 KiB post's too (628 ms at 1,600, 615 for that post).
const MIXED_MAX_PLAIN = 1600;
const MIXED_MAX_RENDERED = 500;
// The characters of those `parts` that hold an RTL_CAPABLE character.
function mixedChars(parts) {
	let sum = 0;
	for (const part of parts) if (RTL_CAPABLE.test(part)) sum += part.length;
	return sum;
}
