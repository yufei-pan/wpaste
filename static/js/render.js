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
// Where raw HTML is kept (`rawHTML` below), these are tags. Anything else in angle brackets shows as the text it is, as
// every tag does where raw HTML is not kept: it is most often a word (`<int>`, `<post-id>`, "the <script> tag").
// - A comment, which stays hidden.
// - A tag of HTML's elements for text, lists, tables and pictures.
// - An element that draws or plays, whole: from an opening tag with an attribute to the first closing one, with no
//   backtick between (it is Markdown's code there) and no second opening one. So none is left open over what follows.
const TAG = /<(?:!--|\/?(?:a|abbr|acronym|article|aside|b|bdi|bdo|big|blockquote|br|caption|center|cite|code|col|colgroup|dd|del|details|dfn|div|dl|dt|em|figcaption|figure|font|footer|h[1-6]|header|hgroup|hr|i|img|ins|kbd|li|main|mark|marquee|nav|nobr|ol|p|picture|pre|q|rp|rt|ruby|s|samp|section|small|source|span|strike|strong|sub|summary|sup|table|tbody|td|tfoot|th|thead|time|tr|tt|u|ul|var|wbr)(?=[\s\/>])|(audio|math|meter|progress|svg|video)\s(?:(?!<\1\s)[^`])*?<\/\1\s*>)/iy;
const TAG_OR_LESS = new RegExp(`${TAG.source}|<`, 'gi');
function tagAt(text, at) {
	TAG.lastIndex = at;
	return TAG.exec(text);
}
// Where the closing tag of an SVG or a video ends its line (asked at the end of TAG's match), and where it begins it
// (asked of the match; a quote's marks stand among the blanks before it).
const ENDS_LINE = /[ \t]*$/my, BEGINS_LINE = /\n[ \t>]*<\/[^<]*$/;
// Chinese, Japanese and Korean put no space between a mark and the next word, so by CommonMark's rule the second `**` of
// `**结论：**可以上线` closes nothing and all four stars show. A run of two or more `*` or `~` beside one of these characters
// opens before anything but a blank or a closing mark (CLOSING), and closes after anything but a blank or an opening one
// (OPENING); at those marks CommonMark's rule stands: `王**、李**` is two masked names, and `**kwargs 参数（**必填**）` is one
// bold word. So does it for a single `*`: less than the published amendment (docs/deps.md, markdown-it).
const CJK = /[\u1100-\u11FF\u2E80-\uA4CF\uA960-\uA97F\uAC00-\uD7FF\uF900-\uFAFF\uFE30-\uFE6F\uFF01-\uFFEE\u{1B000}-\u{1B2FF}\u{20000}-\u{3FFFF}]/u;
const CLOSING = /[\p{Pe}\p{Pf},;:!?、，。；：！？…]/u;
const OPENING = /[\p{Ps}\p{Pi}]/u;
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
				run.can_open ||= /\S/.test(after) && !CLOSING.test(after);
				run.can_close ||= /\S/.test(before) && !OPENING.test(before);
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
		// markdown-it's own two rules for raw HTML, each asked only where a tag starts.
		const own = (part, name) => {
			const { ruler } = markdownit()[part];
			ruler.enableOnly(name);
			return ruler.getRules('')[0];
		};
		const inlineTag = own('inline', 'html_inline'), blockOfTags = own('block', 'html_block');
		md.inline.ruler.at('html_inline', (state, silent) => {
			const tag = tagAt(state.src, state.pos);
			if (!tag?.[1]) {
				const links = state.linkLevel;
				if (!tag || !inlineTag(state, silent)) return false;
				// A bare <a> that nothing closes is a word (below), not the start of a link: an address after it is linked
				// as one, its `_` and `*` no emphasis.
				if (/^<a>/i.test(state.src.slice(state.pos - 3, state.pos)) && !(state.closesA ??= /<\/a\s*>/i.test(state.src))) {
					state.linkLevel = links;
				}
				return true;
			}
			if (!silent) state.push('html_inline', '', 0).content = tag[0];
			state.pos += tag[0].length;
			return true;
		});
		// In a paragraph, an opening tag with no attribute is a word too (`-t <s>`, "the <details> element") when no closing
		// one of its name follows it there; <br>, <hr> and <wbr> have none. Asked of the finished tokens, among which what a
		// code span names is no closing tag. From the end, by index: Safari before 16 has no toReversed.
		md.inline.ruler2.push('words', ({ tokens }) => {
			let closed;		// made at the first tag: a table has thousands of cells without one
			for (let at = tokens.length - 1; at >= 0; at--) {
				const token = tokens[at];
				if (token.type !== 'html_inline') continue;
				closed ??= new Set(['br', 'hr', 'wbr']);
				const [, slash, name, bare] = /^<(\/?)(\w+)(>)?/.exec(token.content) || [];
				if (slash) closed.add(name.toLowerCase());
				else if (bare && !closed.has(name.toLowerCase())) token.type = 'text';
			}
		});
		md.block.ruler.at('html_block', (state, line, end, silent) => {
			// Asked at each line once for every quote and list around it, so one character is looked at first: with the
			// pattern at each, 64 KiB of lines under 99 quotes took twice as long to read.
			if (state.src[state.bMarks[line] + state.tShift[line]] !== '<') return false;
			const tagOn = (line) => tagAt(state.src, state.bMarks[line] + state.tShift[line]);
			// Of a match TAG has just made: an SVG or a video with nothing but blanks after its closing tag on that line.
			const endsLine = (tag) => {
				ENDS_LINE.lastIndex = TAG.lastIndex;
				return tag?.[1] && ENDS_LINE.test(state.src);
			};
			// Whether that match, which starts on line `at`, runs past what holds the line: a quote (which ends at `end`), or
			// a list item, at a line indented less than it.
			const outruns = (at) => {
				while (++at < end && state.bMarks[at] < TAG.lastIndex) {
					if (!state.isEmpty(at) && state.sCount[at] < state.blkIndent) return true;
				}
				return TAG.lastIndex > state.eMarks[at - 1];
			};
			const tag = tagOn(line);
			if (!tag) return false;
			// Such a one at a line's start is a block of raw HTML whatever its first line looks like: an opening tag over
			// several lines, or more after it on that line.
			if (!silent && endsLine(tag) && !outruns(line)) state.push('html_block', '', 0).map = [line, state.line = line + 1];
			else if (!blockOfTags(state, line, end, silent)) return false;
			if (silent) return true;
			// A blank line ends a block, but not inside an SVG or a video that starts a line of it and whose closing tag
			// begins or ends a line: one left open, with its closing tag only named in the prose below, takes nothing along.
			for (let at = line; at < state.line; at++) {
				const inner = tagOn(at);
				if (endsLine(inner) || (inner?.[1] && BEGINS_LINE.test(inner[0]))) {
					while (state.line < end && state.bMarks[state.line] < TAG.lastIndex) state.line++;
				}
			}
			state.tokens.at(-1).content = state.getLines(line, state.line, state.blkIndent, true)
				.replace(TAG_OR_LESS, (found) => found === '<' ? '&lt;' : found);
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
