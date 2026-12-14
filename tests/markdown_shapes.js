// The by-hand check of the page's Markdown renderer (docs/deps.md, markdown-it, "Updating it"): a list of text shapes
// that make a Markdown parser's time grow faster than the text, or that a cap of render.js must cut (made by hand from
// reviews and sweeps, not every such shape), each made at 16 KiB and at 64 KiB (TEXT_POST_MAX, the most a text post
// holds) but the six whose size is their own (the edge of a cap, or a table that ends the text), drawn as the page
// draws a post under each of its two renderers (`RENDERERS`): render.js's own `renderHTML` with its `rawHTML` argument
// true (raw HTML kept for DOMPurify, as on a board only its owner may post to) and false (raw HTML shown as text, which
// is what a stranger's Markdown gets on a board anyone may post to, and has no HTML tokens: other rules run on `<`).
// render.js is loaded with addScriptTag (so what is timed is what the page runs, caps and options included), then the
// post goes into a detached element, in WebKit, Chromium and Firefox. Copy this file,
// static/js/vendor/markdown-it.min.js, static/js/vendor/purify.min.js and static/js/render.js into a folder the
// Playwright browser can read, set DIR in the copy to that folder, and run the copy with the Playwright MCP's
// browser_run_code_unsafe (`filename`). A call over 300 s is aborted by the tool while its browser keeps running, and
// the Playwright container's memory is limited: to run one engine at a time, shorten ENGINES in the copy (each
// renderer has a page of its own: Firefox's page crashed with both in one). It answers, per engine and renderer, the
// five slowest shapes, the shapes the token cap cuts (`cutByTokens`) and those the attribute cap cuts (`cutByAttrs`),
// and every shape that broke a rule below or was not run (every line names its renderer); `over` empty under both
// renderers in all three engines is a pass (a shape is not run when its 16 KiB run is over SKIP_MS, and then `over`
// names it as that and as nothing else; when REF itself is not run no ratio is judged, and `over` says so).
// The rules, for each shape under each renderer, judged at 64 KiB:
// - It meets its own expectation, which is the group it is listed in: `renders`, `tokens` (the token cap cuts it) or
//   `attrs` (the attribute cap does). A cut post shows as plain text, so a cut is not a failure unless the shape is in
//   `renders`: that keeps the caps from growing too tight (the densest posts must render) and from falling slack (the
//   padded tables and the reference shapes must be cut). The group is part of the shape's own entry, so a shape renamed
//   or reworded keeps its expectation.
// - It takes at most RATIO times the 64 KiB table (`table rows`, a dense table) of the same renderer, whose time is REF
//   in the same run, which takes out most of a busy host's load, not all (the 4.9 run below): what a visitor waits for
//   is the 64 KiB post, and the bound on the text makes this the worst case for what Markdown itself makes. Raw HTML's
//   own parse is under neither cap, and the shapes that hold a tab with it (formatting tags left open: the group in
//   docs/limitations.md) are not in this check: a stranger's Markdown raw HTML is shown as text, so the browser never
//   parses it (a stranger's HTML post is parsed when a visitor clicks Show Rendered), and the owner's, on a board only
//   they may post to, is the owner's own (docs/limitations.md, which holds the cost on the other boards). The `<`
//   shapes listed here (`<a `, `<!--`, `<`, `<http://`, `<a@b`, `html block, then lines`) are judged like the rest:
//   they take 3 to 36 ms in Chromium 160 under either renderer but the last, one HTML block of 32,766 lines (`<div>`,
//   then `a` 32,765 times) with raw HTML kept (7 ms) and one paragraph of the same lines, 32,766 elements, with raw
//   HTML as text (339 ms); none leaves formatting tags open, as the shapes that hold a tab with raw HTML kept do (the
//   group in docs/limitations.md; one, a Markdown post of `**x**`, then `<p>`, 4,000 `<b class=N>` left open and
//   `<p>a`, held Chromium 160's page 18 s, on main, the post alone on a board), and with them here the check would fail
//   under the first renderer (it is the browser's parser, not markdown-it, that takes the time). In one set of six runs
//   of 2026-12-13 (102 shapes under each renderer; REF 150 to 285 ms; the first of Chromium and of WebKit had both
//   renderers in one page, the later ones a page each) the slowest shape took this many times REF, raw HTML kept and as
//   text: Chromium 160 2.1 and 2.2, 1.6 and 2.7; Playwright's WebKit 27.2 1.4 and 2.6, 4.9 and 2.8, 1.8 and 2.5;
//   Firefox 162 2.5 and 2.5. The 4.9 was the WebKit run at host load 31 where REF was low (167 ms) and two shapes of
//   the first renderer took twice their time in the other runs (810 and 709 ms): `over` named both, and the rerun
//   passed; `over` was empty in the other five runs of the first renderer and in all six of the second. The slowest was
//   lines of 49 nested `- ` then padded cells (the slowest post under the token cap) in seven of the twelve rows, `>` x
//   99 over lazy lines (the parse) in three, blocks of 99 nested `>` with blank lines between in one and a table of
//   empty cells in one. RATIO is 4: above the slowest shape of eleven of those twelve rows (2.8 at most) and under the
//   6 times REF and more that marked 12.0.2 took. A run over RATIO is run again before a shape is called over (step 4
//   of "Updating it" in docs/deps.md), and the rerun decides (the 4.9 run passed when run again). A shape that grows
//   faster than its text but costs less than RATIO times REF at the bound passes: a visitor waits for the post at the
//   bound, and the text has one. A shape a cap cuts takes less than REF (what it costs until the cap stops it): a cap
//   that fires late is a cap that did not do its job (without the token cap's block rule, 19 padded tables are parsed
//   whole: 864 ms of parsing against REF's 215 in Chromium).
// - A 16 KiB run of it, the first, takes at most SKIP_MS, or the shape is not run at 64 KiB and fails: a shape that
//   grows with the square of its text takes 16 times as long at 4 times the size, so one second there is 16 s at 64
//   KiB, which would hold the check too (a `//` schema that read 10,000 characters at each `//` took 6 s at 8 KiB and
//   32 s at 16 KiB in WebKit).
// - It is no longer than 64 KiB (the shapes are made to fill it, not to pass it).
async (page) => {
  const DIR = '';
  if (!DIR) throw new Error('set DIR to the folder that holds markdown-it.min.js, purify.min.js and render.js');
  const ENGINES = ['webkit', 'chromium', 'firefox'];
  const REF = 'table rows', RATIO = 4, SKIP_MS = 1000;
  const RENDERERS = [['raw HTML kept', true], ['raw HTML as text', false]];
  const pw = page.context().browser().browserType()._playwright;
  const out = {};
  for (const engine of ENGINES) {
    const browser = await pw[engine].launch(engine === 'chromium'
      ? { headless: true, channel: 'chromium', args: ['--no-sandbox'] } : { headless: true });
    try {
      out[engine] = {};
      for (const renderer of RENDERERS) {      // each in a page of its own: Firefox's crashed with both in one
        const p = await (await browser.newContext()).newPage();
        await p.goto('about:blank');
        await p.addScriptTag({ path: `${DIR}/purify.min.js` });
        await p.addScriptTag({ path: `${DIR}/markdown-it.min.js` });
        await p.addScriptTag({ path: `${DIR}/render.js` });
        out[engine][renderer[0]] = await p.evaluate(([REF, RATIO, SKIP_MS, [renderer, raw]]) => {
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
          const ladder = (ch, n) => {
            let s = '';
            for (let i = 1; s.length + i + 2 <= n; i++) s += ch.repeat(i) + 'a ';
            return s;
          };
          const lines = (lead, n) => fill(lead + 'a\n', n);        // every line the same lead
          const lazy = (head, n) => fill('b\n', n, head);          // a head, then lines of `b`
          const prose = 'the quick brown fox jumps over the lazy dog, again\n';
          const PADDED = columns(64, '-') + '|a\n'.repeat(1041);   // 3.4 KB, a full table: markdown-it ends it at 65,536 padded cells
          const lines49 = (n) => lines('- '.repeat(49), n);        // lines of "- " x 49, as the shape of that name
          // One definition, `[a]: /x` with a title of `quotes` `"`, used `uses` times: each use adds 2 + quotes characters
          // of attributes (100 of them used 10,280 times: 1,048,560, under ATTRS_MAX's 1,048,576, and a use more is over
          // it: 1,048,662).
          const titled = (quotes, uses) => `[a]: /x '${'"'.repeat(quotes)}'\n\n` + '[a] '.repeat(uses);
          const SHAPES = {
            // Posts that must render (the page draws them as Markdown).
            renders: {
              // emphasis, links, autolinks, HTML, code spans (the 38 of the 2026-12-09 review, and more)
              '**a ': (n) => fill('**a ', n), '*a ': (n) => fill('*a ', n), '_a ': (n) => fill('_a ', n),
              '***a ': (n) => fill('***a ', n), '~~a ': (n) => fill('~~a ', n), 'a** ': (n) => fill('a** ', n),
              '*': (n) => fill('*', n), '_': (n) => fill('_', n), '[a](/': (n) => fill('[a](/', n),
              '[a](<': (n) => fill('[a](<', n), '[a](/ "': (n) => fill('[a](/ "', n), '[': (n) => fill('[', n),
              '![': (n) => fill('![', n), '](': (n) => fill('](', n), '[]': (n) => fill('[]', n),
              '[[[ then ](': (n) => '['.repeat(n / 2) + ']('.repeat(n / 4), '[a]: /': (n) => fill('[a]: /\n', n),
              'refs [a][a]': (n) => fill('[a][a] ', n, '[a]: /x\n\n'),
              // a definition whose title of 100 `"` is used 10,280 times, the most uses that stay under the cap: 1,048,560 of
              // 1,048,576 characters of attributes (a use more is 1,048,662, cut), and each use has six characters of HTML
              // for every `"`: 6.5 million UTF-16 code units. Chromium took 308 and 316 ms in two quiet runs, 1.5 times REF
              // (1.2 to 1.5 times in the three engines, 2026-12-13)
              'refs, title of 100 ", just under the attribute cap': () => titled(100, 10280),
              '<a ': (n) => fill('<a ', n),
              '<!--': (n) => fill('<!--', n), '<': (n) => fill('<', n), '<http://': (n) => fill('<http://', n),
              '<a@b': (n) => fill('<a@b', n), '&#': (n) => fill('&#', n), 'www.': (n) => fill('www.', n),
              'a then @': (n) => fill('a', n, '', '@'), 'a.@': (n) => fill('a.', n, '', '@'),
              'emails a@b.co': (n) => fill('a@b.co ', n), 'urls http://a.b/': (n) => fill('http://a.b/ ', n),
              'http:// then a.a.a': (n) => fill('a.', n, 'http://'), '`': (n) => fill('`', n),
              '``a': (n) => fill('``a', n), 'backtick ladder': (n) => ladder('`', n), 'star ladder': (n) => ladder('*', n),
              'underscore ladder': (n) => ladder('_', n), '\\*': (n) => fill('\\*', n),
              // linkify-it's `//` schema (render.js removes it) read up to 10,000 characters at each `//`. The first four were
              // slow with it (Chromium, 2026-12-13: 0.15 to 0.33 s at 16 KiB, 0.8 to 1.8 s at 64 KiB; 16 KiB of the first
              // took 32 s in WebKit); the last two were not (28 and 2 ms at 16 KiB in Chromium)
              'a, then ://a.b/': (n) => fill('://a.b/', n, 'a'), '///a.b': (n) => fill('///a.b', n),
              'a@b.cohttp://a.b/': (n) => fill('a@b.cohttp://a.b/', n), 'ahttp://a.b/': (n) => fill('ahttp://a.b/', n),
              '//a.b/ spaced': (n) => fill('//a.b/ ', n), 'localhost?https://': (n) => fill('localhost?https://', n),
              // blocks
              '~~~': (n) => fill('~~~\n', n), 'fence, then **a ': (n) => fill('**a ', n, '```\nx\n```\n'),
              '# ': (n) => fill('# ', n),
              '| table, one row': (n) => '|a'.repeat(Math.floor(n / 6)) + '|\n' + '|-'.repeat(Math.floor(n / 6)) + '|\n',
              // the reference: a dense table, 87,000 tokens (1.33 a character)
              'table rows': (n) => fill('|a|b|\n', n, '|a|b|\n|-|-|\n'),
              // aligned, each cell carries a `style` attribute of 17 characters: 371,314 characters of attributes at 64 KiB
              'table rows aligned': (n) => fill('|a|b|\n', n, '|a|b|\n|:-:|:-:|\n'),
              // many attributes with no definition reused: cells of no text, four to a row, aligned, 10,600 rows (the token
              // cap lets through 10,712): 148,420 tokens, 42,404 cells of 17 characters, 720,868 characters of attributes, of
              // ATTRS_MAX's 1,048,576. It must render; a post of 64-column aligned rows and then one link with an address of
              // `{` made 883,582 in a probe (docs/deps.md)
              'table 4 columns aligned, empty cells': () => '|a|a|a|a|\n|:-:|:-:|:-:|:-:|\n' + '|||||\n'.repeat(10600),
              'table, 20 one-digit cells a row': (n) =>
                fill('|' + '1|'.repeat(20) + '\n', n, '|' + '1|'.repeat(20) + '\n' + '|-'.repeat(20) + '|\n'),
              'a\\n': (n) => fill('a\n', n),
              'a\\r': (n) => fill('a\r', n), 'a  \\n': (n) => fill('a  \n', n), 'blank lines': (n) => fill('\n', n),
              'spaces': (n) => fill(' ', n), 'setext candidates a\\n-': (n) => fill('a\n-\n', n),
              'html block, then lines': (n) => fill('a\n', n, '<div>\n'),
              // containers: nesting on one line, by indentation, and lazy lines under them. The lines of 49 nested `- `
              // and the blocks of 99 nested `>` are the densest nesting (129,037 and 129,042 tokens, under TOKENS_MAX's
              // 150,000): and they render, and are among the slowest shapes here
              '> x n, then a': (n) => fill('> ', n, '', 'a'), '1. x n': (n) => fill('1. ', n),
              '- x n': (n) => fill('- ', n),
              'lines of "- " x 32': (n) => lines('- '.repeat(32), n),
              'lines of "- " x 49': (n) => lines('- '.repeat(49), n),
              'lines of ">" x 64': (n) => lines('>'.repeat(64), n),
              'lines of ">" x 99': (n) => lines('>'.repeat(99), n),
              'blocks of ">" x 99, blank lines between': (n) => fill('>'.repeat(99) + 'a\n\n', n),
              // the slowest post under the token cap in Chromium and WebKit (seven runs of eight): nested lists, then as many
              // padded cells as fit (122 rows: 149,950 tokens of 150,000)
              'lines of "- " x 49, then padded cells to the token cap': () =>
                lines49(64000) + '\n' + columns(64, '-') + '|a\n'.repeat(122),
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
            },
            // Posts the token cap cuts (each makes more than 150,000 tokens). A header of C columns, then rows of one
            // cell, which markdown-it pads to the header's width (it ends a table once the cells it has padded pass
            // 65,536, and the rows after that are text, so a 64-column table is full at 1,040 rows, 3.4 KB and 201,960
            // tokens); aligned, each padded cell carries its style attribute too
            tokens: {
              'table 64 columns, one-cell rows': (n) => fill('|a\n', n, columns(64, '-')),
              'table 1,024 columns, one-cell rows': (n) => fill('|a\n', n, columns(1024, '-')),
              'table 64 columns aligned, one-cell rows': (n) => fill('|a\n', n, columns(64, ':-:')),
              // tables of that kind that are each full at 3.4 KB: as many as fit, three (10.2 KB), one after prose, one
              // after nested lists
              'tables 64 columns, one-cell rows, to the size': (n) => fill(PADDED + '\n', n),
              'three tables 64 columns, one-cell rows': () => (PADDED + '\n').repeat(3),
              // 1,040 rows is the most that markdown-it pads (1,040 x 63 cells) before it ends the table, so this table
              // ends the text and no block follows it for the cap's rule to meet: only the check after `parse` stops it
              'a table 64 columns, one-cell rows, that ends the text': () => columns(64, '-') + '|a\n'.repeat(1040),
              'prose, then a table 64 columns, one-cell rows': (n) => fill(prose, n - PADDED.length - 1) + '\n' + PADDED,
              'lines of "- " x 49, then a table 64 columns': (n) => lines49(n - PADDED.length - 1) + '\n' + PADDED,
              // no padding: empty cells, 192,066 tokens at 64 KiB (2.9 a character), so the cap cuts these too
              'table 64 columns, empty cells': (n) => fill('|'.repeat(65) + '\n', n, columns(64, '-')),
            },
            // Posts the attribute cap cuts (each makes more than 1,048,576 characters of attributes, before anything is
            // rendered): a definition's address or title is copied into every use of it, and each `&` in the address and
            // each `&` or `"` in the title is five or six characters of HTML at each (a `"` in an address is percent-encoded
            // once, to three). The first, at 64 KiB, is 3 tokens and 268 million characters of attributes.
            attrs: {
              // one definition with an address of half the text, used again and again
              'refs, long address': (n) => fill('[a] ', n, '[a]: /' + 'x'.repeat(n >> 1) + '\n\n'),
              'refs, long address of &': (n) => fill('[a] ', n, '[a]: /' + '&'.repeat(n >> 1) + '\n\n'),
              'refs, long title of "': (n) => fill('[a] ', n, '[a]: /x (' + '"'.repeat(n >> 1) + ')\n\n'),
              'ref images, long address': (n) => fill('![a] ', n, '[a]: /' + '&'.repeat(n >> 1) + '\n\n'),
              // an ordered list that starts at 2 has a `start` attribute that is a number: a sum that took its length
              // without `String` would be NaN here and never pass the attribute cap
              'refs, long address, after a list starting at 2': (n) =>
                fill('[a] ', n, '2. a\n\n[a]: /' + 'x'.repeat(n >> 1) + '\n\n'),
              // just over the cap: 1,048,662 characters of attributes, one use more than the shape just under it, so a
              // cap of 1,048,662 or more lets it render, and the check fails
              'refs, title of 100 ", just over the attribute cap': () => titled(100, 10281),
            },
          };
          const WANT = { renders: '', tokens: 'tokens', attrs: 'attrs' };
          // A post as the page draws it (buildTextElement): render.js's renderHTML, then into a detached element, with the
          // renderer's `rawHTML` (`RENDERERS`). Gives the time (`ms`), what it threw ('' when nothing), and which cap cut it
          // ('tokens', 'attrs' or '').
          const run = (s, raw) => {
            const t = performance.now();
            let failed = '', cut = '';
            try {
              const el = document.createElement('div');
              el.innerHTML = renderHTML(s, 'markdown', raw);
            } catch (e) {
              const cap = e instanceof RangeError && /^Markdown made \d+ (tokens|characters of attributes), over /.exec(e.message);
              if (cap) cut = cap[1] === 'tokens' ? 'tokens' : 'attrs';
              else failed = ` (throws ${e.name})`;
            }
            return { ms: performance.now() - t, failed, cut };
          };
          const median = (runs) => runs.map((r) => r.ms).sort((a, b) => a - b)[1];
          // Every shape under one renderer, and the answer for it: each judged by the same rules, against that renderer's
          // own REF (a busy host moves every time of one run alike).
          const check = (renderer, raw) => {
            const rows = [];
            for (const [expect, group] of Object.entries(SHAPES)) {
              for (const [name, make] of Object.entries(group)) {
                const small = run(make(16384), raw);        // once, as the hang guard
                if (small.ms > SKIP_MS) {
                  rows.push({ name, expect, big: Infinity,
                              notRun: `not run at 64 KiB: ${Math.round(small.ms)} ms at 16 KiB, over ${SKIP_MS}` });
                  continue;
                }
                const text = make(65536);
                const runs = [run(text, raw), run(text, raw), run(text, raw)];   // a run may meet a GC: so the median
                rows.push({ name, expect, big: median(runs), length: text.length, cut: runs[0].cut,
                            failed: small.failed || runs.map((r) => r.failed).find((f) => f) || '' });
              }
            }
            rows.sort((a, b) => b.big - a.big);
            const ref = rows.find((r) => r.name === REF).big;
            const judged = Number.isFinite(ref);       // REF has a time: else no ratio can be judged, and `over` says so
            const line = (r) => r.notRun ? `${renderer}: ${r.name}: not run` : `${renderer}: ${r.name}: ${Math.round(r.big)} ms${r.failed}`;
            const problems = (r) => r.notRun ? [r.notRun] : [
              judged && r.big > RATIO * ref && `over ${RATIO} times ${REF}`, r.failed && 'throws',
              r.length > 65536 && 'longer than 64 KiB',
              r.cut !== WANT[r.expect] && `expected ${WANT[r.expect] ? 'a cut by ' + WANT[r.expect] : 'to render'}, ` +
                `${r.cut ? 'cut by ' + r.cut : 'rendered'}`,
              judged && r.cut && r.big > ref && `cut, but slower than ${REF}`,
            ].filter((why) => why);
            const ran = rows.filter((r) => !r.notRun), slowest = ran.slice(0, 5);
            return { shapes: rows.length, ref: judged ? `${renderer}: ${REF}: ${Math.round(ref)} ms` : `${renderer}: ${REF}: not run, no ratio judged`,
                     slowest: slowest.map(line), slowestRatio: judged ? (slowest[0].big / ref).toFixed(2) : 'not judged',
                     cutByTokens: rows.filter((r) => r.cut === 'tokens').map(line),
                     cutByAttrs: rows.filter((r) => r.cut === 'attrs').map(line),
                     over: [...(judged ? [] : [`${renderer}: ${REF} was not run: no ratio was judged`]),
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
