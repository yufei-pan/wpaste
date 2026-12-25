// How the page turns a post's text into the HTML it shows: `renderHTML` and what it needs (DOMPurify's `sanitize`,
// markdown-it's renderers). A file of its own, loaded after DOMPurify and markdown-it and before scripts.js
// (templates/index.html), so that tests/markdown_shapes.js runs this very file with addScriptTag and what it times is
// what the page runs; scripts.js can't be loaded on a bare page (it reads the board's page at once).

// A post is drawn inside the page, beside the page's own controls and under the visitor's login, so nothing in it may
// act as the page. DOMPurify lets no script through; `sanitize` also takes out:
// - <style>: it would restyle the whole page (a pasted HTML document could blank it);
// - <form> (what it holds stays): the browser would send it to any address, the board's own too. The page's policy
//   refuses that as well (PAGE_CSP in app.py); each is enough without the other;
// - `popover` and `command`: what they open is drawn above the whole page, where all else in a post stays in its box;
// - the page's names, and other posts': every id and name in a post gets the prefix `user-content-<its message's id>-`
//   (the hook below), so the page never finds a post's element where it looks for its own (getElementById gives the
//   document's first), and two posts made from one template keep to themselves.
let namePrefix;		// of the post being cleaned
let postNames;		// its elements' names, read at its first link that may mean a place outside it
function sanitize(html, id) {
	namePrefix = `user-content-${id}-`;
	postNames = null;
	return DOMPurify.sanitize(html, { FORBID_TAGS: ['style', 'form'], FORBID_ATTR: ['popover', 'command'] });
}

