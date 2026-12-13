// The by-hand check of the page's Markdown renderer (docs/deps.md, markdown-it, "Updating it"): a list of text shapes
// that make a Markdown parser's time grow faster than the text (made by hand from reviews and sweeps, not every such
// shape), each made at 16 KiB and at 64 KiB (TEXT_POST_MAX, the most a text post holds), rendered as the page renders a
// post (markdown-it with scripts.js's options and its token cap, then its output bound, then DOMPurify, then into a
// detached element) in WebKit, Chromium and Firefox. Copy this file, static/js/vendor/markdown-it.min.js and
// static/js/vendor/purify.min.js into a folder the Playwright browser can read, set DIR in the copy to that folder, and
// run the copy with the Playwright MCP's browser_run_code_unsafe (`filename`). It answers, per engine, the five slowest
// shapes, the shapes the token cap sends to plain text (`capped`), those the output bound does (`bounded`), the range
// of growth it judged, and every shape over a budget; `over` empty in all three engines is a pass.
async (page) => {
  const DIR = '';
  if (!DIR) throw new Error('set DIR to the folder that holds markdown-it.min.js and purify.min.js');
  // Budgets are relative to the same run: no shape may take more than RATIO times the 64 KiB table (a dense table),
  // whose time is REF, so a busy host moves every time alike. In five or more runs in each engine on 2026-12-12
  // markdown-it 15.0.3's slowest took 1.5 to 2.8 times it (lines of 32 or 49 nested `- `, the DOM work; 64 or 99
  // nested `>` over lazy lines, or with a blank line between, the parse); 4 leaves room for a busy host, and marked
  // 12.0.2 took 6 times it and more.
  // No shape may grow more than GROWTH times from 16 to 64 KiB: a linear time grows 4 times, a quadratic one 16, and 8
  // is halfway between on a log scale (3.2 to 4.8 times in those runs, on the 1 to 3 shapes of a run that were
  // judged). It is judged on the render alone, parse and render (the 16 KiB runs also sanitize and insert, which a
  // shape cut at 64 KiB does not), by the least of three runs at each size (a GC or a stall only adds time), and only
  // for a shape that no cap cuts and whose 64 KiB render takes at least GROWTH_MIN_MS, a delay a visitor notices.
  // Below it a timer that counts whole milliseconds is as long as the shape (WebKit and Firefox, a linear shape of a
  // list item and lazy prose: 0 to 1 ms at 16 KiB, 1 to 2 ms at 64 KiB), and a slower one is caught by RATIO. A cut
  // shape's work stops at its cap, so it is not judged: the output bound's reference shape writes a definition's
  // address at every use, and its render grew 6 to 8 times. A shape over SKIP_MS at 16 KiB is not run at 64 KiB (a
  // quadratic one at 1 s there is about 16 s at 64 KiB) and fails. TOKENS_MAX and OUT_MAX are scripts.js's, the most
  // tokens a post may make and the most UTF-16 code units of HTML it may render to (the reasons are beside them
  // there): keep them the same. A shape over either is not a failure, as the page shows that post as plain text; it is
  // listed as `capped` or `bounded`, and the time it took until the cap still counts against RATIO.
  const REF = 'table rows', RATIO = 4, GROWTH = 8, GROWTH_MIN_MS = 100, SKIP_MS = 1000;
  const TOKENS_MAX = 150000, OUT_MAX = 2 * 1024 * 1024;
  // What the token cap is for, both ways: the padded tables must be cut by it (each is 202,000 tokens or more), and the
  // densest posts that are not padding (87,000 to 129,000 tokens) must still render. A post it cuts must also cost
  // less than REF, or it stopped that post too late (without its block rule, 19 padded tables are parsed whole: about 4
  // times REF).
  const MUST_CAP = ['table 64 columns, one-cell rows', 'table 1,024 columns, one-cell rows',
    'table 64 columns aligned, one-cell rows', 'tables 64 columns, one-cell rows, to the size',
    'three tables 64 columns, one-cell rows', 'a table 64 columns, one-cell rows, that ends the text',
    'prose, then a table 64 columns, one-cell rows',
    'lines of "- " x 49, then a table 64 columns'];
  const MUST_RENDER = [REF, 'table, 20 one-digit cells a row', 'lines of "- " x 49',
    'blocks of ">" x 99, blank lines between'];
  const pw = page.context().browser().browserType()._playwright;
  const out = {};
  for (const engine of ['webkit', 'chromium', 'firefox']) {
    const browser = await pw[engine].launch(engine === 'chromium'
      ? { headless: true, channel: 'chromium', args: ['--no-sandbox'] } : { headless: true });
    try {
      const p = await (await browser.newContext()).newPage();
      await p.goto('about:blank');
      await p.addScriptTag({ path: `${DIR}/markdown-it.min.js` });
      await p.addScriptTag({ path: `${DIR}/purify.min.js` });
      out[engine] = await p.evaluate((
          [REF, RATIO, GROWTH, GROWTH_MIN_MS, SKIP_MS, TOKENS_MAX, OUT_MAX, MUST_CAP, MUST_RENDER]) => {
        const md = markdownit({ html: true, linkify: true, breaks: true });  // scripts.js's options: keep them the same
        const checkTokens = (tokens) => {                                    // scripts.js's checkTokens
          if (tokens.length > TOKENS_MAX) throw new RangeError(`Markdown made ${tokens.length} tokens, over ${TOKENS_MAX}`);
        };
        md.block.ruler.before('table', 'tokens_max', (state) => {            // scripts.js's makeMarkdownRenderer
          checkTokens(state.tokens);
          return false;
        });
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
        const PADDED = columns(64, '-') + '|a\n'.repeat(1041);   // 3.4 KB: markdown-it stops padding it at 65,536 cells
        const lines49 = (n) => lines('- '.repeat(49), n);        // lines of "- " x 49, as the shape of that name
        const SHAPES = {
          // emphasis, links, autolinks, HTML, code spans (the 38 of the 2026-12-09 review, and more)
          '**a ': (n) => fill('**a ', n), '*a ': (n) => fill('*a ', n), '_a ': (n) => fill('_a ', n),
          '***a ': (n) => fill('***a ', n), '~~a ': (n) => fill('~~a ', n), 'a** ': (n) => fill('a** ', n),
          '*': (n) => fill('*', n), '_': (n) => fill('_', n), '[a](/': (n) => fill('[a](/', n),
          '[a](<': (n) => fill('[a](<', n), '[a](/ "': (n) => fill('[a](/ "', n), '[': (n) => fill('[', n),
          '![': (n) => fill('![', n), '](': (n) => fill('](', n), '[]': (n) => fill('[]', n),
          '[[[ then ](': (n) => '['.repeat(n / 2) + ']('.repeat(n / 4), '[a]: /': (n) => fill('[a]: /\n', n),
          'refs [a][a]': (n) => fill('[a][a] ', n, '[a]: /x\n\n'),
          // one definition with an address of half the text, used again and again: written out at every use
          'refs, long address': (n) => fill('[a] ', n, '[a]: /' + 'x'.repeat(n >> 1) + '\n\n'),
          '<a ': (n) => fill('<a ', n),
          '<!--': (n) => fill('<!--', n), '<': (n) => fill('<', n), '<http://': (n) => fill('<http://', n),
          '<a@b': (n) => fill('<a@b', n), '&#': (n) => fill('&#', n), 'www.': (n) => fill('www.', n),
          'a then @': (n) => fill('a', n, '', '@'), 'a.@': (n) => fill('a.', n, '', '@'),
          'emails a@b.co': (n) => fill('a@b.co ', n), 'urls http://a.b/': (n) => fill('http://a.b/ ', n),
          'http:// then a.a.a': (n) => fill('a.', n, 'http://'), '`': (n) => fill('`', n),
          '``a': (n) => fill('``a', n), 'backtick ladder': (n) => ladder('`', n), 'star ladder': (n) => ladder('*', n),
          'underscore ladder': (n) => ladder('_', n), '\\*': (n) => fill('\\*', n),
          // blocks
          '~~~': (n) => fill('~~~\n', n), 'fence, then **a ': (n) => fill('**a ', n, '```\nx\n```\n'),
          '# ': (n) => fill('# ', n),
          '| table, one row': (n) => '|a'.repeat(Math.floor(n / 6)) + '|\n' + '|-'.repeat(Math.floor(n / 6)) + '|\n',
          'table rows': (n) => fill('|a|b|\n', n, '|a|b|\n|-|-|\n'),
          // a header of C columns, then rows of one cell, which markdown-it pads to the header's width (it stops
          // padding a table after 65,536 padded cells); aligned, each padded cell carries its style attribute
          'table 64 columns, one-cell rows': (n) => fill('|a\n', n, columns(64, '-')),
          'table 1,024 columns, one-cell rows': (n) => fill('|a\n', n, columns(1024, '-')),
          'table 64 columns aligned, one-cell rows': (n) => fill('|a\n', n, columns(64, ':-:')),
          // tables of that kind that are each full at 3.4 KB (202,000 tokens): as many as fit, three (10.2 KB), one
          // after prose, one after nested lists
          'tables 64 columns, one-cell rows, to the size': (n) => fill(PADDED + '\n', n),
          'three tables 64 columns, one-cell rows': () => (PADDED + '\n').repeat(3),
          // 1,040 rows is the most that is padded whole (1,040 x 63 cells), so this table ends the text and no block
          // follows it for the cap's rule to meet: only the check after `parse` stops it
          'a table 64 columns, one-cell rows, that ends the text': () => columns(64, '-') + '|a\n'.repeat(1040),
          'prose, then a table 64 columns, one-cell rows': (n) => fill(prose, n - PADDED.length - 1) + '\n' + PADDED,
          'lines of "- " x 49, then a table 64 columns': (n) => lines49(n - PADDED.length - 1) + '\n' + PADDED,
          'table, 20 one-digit cells a row': (n) =>
            fill('|' + '1|'.repeat(20) + '\n', n, '|' + '1|'.repeat(20) + '\n' + '|-'.repeat(20) + '|\n'),
          'a\\n': (n) => fill('a\n', n),
          'a\\r': (n) => fill('a\r', n), 'a  \\n': (n) => fill('a  \n', n), 'blank lines': (n) => fill('\n', n),
          'spaces': (n) => fill(' ', n), 'setext candidates a\\n-': (n) => fill('a\n-\n', n),
          'html block, then lines': (n) => fill('a\n', n, '<div>\n'),
          // containers: nesting on one line, by indentation, and lazy lines under them
          '> x n, then a': (n) => fill('> ', n, '', 'a'), '1. x n': (n) => fill('1. ', n),
          '- x n': (n) => fill('- ', n),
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
        };
        // As renderHTML does: parse and check the tokens, render, check the output, then sanitize and into a detached
        // element. Gives the time of the whole (`ms`), the time of the parse and render alone (`render`), what it threw
        // ('' when nothing), and which cap cut it ('tokens', 'output' or '').
        const run = (s) => {
          const t = performance.now();
          let render = 0, failed = '', cut = '';
          try {
            const env = {};
            const tokens = md.parse(s, env);
            checkTokens(tokens);
            const html = md.renderer.render(tokens, md.options, env);
            render = performance.now() - t;
            if (html.length > OUT_MAX) cut = 'output';
            else {
              const el = document.createElement('div');
              el.innerHTML = DOMPurify.sanitize(html, { FORBID_TAGS: ['style'] });  // scripts.js's sanitize
            }
          } catch (e) {
            render = performance.now() - t;
            if (e instanceof RangeError && e.message.startsWith('Markdown made ')) cut = 'tokens';
            else failed = ` (throws ${e.name})`;
          }
          return { ms: performance.now() - t, render, failed, cut };
        };
        const median = (runs) => runs.map((r) => r.ms).sort((a, b) => a - b)[1];
        const least = (runs) => Math.min(...runs.map((r) => r.render));
        const three = (text) => [run(text), run(text), run(text)];   // a run may meet a GC: so the median or the least
        const first = (runs) => runs.map((r) => r.failed).find((f) => f) || '';   // a throw on any of the three counts
        const rows = [];
        for (const [name, make] of Object.entries(SHAPES)) {
          const text16 = make(16384);
          const runs16 = three(text16);
          const small = median(runs16);
          if (small > SKIP_MS) {
            rows.push({ name, small, big: Infinity, failed: ' (not run at 64 KiB)' });
            continue;
          }
          const text = make(65536);
          const runs = three(text);
          const cut = runs[0].cut || runs16[0].cut;
          rows.push({ name, small, big: median(runs), failed: first(runs16) || first(runs), cut, length: text.length,
                      judged: !cut && least(runs) >= GROWTH_MIN_MS, growth: least(runs) / least(runs16) });
        }
        rows.sort((a, b) => b.big - a.big);
        const line = (r) =>
          `${r.name}: ${Math.round(r.small)} ms at 16 KiB, ${Math.round(r.big)} ms at 64 KiB${r.failed}`;
        const ref = rows.find((r) => r.name === REF).big;
        const problems = (r) => [
          r.big > RATIO * ref && `over ${RATIO} times ${REF}`, r.failed && 'throws or was not run',
          r.judged && r.growth > GROWTH && `grew ${r.growth.toFixed(1)} times`,
          r.length > 65536 && 'longer than 64 KiB',
          MUST_CAP.includes(r.name) && r.cut !== 'tokens' && 'not cut by the token cap',
          MUST_RENDER.includes(r.name) && r.cut && `cut (${r.cut})`,
          r.cut === 'tokens' && r.big > ref && `cut, but slower than ${REF}`,
        ].filter((why) => why);
        const slowest = rows.slice(0, 5);
        const judged = rows.filter((r) => r.judged).map((r) => r.growth).sort((a, b) => a - b);
        return { shapes: rows.length, ref: `${REF}: ${Math.round(ref)} ms`, slowest: slowest.map(line),
                 slowestRatio: (slowest[0].big / ref).toFixed(2),
                 growth: judged.length ? `${judged.length} shapes judged, ${judged[0].toFixed(1)} to `
                   + `${judged[judged.length - 1].toFixed(1)} times` : 'none judged',
                 capped: rows.filter((r) => r.cut === 'tokens').map(line),
                 bounded: rows.filter((r) => r.cut === 'output').map(line),
                 over: rows.filter((r) => problems(r).length).map((r) => `${line(r)} [${problems(r).join(', ')}]`) };
      }, [REF, RATIO, GROWTH, GROWTH_MIN_MS, SKIP_MS, TOKENS_MAX, OUT_MAX, MUST_CAP, MUST_RENDER]);
    } finally {
      await browser.close();
    }
  }
  return out;
}
