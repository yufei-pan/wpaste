// The by-hand check of the page's Markdown renderer (docs/deps.md, markdown-it, "Updating it"): every text shape known
// to make a Markdown parser's time grow faster than the text, made at 16 KiB and at 64 KiB (TEXT_POST_MAX, the most a
// text post holds), each rendered as the page renders a post (markdown-it with scripts.js's options, then DOMPurify,
// then into a detached element) in WebKit, Chromium and Firefox. Copy this file, static/js/vendor/markdown-it.min.js
// and static/js/vendor/purify.min.js into a folder the Playwright browser can read, set DIR in the copy to that
// folder, and run the copy with the Playwright MCP's browser_run_code_unsafe (`filename`). It answers, per engine, the
// five slowest shapes and every shape over a budget; `over` empty in all three engines is a pass.
async (page) => {
  const DIR = '';
  if (!DIR) throw new Error('set DIR to the folder that holds markdown-it.min.js and purify.min.js');
  // Budgets relative to the same run, as the host's load moves every time alike (runs of 2026-12-12 on a 32-core
  // server, some under a load of 40, took 1 to 2 times as long as the first): no shape may take more than RATIO times
  // the 64 KiB table (the densest ordinary post), whose time is REF. markdown-it 15.0.3's slowest took 1.6 to 2.75
  // times it in five runs (lines of 32 and 49 nested list markers: the DOM work; 99 nested quotes over 32,000 lazy
  // lines: the parse, in Firefox, under load, the 2.75); 4 leaves room for a busy host, and marked 12.0.2 took 6 times
  // it and more. No shape may grow more than GROWTH times from 16 to 64 KiB: a linear time grows 4 times, a quadratic
  // one 16, and 8 is halfway between on a log scale (2.6 to 5.4 measured, a table in Firefox the 5.4). Under NOISE_MS a
  // growth is the timers' noise (WebKit and Firefox give whole milliseconds), not the parser's. A shape over SKIP_MS at
  // 16 KiB is not run at 64 KiB (a quadratic one would hold the browser for minutes) and fails.
  const REF = 'table rows', RATIO = 4, GROWTH = 8, NOISE_MS = 20, SKIP_MS = 1000;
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
      out[engine] = await p.evaluate(([REF, RATIO, GROWTH, NOISE_MS, SKIP_MS]) => {
        const md = markdownit({ html: true, linkify: true, breaks: true });  // scripts.js's options: keep them the same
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
        const ladder = (ch, n) => {
          let s = '';
          for (let i = 1; s.length + i + 2 <= n; i++) s += ch.repeat(i) + 'a ';
          return s;
        };
        const lines = (lead, n) => fill(lead + 'a\n', n);        // every line the same lead
        const lazy = (head, n) => fill('b\n', n, head);          // a head, then lines of `b`
        const prose = 'the quick brown fox jumps over the lazy dog, again\n';
        const SHAPES = {
          // emphasis, links, autolinks, HTML, code spans (the 38 of the 2026-12-09 review, and more)
          '**a ': (n) => fill('**a ', n), '*a ': (n) => fill('*a ', n), '_a ': (n) => fill('_a ', n),
          '***a ': (n) => fill('***a ', n), '~~a ': (n) => fill('~~a ', n), 'a** ': (n) => fill('a** ', n),
          '*': (n) => fill('*', n), '_': (n) => fill('_', n), '[a](/': (n) => fill('[a](/', n),
          '[a](<': (n) => fill('[a](<', n), '[a](/ "': (n) => fill('[a](/ "', n), '[': (n) => fill('[', n),
          '![': (n) => fill('![', n), '](': (n) => fill('](', n), '[]': (n) => fill('[]', n),
          '[[[ then ](': (n) => '['.repeat(n / 2) + ']('.repeat(n / 4), '[a]: /': (n) => fill('[a]: /\n', n),
          'refs [a][a]': (n) => fill('[a][a] ', n, '[a]: /x\n\n'), '<a ': (n) => fill('<a ', n),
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
          'table rows': (n) => fill('|a|b|\n', n, '|a|b|\n|-|-|\n'), 'a\\n': (n) => fill('a\n', n),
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
        const render = (s) => {
          const t = performance.now();
          let failed = '';
          try {
            const el = document.createElement('div');
            el.innerHTML = DOMPurify.sanitize(md.render(s), { FORBID_TAGS: ['style'] });  // scripts.js's sanitize
          } catch (e) { failed = ` (throws ${e.name})`; }
          return [performance.now() - t, failed];
        };
        const rows = [];
        for (const [name, make] of Object.entries(SHAPES)) {
          const [small] = render(make(16384));
          if (small > SKIP_MS) {
            rows.push({ name, small, big: Infinity, failed: ' (not run at 64 KiB)' });
            continue;
          }
          const text = make(65536);
          const runs = [render(text), render(text), render(text)];   // the median of three, as one run may meet a GC
          const big = runs.map(([ms]) => ms).sort((a, b) => a - b)[1];
          rows.push({ name, small, big, failed: runs[0][1], length: text.length });
        }
        rows.sort((a, b) => b.big - a.big);
        const line = (r) =>
          `${r.name}: ${Math.round(r.small)} ms at 16 KiB, ${Math.round(r.big)} ms at 64 KiB${r.failed}`;
        const ref = rows.find((r) => r.name === REF).big;
        const over = rows.filter((r) => r.big > RATIO * ref || r.failed
          || (r.small >= NOISE_MS && r.big / r.small > GROWTH) || r.length > 65536);
        return { shapes: rows.length, ref: `${REF}: ${Math.round(ref)} ms`, slowest: rows.slice(0, 5).map(line),
                 over: over.map(line) };
      }, [REF, RATIO, GROWTH, NOISE_MS, SKIP_MS]);
    } finally {
      await browser.close();
    }
  }
  return out;
}
