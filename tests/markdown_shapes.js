// The by-hand check of the page's Markdown renderer (docs/deps.md, markdown-it, "Updating it"): a list of text shapes
// that make a Markdown parser's time, or its output, grow faster than the text (made by hand from reviews and sweeps,
// not every such shape), each made at 16 KiB and at 64 KiB (TEXT_POST_MAX, the most a text post holds; one shape is a
// short text, as its comment says) and drawn as the page draws a post under each of its renderers (`RENDERERS`):
// render.js's own `renderHTML`, for a paste and for a `.md` file (mode 'markdown-file', whose line ends are no breaks),
// each with its `trusted` argument true (raw HTML kept for DOMPurify, as on a board only its owner may post to) and
// false (raw HTML shown as text and a picture as a link, which a stranger's Markdown gets on a board anyone may post to). render.js is loaded with addScriptTag (so what is timed is what the page runs, options included), then the
// post goes into a `.markdown-body` in a card of the page's structure (`PAGE`), 390 px wide, with static/css/style.css
// loaded, and its layout is forced, as the layout of what a post draws can hold a tab however quick its parse. In
// WebKit, Chromium and Firefox. Copy this file, static/js/vendor/markdown-it.min.js, static/js/vendor/purify.min.js,
// static/js/render.js and static/css/style.css into a folder the Playwright browser can read, set DIR in the copy to
// that folder, and run the copy with the Playwright MCP's browser_run_code_unsafe (`filename`). A call over 300 s is
// aborted by the tool while its browser keeps running, and the Playwright container's memory is limited: to run one
// engine at a time, shorten ENGINES (and RENDERERS) in the copy (each renderer has a page of its own: Firefox's page
// crashed with two in one). It answers, per engine and renderer, the five slowest shapes and every shape that broke a
// rule below or was not run (every line names its renderer); `over` empty under every renderer in all three engines is
// a pass (a shape is not run when its 16 KiB run is over SKIP_MS, and then `over` names it as that and as nothing else;
// when REF itself is not run no ratio is judged, and `over` says so). The shapes run with no limit on the parse
// (renderHTML's `ms`), and so none on a paragraph's parts. That each of the three rules that need a limit cuts a post
// past it is checked on its own (`checkLimit`), with a clock that only counts how often it is read: no timing decides
// it, and `over` names what failed there too.
// The rules, for each shape under each renderer, judged at 64 KiB:
// - It renders: a shape that throws would show its source.
// - It takes at most RATIO times the 64 KiB table (`table rows`, a dense table) of the same renderer, whose time is REF
//   in the same run, which takes out most of a busy host's load, not all: what a visitor waits for is the 64 KiB post,
//   and the bound on the text makes this the worst case for what Markdown itself makes. Raw HTML's own parse is outside
//   it, so no shape that holds a tab by that parse alone is here (docs/limitations.md, the raw HTML on a private or read
//   board). RATIO is 4: above what the slowest shapes take (docs/deps.md has the slowest) and under the 6 times REF and
//   more that marked 12.0.2 took. A run over RATIO is run again before a shape is called over (step 4 of "Updating it"
//   in docs/deps.md), and the rerun decides. A shape that grows faster than its text but costs less than RATIO times REF
//   at the bound passes: a visitor waits for the post at the bound, and the text has one.
// - A 16 KiB run of it, the first, takes at most SKIP_MS, or the shape is not run at 64 KiB and fails: a shape that
//   grows with the square of its text takes 16 times as long at 4 times the size, so one second there is 16 s at 64
//   KiB, which would hold the check too (a `//` schema that read 10,000 characters at each `//` took 6 s at 8 KiB and
//   32 s at 16 KiB in WebKit). On a host so busy that REF itself takes a second, raise it in the copy.
// - It is no longer than 64 KiB (the shapes are made to fill it, not to pass it).
async (page) => {
  const DIR = '';
  if (!DIR) throw new Error('set DIR to the folder that holds markdown-it.min.js, purify.min.js, render.js and style.css');
  const ENGINES = ['webkit', 'chromium', 'firefox'];
  const REF = 'table rows', RATIO = 4, SKIP_MS = 1000;
  const RENDERERS = [['raw HTML kept', true, 'markdown'], ['raw HTML as text', false, 'markdown'],
    ['a file, raw HTML kept', true, 'markdown-file'], ['a file, raw HTML as text', false, 'markdown-file']];
  // The elements around a Markdown post's `.markdown-body` on the page (templates/index.html, buildMessage in
  // static/js/scripts.js), and a phone's width, where text wraps into the most lines.
  const PAGE = '<!DOCTYPE html><meta name="viewport" content="width=device-width, initial-scale=1.0">' +
    '<div class="container"><div class="layout"><main class="main"><div id="messages">' +
    '<div class="message"><div class="content-container"></div></div></div></main></div></div>';
  const VIEWPORT = { width: 390, height: 844 };
  const pw = page.context().browser().browserType()._playwright;
  const out = {};
  for (const engine of ENGINES) {
    const browser = await pw[engine].launch(engine === 'chromium'
      ? { headless: true, channel: 'chromium', args: ['--no-sandbox'] } : { headless: true });
    try {
      out[engine] = {};
      for (const renderer of RENDERERS) {      // each in a page of its own: Firefox's crashed with two in one
        const p = await (await browser.newContext({ viewport: VIEWPORT })).newPage();
        await p.setContent(PAGE);
        await p.addStyleTag({ path: `${DIR}/style.css` });
        await p.addScriptTag({ path: `${DIR}/purify.min.js` });
        await p.addScriptTag({ path: `${DIR}/markdown-it.min.js` });
        await p.addScriptTag({ path: `${DIR}/render.js` });
        out[engine][renderer[0]] = await p.evaluate(([REF, RATIO, SKIP_MS, [renderer, raw, mode]]) => {
          const fill = (unit, n, head = '', tail = '') =>
            head + unit.repeat(Math.max(0, Math.floor((n - head.length - tail.length) / unit.length))) + tail;
          const climb = (indent, marker, n, depth = Infinity) => {  // lines nested one deeper each, again from the top
            let one = '';
            for (let i = 0; i < depth; i++) {
              const line = indent(i) + marker + 'a\n';
              if (one.length + line.length > n) break;
              one += line;
            }
            return fill(one + '\n', n);
          };
          const spaces = (i) => '  '.repeat(i), tabs = (i) => '\t'.repeat(i >> 1) + (i & 1 ? '  ' : '');
          const columns = (count, rule) => '|a'.repeat(count) + '|\n' + ('|' + rule).repeat(count) + '|\n';
          const ladder = (ch, n, after = 'a ') => {
            let s = '';
            for (let i = 1; s.length + i + 2 <= n; i++) s += ch.repeat(i) + after;
            return s;
          };
          const lines = (lead, n) => fill(lead + 'a\n', n);        // every line the same lead
          const lazy = (head, n) => fill('b\n', n, head);          // a head, then lines of `b`
          const prose = 'the quick brown fox jumps over the lazy dog, again\n';
          // A header of 64 columns and rows of one cell, which markdown-it pads to the header's width: 1,587 rows, 5
          // KB, need the 100,000 cells it adds to a document at most when given no lower limit (render.js gives it one)
          const PADDED = columns(64, '-') + '|a\n'.repeat(1587);
          const lines49 = (n) => lines('- '.repeat(49), n);        // lines of "- " x 49, as the shape of that name
          // 11 punycoded labels, the last with a `_` right after it, so that what they make is no host after all
          const PUNY = ('xn--' + 'a'.repeat(20) + '.').repeat(10) + 'xn--' + 'a'.repeat(20) + '_ ';
          const SHAPES = {
            // emphasis, links, autolinks, HTML, code spans (the 38 of the 2026-12-09 review, and more)
            '**a ': (n) => fill('**a ', n), '*a ': (n) => fill('*a ', n), '_a ': (n) => fill('_a ', n),
            '***a ': (n) => fill('***a ', n), '~~a ': (n) => fill('~~a ', n), 'a** ': (n) => fill('a** ', n),
            '*': (n) => fill('*', n), '_': (n) => fill('_', n), '[a](/': (n) => fill('[a](/', n),
            '[a](<': (n) => fill('[a](<', n), '[a](/ "': (n) => fill('[a](/ "', n), '[': (n) => fill('[', n),
            '![': (n) => fill('![', n), '](': (n) => fill('](', n), '[]': (n) => fill('[]', n),
            '[[[ then ](': (n) => '['.repeat(n / 2) + ']('.repeat(n / 4), '[a]: /': (n) => fill('[a]: /\n', n),
            'refs [a][a]': (n) => fill('[a][a] ', n, '[a]: /x\n\n'),
            // a definition's address and title are copied into every use of it: markdown-it stops at 100,000 characters
            // of them in a document, and the uses after that are text (15.0.3 did not stop: the second shape was 268
            // million characters of HTML). An `&` in the address, and an `&` or `"` in the title, is five or six
            // characters of HTML at each use
            'refs, title of 100 "': (n) => fill('[a] ', n, `[a]: /x '${'"'.repeat(100)}'\n\n`),
            'refs, long address': (n) => fill('[a] ', n, '[a]: /' + 'x'.repeat(n >> 1) + '\n\n'),
            'refs, long address of &': (n) => fill('[a] ', n, '[a]: /' + '&'.repeat(n >> 1) + '\n\n'),
            'refs, long title of "': (n) => fill('[a] ', n, '[a]: /x (' + '"'.repeat(n >> 1) + ')\n\n'),
            'ref images, long address': (n) => fill('![a] ', n, '[a]: /' + '&'.repeat(n >> 1) + '\n\n'),
            // a picture with no words, which a stranger's Markdown shows as a link in the words of its address (render.js,
            // ADDRESS_SHOWN): markdown-it writes each `"` of it as three characters. `ب` is two bytes of the post's 64 KiB
            'a picture with no words, a long address': (n) => fill('"', n - 1, '**x** ب ![](<', '>)'),
            // as many of them in a paragraph as PARAGRAPH_PARTS_MAX lets through, beside a right-to-left word
            'pictures with no words x 499 a paragraph': (n) => {
              const one = `![](<${'"'.repeat(66)}>)`;
              let text = '**x**';
              for (let i = 0; text.length + one.length + 20 < n; i++) text += (i % 499 ? '' : '\n\nب ') + one;
              return text;
            },
            // images in each other's alt texts, around brackets in each other, as deep as markdown-it's maxNesting lets
            // through, around many lines: 15.2.0 read the lines again for each image and, in it, for each bracket, and
            // looked each bracket's text up among the definitions
            'images x 50, brackets x 49, around lines': (n) =>
              fill('a\n', n, '!['.repeat(50) + '['.repeat(49), ']'.repeat(49) + '](b)'.repeat(50) + '\n\n[a]: /'),
            // an unquoted attribute value with a no-break space in it: at each such attribute markdown-it 15.0.3 had
            // twice as many ways to read the tag, so 26 of them (160 characters, 2.8 to 10.5 s) at either size
            '<a a=b\\u00a0c x 26': () => '<a' + ' a=b\u00a0c'.repeat(26) + ' "',
            '<a ': (n) => fill('<a ', n),
            '<!--': (n) => fill('<!--', n), '<': (n) => fill('<', n), '<http://': (n) => fill('<http://', n),
            '<a@b': (n) => fill('<a@b', n), '&#': (n) => fill('&#', n), 'www.': (n) => fill('www.', n),
            'a then @': (n) => fill('a', n, '', '@'), 'a.@': (n) => fill('a.', n, '', '@'),
            'emails a@b.co': (n) => fill('a@b.co ', n), 'urls http://a.b/': (n) => fill('http://a.b/ ', n),
            'http:// then a.a.a': (n) => fill('a.', n, 'http://'), '`': (n) => fill('`', n),
            '``a': (n) => fill('``a', n), 'backtick ladder': (n) => ladder('`', n), 'star ladder': (n) => ladder('*', n),
            'underscore ladder': (n) => ladder('_', n), '\\*': (n) => fill('\\*', n),
            // runs of stars beside Chinese, where each opens and closes (render.js, CJK). A Chinese character is three bytes
            // of the post's 64 KiB
            '**重。': (n) => fill('**重。', n / 2), '重*': (n) => fill('重*', n / 2),
            'star ladder in Chinese': (n) => ladder('*', n - 1000, '重'), 'stars between Chinese': (n) => fill('*', n - 4, '重', '重'),
            // tags that are text, those inside a block of raw HTML, an SVG left open and a lone tag (render.js, TAG, words)
            '<int> ': (n) => fill('<int> ', n), '![<](/)': (n) => fill('![<](/)', n), '<int> lines': (n) => fill('<int>\n\n', n),
            'html block of <int>': (n) => fill('<int>', n, '<div>\n'), '</svg ': (n) => fill('</svg ', n),
            '<svg a> lines': (n) => fill('<svg a>\n\n', n), '<b>': (n) => fill('<b>', n),
            // linkify-it 6.1.0's `//` schema (render.js removes it) read up to 10,000 characters at each `//` before it
            // rejected one that follows `:` or `/` (the first four)
            'a, then ://a.b/': (n) => fill('://a.b/', n, 'a'), '///a.b': (n) => fill('///a.b', n),
            'a@b.cohttp://a.b/': (n) => fill('a@b.cohttp://a.b/', n), 'ahttp://a.b/': (n) => fill('ahttp://a.b/', n),
            '//a.b/ spaced': (n) => fill('//a.b/ ', n), 'localhost?https://': (n) => fill('localhost?https://', n),
            // linkify-it 6.1.0 could read each punycoded label of a host in two ways, and tried all of them before it
            // gave the address up: 2,048 ways at each address here
            'https://xn-- x 11': (n) => fill('https://' + PUNY, n),
            // blocks
            '~~~': (n) => fill('~~~\n', n), 'fence, then **a ': (n) => fill('**a ', n, '```\nx\n```\n'),
            '# ': (n) => fill('# ', n),
            '| table, one row': (n) => '|a'.repeat((n - 4) >> 2) + '|\n' + '|-'.repeat((n - 4) >> 2) + '|\n',
            // the reference: a dense table, 32,766 elements
            'table rows': (n) => fill('|a|b|\n', n, '|a|b|\n|-|-|\n'),
            // aligned, each cell carries a `style` attribute
            'table rows aligned': (n) => fill('|a|b|\n', n, '|a|b|\n|:-:|:-:|\n'),
            // cells of no text, the most elements a table makes of its text, each with that attribute
            'table 4 columns aligned, empty cells': (n) => fill('|||||\n', n, columns(4, ':-:')),
            'table 64 columns aligned, empty cells': (n) => fill('|'.repeat(65) + '\n', n, columns(64, ':-:')),
            // padded tables: a header of C columns, then rows of one cell; aligned, each padded cell carries its
            // attribute too. The last three put the padding after a text of its own, and after the densest ones
            'table 64 columns, one-cell rows': (n) => fill('|a\n', n, columns(64, '-')),
            'table 1,024 columns, one-cell rows': (n) => fill('|a\n', n, columns(1024, '-')),
            'table 64 columns aligned, one-cell rows': (n) => fill('|a\n', n, columns(64, ':-:')),
            'tables 64 columns, one-cell rows, to the size': (n) => fill(PADDED + '\n', n),
            'prose, then a table 64 columns, one-cell rows': (n) => fill(prose, n - PADDED.length - 1) + '\n' + PADDED,
            'lines of "- " x 49, then a table 64 columns': (n) => lines49(n - PADDED.length - 1) + '\n' + PADDED,
            'table 64 columns aligned, empty cells, then one-cell rows': (n) =>
              fill('|'.repeat(65) + '\n', n - 3 * 1587, columns(64, ':-:')) + '|a\n'.repeat(1587),
            'table, 20 one-digit cells a row': (n) =>
              fill('|' + '1|'.repeat(20) + '\n', n, '|' + '1|'.repeat(20) + '\n' + '|-'.repeat(20) + '|\n'),
            'a\\n': (n) => fill('a\n', n),
            'a\\r': (n) => fill('a\r', n), 'a  \\n': (n) => fill('a  \n', n), 'blank lines': (n) => fill('\n', n),
            'spaces': (n) => fill(' ', n), 'setext candidates a\\n-': (n) => fill('a\n-\n', n),
            'html block, then lines': (n) => fill('a\n', n, '<div>\n'),
            // containers: nesting on one line, by indentation, and lazy lines under them. The lines of 49 nested `- `
            // and the blocks of 99 nested `>` (63,536 and 64,200 elements) are as deep as markdown-it's maxNesting, 100,
            // lets through whole
            '> x n, then a': (n) => fill('> ', n, '', 'a'), '1. x n': (n) => fill('1. ', n),
            'lines of "- " x 32': (n) => lines('- '.repeat(32), n),
            'lines of "- " x 49': (n) => lines('- '.repeat(49), n),
            'lines of ">" x 64': (n) => lines('>'.repeat(64), n),
            'lines of ">" x 99': (n) => lines('>'.repeat(99), n),
            'blocks of ">" x 99, blank lines between': (n) => fill('>'.repeat(99) + 'a\n\n', n),
            'space pyramid': (n) => climb(spaces, '- ', n), 'tab pyramid': (n) => climb(tabs, '- ', n),
            'tab pyramids to 49': (n) => climb(tabs, '- ', n, 49),
            'tab pyramids to 123': (n) => climb(tabs, '- ', n, 123),
            '- a, then lazy b': (n) => lazy('- a\n', n), '- a, then lazy prose': (n) => fill(prose, n, '- a\n'),
            '- a, then indented prose': (n) => fill('  ' + prose, n, '- a\n'),
            '1. a, then lazy prose': (n) => fill(prose, n, '1. a\n'),
            '- a\\r, then lazy b\\r': (n) => fill('b\r', n, '- a\r'),
            '> - a, then > b': (n) => fill('> b\n', n, '> - a\n'),
            '- x 32, then lazy b': (n) => lazy('- '.repeat(32) + 'a\n', n),
            '- x 49, then lazy b': (n) => lazy('- '.repeat(49) + 'a\n', n),
            '> x 64, then lazy b': (n) => lazy('>'.repeat(64) + 'a\n', n),
            '> x 99, then lazy b': (n) => lazy('>'.repeat(99) + 'a\n', n),
            '- a, then b\\n= lines': (n) => fill('b\n=\n', n, '- a\n'), 'task items': (n) => fill('- [ ] a\n', n),
            'flat list': (n) => fill('- a\n', n), 'bold words': (n) => fill('**a** ', n),
            'links': (n) => fill('[a](b) ', n), 'code spans': (n) => fill('`a` ', n),
            // many elements of one kind, each inside the last, around many lines: without style.css's rule that only one
            // of each kind makes a box, WebKit and Firefox lay out every open one again on each line. 450 deep: the HTML
            // parser stops nesting at about 512
            'em 450 deep around lines': (n) => fill('a\n', n, '*a '.repeat(450), ' a*'.repeat(450)),
            'strong 450 deep around lines': (n) => fill('a\n', n, '**a '.repeat(450), ' a**'.repeat(450)),
            's 450 deep around lines': (n) => fill('a\n', n, '~~a '.repeat(450), ' a~~'.repeat(450)),
            'em, strong and s, 150 deep each, around lines': (n) =>
              fill('a\n', n, '*a **a ~~a '.repeat(150), ' a~~ a** a*'.repeat(150)),
            // one word in nine quotes, 492 code spans in it: without style.css's `min-width` a letter wide on a phone
            '> x 9, then code spans in one word': (n) => fill('`a`' + 'b'.repeat(130), n, '>'.repeat(9)),
          };
          // A post as the page draws it (buildTextElement, buildMessage): render.js's renderHTML, with the renderer's
          // `mode` and `trusted` (`RENDERERS`), into a `.markdown-body`, put in the card and laid out (reading `offsetHeight`).
          // Gives the time (`ms`) and what it threw ('' when nothing).
          const box = document.querySelector('.content-container');
          const run = (s, raw) => {
            const t = performance.now();
            let failed = '';
            const el = document.createElement('div');
            el.className = 'markdown-body';
            try {
              el.innerHTML = renderHTML(s, mode, raw, 'Ab12Cd34');
              box.appendChild(el);
              el.offsetHeight;
            } catch (e) {
              failed = ` (throws ${e.name})`;
            }
            const ms = performance.now() - t;
            el.remove();
            return { ms, failed };
          };
          const median = (runs) => runs.map((r) => r.ms).sort((a, b) => a - b)[1];
          // The limit: with a clock that moves on by 1 at each reading, the 100 blocks of the first post pass a limit of
          // 50 by the block rule alone, and the one paragraph of the second by the inline rule alone. Under a limit that
          // clock never reaches, a paragraph of 500 parts, 100 of each kind, passes and one of 501 does not.
          const checkLimit = (raw) => {
            const cut = (s, ms) => { try { renderHTML(s, mode, raw, 'Ab12Cd34', ms); return false; } catch (e) { return true; } };
            const parts = '*a* `a` ![a](b) a@b.co\n'.repeat(100);
            let reads = 0;
            performance.now = () => reads++;
            const wrong = [!cut('---\n'.repeat(100), 50) && 'the block rule does not cut',
              !cut('*a '.repeat(100), 50) && 'the inline rule does not cut',
              cut(`${parts}a\n\n${parts}a`, 1e9) && 'two paragraphs of 500 parts are cut',
              !cut(parts + '*a*', 1e9) && 'one of 501 is not'];
            delete performance.now;      // the clock again: the browser's own `now` is the prototype's
            return wrong.filter((why) => why);
          };
          // Every shape under one renderer, and the answer for it: each judged by the same rules, against that renderer's
          // own REF (a busy host moves every time of one run alike).
          const check = (renderer, raw) => {
            const rows = [];
            for (const [name, make] of Object.entries(SHAPES)) {
              const small = run(make(16384), raw);        // once, as the hang guard
              if (small.ms > SKIP_MS) {
                rows.push({ name, big: Infinity,
                            notRun: `not run at 64 KiB: ${Math.round(small.ms)} ms at 16 KiB, over ${SKIP_MS}` });
                continue;
              }
              const text = make(65536);
              const runs = [run(text, raw), run(text, raw), run(text, raw)];   // a run may meet a GC: so the median
              rows.push({ name, big: median(runs), length: text.length,
                          failed: small.failed || runs.map((r) => r.failed).find((f) => f) || '' });
            }
            rows.sort((a, b) => b.big - a.big);
            const ref = rows.find((r) => r.name === REF).big;
            const judged = Number.isFinite(ref);       // REF has a time: else no ratio can be judged, and `over` says so
            const line = (r) => r.notRun ? `${renderer}: ${r.name}: not run` : `${renderer}: ${r.name}: ${Math.round(r.big)} ms${r.failed}`;
            const problems = (r) => r.notRun ? [r.notRun] : [
              judged && r.big > RATIO * ref && `over ${RATIO} times ${REF}`, r.failed && 'throws',
              r.length > 65536 && 'longer than 64 KiB',
            ].filter((why) => why);
            const ran = rows.filter((r) => !r.notRun), slowest = ran.slice(0, 5);
            return { shapes: rows.length, ref: judged ? `${renderer}: ${REF}: ${Math.round(ref)} ms` : `${renderer}: ${REF}: not run, no ratio judged`,
                     slowest: slowest.map(line), slowestRatio: judged ? (slowest[0].big / ref).toFixed(2) : 'not judged',
                     over: [...checkLimit(raw).map((why) => `${renderer}: the limit: ${why}`),
                            ...(judged ? [] : [`${renderer}: ${REF} was not run: no ratio was judged`]),
                            ...rows.filter((r) => problems(r).length).map((r) => `${line(r)} [${problems(r).join(', ')}]`)] };
          };
          return check(renderer, raw);
        }, [REF, RATIO, SKIP_MS, renderer]);
        await p.close();
      }
    } finally {
      await browser.close();
    }
  }
  return out;
}