// A post's names, and its references to them, get the prefix, so that the references go on working (a table of contents,
// a label, the arrowheads and gradients of an inline SVG) and never reach an element of the page's or of another post's
// (a label clicks what it names). Each row: the attributes, and the place in their value where a name starts.
const REFERENCES = [
	[/^(id|name)$/, /^/],
	[/^(for|list|headers|aria-(activedescendant|controls|describedby|details|errormessage|flowto|labelledby|owns))$/, /(^|\s)(?=\S)/g],
	[/^((xlink:)?href|usemap)$/, /^#(?=.)/],
	[/^(style|fill|stroke|filter|mask|clip-path|marker-(start|mid|end))$/, /url\(\s*["']?#/gi],
];
// Where no `#` is in the value, only these hold a name; most attributes of a big post (a table cell's style, a link's
// address) are done with after this one look.
const HOLDS_NAMES = /^(id|name|for|list|headers|aria-)/;
// A link to the top of the page (`#top`, in any case) or to another post's card (`#message-<id>`) stays as it is,
// unless the post has an element of that name. No element of a post can have a card's id, its names all being prefixed.
const OUTSIDE = /^#(top|message-[a-z0-9]{8})$/i;
DOMPurify.addHook('uponSanitizeAttribute', (element, attribute) => {
	const { attrName, attrValue } = attribute;
	if (!attrValue.includes('#') && !HOLDS_NAMES.test(attrName)) return;
	if (OUTSIDE.test(attrValue) && /^(xlink:)?href$/.test(attrName)) {
		// A form's own properties can be hidden by its fields' names, and forms are taken out: none is asked.
		postNames ??= new Set(Array.from(element.getRootNode().querySelectorAll('[id]:not(form), a[name]'),
			(named) => [named.getAttribute('id'), named.getAttribute('name')]).flat());
		const name = attrValue.slice(1);
		if (!postNames.has(name) && !postNames.has(namePrefix + name)) return;
	}
	for (const [names, start] of REFERENCES) {
		if (names.test(attrName)) attribute.attrValue = attribute.attrValue.replace(start, (found) => found + namePrefix);
	}
});

// Markdown is rendered by markdown-it, not marked, whose time grew faster than the text on shapes anyone can paste to a
// public board (a list item's long paragraph, deep nesting; docs/deps.md, markdown-it). The shapes tried on markdown-it
// say nothing of the ones that weren't, so its parse has a time limit too (`inTime`, below). Its options: `html` keeps
// raw HTML for DOMPurify to clean, as marked did, or shows it as text (`rawHTML` below); `linkify` links bare
// `https://`, `http://` and `ftp://` addresses and e-mail addresses (as `mailto:`), but not a bare `www.` address
// (marked linked it); `breaks` makes a line break a <br> in a paste, and not in a Markdown file (the mode
// 'markdown-file'), whose lines are often wrapped by hand: there it is a space, as in every Markdown viewer, and two
// spaces or a backslash at a line's end still break. A `//host` address stays text, as on the board
// today: the links linkify-it's `//` schema makes in real files are none anyone wants (registry configuration keys,
// pieces of paths such as `//a.py`).
// A renderer is made at the first Markdown post that needs it, not when this script runs, so one that failed to load
// (an old browser, a blocked file) costs only the Markdown cards their rendering (buildMessage shows each as plain
// text), and the rest of the page works. One for each pair of `html` and `breaks`: markdown-it's own advice (the doc
// comment of its `set`) for two configurations is two instances, not options changed on the fly.
const markdownRenderers = new Map();
// The most cells markdown-it may add to a post's table rows that are shorter than their header; over it the table ends
// and its other rows show as text. At markdown-it's own limit, 100,000, 5 KB of such a table after nested lists took
// 3.2 to 4.7 times as long as a dense 64 KiB table in the three engines, at 8,000 1.5 to 2.4 times (without the layout);
// no real Markdown file of 16,300 needs more than 55 (docs/deps.md, markdown-it).
const PADDED_CELLS_MAX = 8000;
// The most elements (emphasis, links, code spans, pictures, line breaks) one paragraph may hold when a post is first
// drawn. A browser lays a paragraph out as one piece, in time that can grow much faster than its elements: 32 KiB of
// code spans in nested quotes held WebKit for 15.6 s, and short lines of right-to-left text in emphasis held Firefox
// for over 15 s. Of 22,427 real Markdown files, the longer ones cut to 64 KiB, three have a paragraph with more, at
// most 784 (2026-12-25), and show their source first.
const PARAGRAPH_PARTS_MAX = 500;
// Where raw HTML is kept (`rawHTML` below), what looks like a tag is one only when its name is among SHOWN, HTML's
// elements that show what is written in them, or among CLOSED, from an opening one to its closing one, neither of them
// named in a code span. Anything else shows as the text it is, as every tag does where raw HTML is not kept, and so does
// a bare `<area>`, `<img>`, `<input>`, `<source>` or `<track>`, with no attribute to say what it holds: such a tag is
// most often a word of the text (`<int>`, `wpaste get <post-id>`, `cp <source> <dest>`, "the <script> tag"), and as a
// tag it took itself out of its line, or with it all that followed (`<script>`, `<path>`, `<dialog>`). A comment stays
// hidden. An element of SHOWN left open does what it does, as on GitHub (`<details>` hides what follows, `<s>` strikes
// it).
const SHOWN = /^(?:a|abbr|acronym|address|area|article|aside|b|bdi|bdo|big|blockquote|br|button|caption|center|cite|code|col|colgroup|dd|del|details|dfn|div|dl|dt|em|fieldset|figcaption|figure|font|footer|h[1-6]|header|hgroup|hr|i|img|input|ins|kbd|label|legend|li|main|map|mark|marquee|nav|nobr|ol|p|picture|pre|q|rt|ruby|s|samp|section|small|source|span|strike|strong|sub|summary|sup|table|tbody|td|tfoot|th|thead|time|tr|track|tt|u|ul|var|wbr)$/i;
// These hide the text in them, hold tags of their own, or are oftener a word of the text (`cd <dir>`), so they are tags
// only from an opening one to its closing one, with every tag between the two (an SVG's `<path>`).
const CLOSED = /^(?:audio|canvas|data|datalist|dialog|dir|math|menu|meter|output|progress|rp|search|select|svg|template|video)$/i;
// Where in `text` a tag that is one starts, or a comment. A code span on one line is stepped over, as what it names is a
// word of the text that opens and closes nothing. In one pass, as a post may hold thousands.
function tagsIn(text) {
	// `waiting`: where the tags that are none yet start; `open`: by CLOSED name, where in `waiting` its open ones are.
	const tags = new Set(), waiting = [], open = new Map();
	for (const { 0: found, index, 1: end, 2: name } of text.matchAll(/``.*?``|`[^`\n]*`|<(?:!--|(?!(?:area|img|input|source|track)>)(\/?)([a-z][^\s\/<>]*))/gi)) {
		if (found[0] === '`') continue;
		if (!name || SHOWN.test(name)) { tags.add(index); continue; }
		waiting.push(index);
		if (!CLOSED.test(name)) continue;
		const key = name.toLowerCase();
		if (!open.has(key)) open.set(key, []);
		if (!end) { open.get(key).push(waiting.length - 1); continue; }
		const from = open.get(key).pop();
		if (from === undefined) continue;
		for (const at of waiting.splice(from)) tags.add(at);
		// An element opened between the two and not closed there is closed by no later tag.
		for (const places of open.values()) while (places.at(-1) >= waiting.length) places.pop();
	}
	return tags;
}
// Chinese, Japanese and Korean put no space between a mark and the next word, so by CommonMark's rule the second `**` of
// `**结论：**可以上线` closes nothing and all four stars show. A run of two or more `*` or `~` beside one of these characters
// opens and closes wherever no blank stops it. A single `*` keeps CommonMark's rule, so that the stars of a formula or of
// a masked name stay (`单价*（1+税率）*数量`, `张*、李*`): less than the published amendment (docs/deps.md, markdown-it).
const CJK = /[\u1100-\u11FF\u2E80-\uA4CF\uA960-\uA97F\uAC00-\uD7FF\uF900-\uFAFF\uFE30-\uFE6F\uFF01-\uFFEE\u{1B000}-\u{1B2FF}\u{20000}-\u{3FFFF}]/u;
// `inTime` is a rule tried first at every block and at every inline token; it matches nothing, and throws once the
// parse has run past the limit `renderHTML` was given.
function makeMarkdownRenderer(html, breaks) {
	const md = markdownit({ html: html, linkify: true, breaks: breaks });
	md.linkify.add('//', null);
	md.inline.State = class extends md.inline.State {
		scanDelims(start, canSplitWord) {
			const run = super.scanDelims(start, canSplitWord), end = start + run.length;
			// The whole character on each side (a rare Chinese one is two code units); none counts as a blank.
			const before = this.src.codePointAt(start - 2) > 0xFFFF ? this.src.slice(start - 2, start) : this.src[start - 1] ?? ' ';
			const after = end < this.posMax ? String.fromCodePoint(this.src.codePointAt(end)) : ' ';
			if (canSplitWord && run.length > 1 && (CJK.test(before) || CJK.test(after))) {
				run.can_open = /\S/.test(after);
				run.can_close = /\S/.test(before);
			}
			return run;
		}
	};
	const inTime = (state) => {
		if (performance.now() > state.env.deadline) throw new Error('its Markdown takes too long to read');
		return false;
	};
	md.block.ruler.before('table', 'in_time', inTime);
	md.inline.ruler.before('text', 'in_time', inTime);
	if (html) {
		// markdown-it's own two rules for raw HTML, each asked only where a tag starts, or a comment.
		const own = (part, name) => {
			const { ruler } = markdownit()[part];
			ruler.enableOnly(name);
			return ruler.getRules('')[0];
		};
		const inlineTag = own('inline', 'html_inline'), blockOfTags = own('block', 'html_block');
		const starts = (state, at) => state.src[at] === '<' && (state.tags ??= tagsIn(state.src)).has(at);
		// A paragraph, a list item and the like are judged by their own text alone. A closing tag there whose opening one a
		// block of raw HTML kept (`<video>`, then a blank line) is a tag all the same, by `env.opened`: as text it would leave
		// the element open over all that follows.
		const closing = /<\/([a-z][^\s\/<>]*)/iy;
		const closesOpened = (state, at) => {
			closing.lastIndex = at;
			return state.env.opened?.has(closing.exec(state.src)?.[1].toLowerCase());
		};
		md.inline.ruler.at('html_inline', (state, silent) =>
			(starts(state, state.pos) || closesOpened(state, state.pos)) && inlineTag(state, silent));
		md.block.ruler.at('html_block', (state, line, end, silent) => {
			let at = state.bMarks[line] + state.tShift[line];
			// Such a closing tag alone on its line also ends the paragraph before it (`silent` asks that): inside a paragraph
			// the browser ignores `</video>`, and the video would still take all that follows.
			if (silent && closesOpened(state, at) && /^<\/[a-z]+\s*>\s*$/i.test(state.src.slice(at, state.eMarks[line]))) return true;
			if (!starts(state, at) || !blockOfTags(state, line, end, silent)) return false;
			// markdown-it passes such a block through whole, its lines without their indents and quote marks: so each `<` in
			// it is the post's next one from where the block starts, and is text unless a tag of the post's starts there.
			if (!silent) {
				const block = state.tokens.at(-1);
				block.content = block.content.replace(/<([a-z]*)/gi, (found, name) => {
					at = state.src.indexOf('<', at);
					if (!state.tags.has(at++)) return '&lt;' + name;
					if (CLOSED.test(name)) (state.env.opened ??= new Set()).add(name.toLowerCase());
					return found;
				});
			}
			return true;
		}, { alt: ['paragraph', 'reference', 'blockquote'] });
	}
	// The last rule of all, so that it counts the links `linkify` makes. Each token with a tag counts, but one that closes
	// it: it makes an element, but for a line end in a file (`breaks` off), which counts all the same; a picture's alt
	// text makes none.
	const isPart = (token) => token.tag && token.nesting >= 0;
	md.core.ruler.push('parts_max', (state) => {
		if (state.env.deadline === Infinity) return;
		for (const { children } of state.tokens) {
			if (children && children.filter(isPart).length > PARAGRAPH_PARTS_MAX) {
				throw new Error('one of its paragraphs has too many parts');
			}
		}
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
// `ms`: how long the parse of a Markdown post may run before it throws; with none given, as long as it takes, and a
// paragraph may hold any number of parts.
function renderHTML(content, mode, rawHTML, id, ms = Infinity) {
	if (mode === 'html') return sanitize(content, id);
	const html = rawHTML === true, breaks = mode !== 'markdown-file', key = `${html} ${breaks}`;
	if (!markdownRenderers.has(key)) markdownRenderers.set(key, makeMarkdownRenderer(html, breaks));
	const env = { tableCellBudget: PADDED_CELLS_MAX, deadline: performance.now() + ms };
	return sanitize(markdownRenderers.get(key).render(content, env), id);
}
