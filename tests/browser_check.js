// The check of the page as a person uses it: the board and the EPUB reader, from a throwaway server, in Chromium and
// WebKit, and in Firefox where a step copies or pastes. To run it:
// 1. `python3 tests/browser_server.py -b 0.0.0.0:8000`, where the Playwright browser can reach it.
// 2. The Playwright MCP's browser_run_code_unsafe with this `code`, SERVER being that server's address as the browser
//    reaches it, but never http://localhost:8000, the page's own (127.0.0.1 there: what the check itself asks is told by
//    it from what a book asks), one engine a call (a call over 300 s is aborted by the tool while its browser keeps
//    running; Chromium and WebKit take two and a half to five minutes each, by the host's load, Firefox under one):
//      async (page) => { const SERVER = 'http://HOST:8000';
//        return (0, eval)(await (await fetch(SERVER + '/check')).text())(page, SERVER, ['chromium']); }
//    A fourth argument runs the steps whose names hold it, a fifth starts from the first step whose name holds it.
// It answers, for each engine, how many steps ran and each that failed: its name, the window's width, and what was seen.
// A run that comes to 240 s starts no further step and names it as `next`: run again with that as the fifth argument.
// `failed` empty and no `next` in every engine is a pass; arguments that no step fits are a failure.
// A step says what a person does and what they then see, never how the script does it, so that only a change a person
// would notice fails it. Each has a browser context and boards of its own, and fails too when the page's script throws
// (at an id it looks for that the page lacks, say) or the page's policy stops a script in it. Where the server or the
// network has to fail, or be slow, the driver stands in for that one request. A new step is first seen to fail, with the
// page broken in the way it guards.
// The server is also the browser's proxy (gunicorn answers a proxy's requests as its own): so the page's address is
// http://localhost:8000 wherever the server is, which a browser trusts as it does https (the clipboard works), and what
// is asked of any other site ends at the server too.
async (page, SERVER, ENGINES = ['chromium', 'webkit', 'firefox'], ONLY = '', FROM = '') => {
  const HOME = 'http://localhost:8000';
  const PHONE = 390, DESK = 1280, BOTH = [DESK, PHONE];
  const LONG_WAIT = 10000;    // for what comes by itself on a busy host; a step fails after it, and passes long before
  const STEP_LIMIT = 60000;   // the longest step takes about a quarter of a minute
  const SOON = 2500;          // for what must not wait for the page's next poll, up to 5 s away

  // What the running step has: its browser context, the boards it made, what the page's script threw, and what the page
  // asked (confirm), which is answered by `answer`.
  let browser, context, made, threw, asked, answer;
  const run = Date.now().toString(36);
  let count = 0;

  const again = () => sleep(700);          // until Send takes a tap again: half a second after an upload has ended
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const same = (what, found, expected) => {
    if (JSON.stringify(found) !== JSON.stringify(expected)) throw new Error(`${what}: ${JSON.stringify(found)}`.slice(0, 300));
  };
  const until = async (what, ask, expected = true, ms = LONG_WAIT) => {
    for (const end = Date.now() + ms; ; await sleep(50)) {
      const found = await ask();
      if (JSON.stringify(found) === JSON.stringify(expected)) return;
      if (Date.now() > end) same(what, found, expected);
    }
  };

  // --- The server's other clients: a board's owner by its code, as the wpaste command is one
  const code = async (secret, steps = 0, at = Date.now()) => {
    const bits = [...secret].map((c) => 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(c).toString(2).padStart(5, '0')).join('');
    const time = new DataView(new ArrayBuffer(8));
    time.setUint32(4, at / 30000 + steps);
    const key = await crypto.subtle.importKey('raw', Uint8Array.from(bits.match(/.{8}/g), (byte) => parseInt(byte, 2)),
      { name: 'HMAC', hash: 'SHA-1' }, false, ['sign']);
    const mac = new DataView(await crypto.subtle.sign('HMAC', key, time));
    return String((mac.getUint32(mac.getUint8(19) & 15) & 0x7fffffff) % 1e6).padStart(6, '0');
  };
  const NO_WAIT = { connection: 'close' };        // the server ends a connection that rests, which a request may meet
  const call = async (board, route, fields) => {
    const body = new FormData();
    for (const [name, values] of Object.entries(fields || {})) {
      for (const value of [values].flat()) body.append(name, ...(value.buffer ? [new Blob([value.buffer]), value.name] : [value]));
    }
    const headers = { ...NO_WAIT, 'X-TOTP': await code(board.secret) };
    const answer = await fetch(SERVER + board.path + route, fields ? { method: 'POST', headers, body } : { headers });
    if (!answer.ok) throw new Error(`${route} answered ${answer.status}`);
    return answer.json();
  };
  const session = (answer) => ({ name: 'session', value: /session=([^;]+)/.exec(answer.headers.get('set-cookie'))[1], url: HOME });
  // A name no board has had.
  const unused = () => `/b/check-${run}-${++count}`;
  const newBoard = async (perm = 'private', options = {}) => {
    const { owner = true, display = '', path = display ? '/b/b-x-b' : unused() } = options;
    const board = { path, secret: 'A'.repeat(32) };
    const setup = await fetch(`${SERVER}${path}/setup`, { method: 'POST', headers: NO_WAIT,
      body: new URLSearchParams({ secret: board.secret, code: await code(board.secret), display }) });
    if (!setup.ok) throw new Error(`setup answered ${setup.status}`);
    board.cookie = session(setup);
    made.push(board);
    if (perm !== 'private') await call(board, '/settings', { perm });
    if (owner) await context.addCookies([board.cookie]);
    return board;
  };
  const file = (name, content) => ({ name, mimeType: '', buffer: Buffer.from(content) });
  // Starts as a film does, so it goes as one; no browser plays it.
  const FILM = { name: 'film.mp4', mimeType: 'video/mp4', buffer: Buffer.from('\0\0\0\x18ftypisom\0\0\0\0isommp42', 'latin1') };
  const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAACgAAAAeCAIAAADRv8uKAAAAK0lEQVR4nO3NMQ0AAAgDsInCC8rxgww4mvRvqudExGKxWC'
    + 'wWi8VisVj8N14G7HJbeKXvDwAAAABJRU5ErkJggg==', 'base64');
  const picture = (name = 'photo.png') => ({ name, mimeType: 'image/png', buffer: PNG });     // 40 x 30
  // Posts a text, or files each under its field; the first new post's id.
  const post = async (board, what) =>
    (await call(board, '/message', typeof what === 'string' ? { message: what } : what)).posts[0].id;
  // What is on the board, the newest first: a pasted text, or a file's type and name.
  const posts = async (board) => (await call(board, '/messages')).messages.map((m) =>
    (m.type === 'text' && m.filename === `${m.id}.txt` ? m.content : `${m.type} ${m.filename}`));
  const newest = async (board) => (await posts(board))[0];
  // What a function of tests/epub_books.py makes, as a file.
  const book = async (name, query = {}, as) => {
    const answer = await fetch(`${SERVER}/made/${name}?${new URLSearchParams(query)}`, { headers: NO_WAIT });
    return { name: as, buffer: Buffer.from(await answer.arrayBuffer()) };
  };

  // --- What a person has in front of them
  // WebKit reports as an error that a page moved on what it saw resized, which is no fault and nothing to see.
  const heard = (error) => { if (!error.message.startsWith('ResizeObserver loop')) threw.push(error.message); };
  // The login ends, once the page's poll, which would meet that first, is on its way.
  const endLogin = async () => { await sleep(300); await context.clearCookies(); };
  const LIVE = '[data-state=live], [data-state=locked]';
  const open = async (path, { ready = LIVE, before, site = HOME } = {}) => {
    const p = await context.newPage();
    p.on('pageerror', heard);
    // A frame's move to a blob: address is a download to Firefox on an iPhone.
    p.on('framenavigated', (frame) => { if (frame.url().startsWith('blob:')) threw.push('a frame to a blob: address'); });
    p.on('dialog', (dialog) => { asked.push(dialog.message()); return answer ? dialog.accept() : dialog.dismiss(); });
    if (before) await before(p);
    await p.goto(new URL(path.path ?? path, site).href);
    await p.locator(ready).first().waitFor({ state: 'attached' });
    return p;
  };
  const box = (p) => p.getByPlaceholder(/^Type or paste/);
  const button = (p, name) => p.getByRole('button', { name, exact: true });
  const card = (p, text) => p.locator('.message').filter({ hasText: text });
  const says = (p, text, ms = LONG_WAIT) => p.getByText(text).first().waitFor({ timeout: ms });
  const dot = (p) => p.getByRole('status').first();
  const dotSays = async (p) => (await dot(p).textContent()).trim();
  const cards = (p) => p.locator('.message').count();
  // A tap at a thing's middle, whatever is there: click() waits until the thing would take it.
  const tap = async (at) => {
    const b = await at.boundingBox();
    await at.page().mouse.click(b.x + b.width / 2, b.y + b.height / 2);
  };
  // The event (a new tab, a download) that something done brings.
  const brings = async (event, where, act) => (await Promise.all([where.waitForEvent(event), act()]))[0];
  // A thing far away on a long board, scrolled to until it stands still: WebKit draws the cards on the way there late, and
  // moves it while they come. (The driver's own scroll takes a card that is not drawn yet for one on the screen.)
  const reached = async (at) => {
    let y;
    await until('it stands still', async () => {
      const before = y;
      await at.evaluate((el) => el.scrollIntoView({ block: 'center' }));
      await sleep(300);
      y = (await at.boundingBox()).y;
      return y === before;
    });
    return at;
  };
  const onScreen = async (at) => {
    const b = await at.boundingBox(), v = at.page().viewportSize();
    return !!b && b.x >= -1 && b.y >= -1 && b.x + b.width <= v.width + 1 && b.y + b.height <= v.height + 1;
  };
  // The code of the board typed into the dialog, whose field has the focus.
  const giveCode = async (p, { secret }, steps, at) => {
    await p.keyboard.type(await code(secret, steps, at));
    await p.keyboard.press('Enter');
  };
  // The dialog opens once the server has said what can be switched.
  const openSettings = async (p) => { await button(p, 'Settings').click(); await button(p, 'Save').waitFor(); };
  const send = async (p, text) => { await box(p).fill(text); await button(p, 'Send message').click(); };
  // Answers a request that matches with what `reply` does, until the function this gives is called.
  const stand = async (p, address, reply) => { await p.route(address, reply); return () => p.unroute(address); };
  // Lets a request through at once, and its answer to the page after `ms`; or, `ms` a function, which is called once the
  // server has answered, when what it gives comes true.
  const late = async (r, ms) => {
    const q = r.request(), sent = q.headers(), { pathname, search } = new URL(q.url()), [login] = await context.cookies();
    const headers = { ...NO_WAIT, 'x-wpaste': '1', cookie: login ? `session=${login.value}` : '',
      'content-type': sent['content-type'] || '' };
    const answer = await fetch(SERVER + pathname + search, { method: q.method(), headers, body: q.postDataBuffer() });
    const body = Buffer.from(await answer.arrayBuffer());
    await (typeof ms === 'function' ? ms() : sleep(ms));
    if (answer.headers.has('set-cookie')) await context.addCookies([session(answer)]);
    await r.fulfill({ status: answer.status, contentType: answer.headers.get('content-type'), body }).catch(() => {});
  };
  // Holds back the answers to what a page asks of `address`, each the one the server had when the page asked:
  // [comes true once the server has answered the first, lets them all go].
  const held = async (p, address) => {
    let ask, go;
    const asked = new Promise((resolve) => { ask = resolve; }), goes = new Promise((resolve) => { go = resolve; });
    await p.route(address, (r) => late(r, () => { ask(); return goes; }));
    return [asked, go];
  };
  // A drop, or a paste, of files and texts ({ type: text }); whether the page took it for itself.
  const hand = (at, kind, files = [], texts = {}) => at.evaluate((el, [kind, files, texts]) => {
    const data = new DataTransfer();
    for (const [name, type, bytes] of files) data.items.add(new File([Uint8Array.from(bytes)], name, { type }));
    for (const [type, text] of Object.entries(texts)) data.setData(type, text);
    const event = new Event(kind, { bubbles: true, cancelable: true });
    Object.defineProperty(event, kind === 'drop' ? 'dataTransfer' : 'clipboardData', { value: data });
    return !el.dispatchEvent(event);
  }, [kind, files.map((f) => [f.name, f.mimeType, [...f.buffer]]), texts]);
  // What the clipboard holds, by a paste that the page never hears of.
  const clipboard = async (p) => {
    await p.evaluate(() => {
      window.pasted = new Promise((resolve) => addEventListener('paste', (e) => {
        e.preventDefault();
        e.stopImmediatePropagation();
        resolve({ text: e.clipboardData.getData('text/plain'), html: e.clipboardData.getData('text/html'),
          files: [...e.clipboardData.files].map((f) => f.type) });
      }, { capture: true, once: true }));
    });
    await p.keyboard.press('ControlOrMeta+V');
    return p.evaluate(() => Promise.race([window.pasted, new Promise((resolve) => setTimeout(resolve, 3000, 'no paste came'))]));
  };

  const STEPS = [];
  const TWO = ['chromium', 'webkit'], EVERY = [...TWO, 'firefox'];
  const step = (name, act, widths = [DESK], engines = TWO, visitor = {}) => STEPS.push({ name, act, widths, engines, visitor });

  // --- Sending
  step('Send posts what was typed, once, says so and empties the box, which stays on the screen', async () => {
    const board = await newBoard(), p = await open(board);
    await send(p, 'one\ntwo');
    await says(p, 'Sent');
    await card(p, 'two').waitFor({ timeout: SOON });
    same('the box', await box(p).inputValue(), '');
    same('Send is on the screen', await onScreen(button(p, 'Send message')), true);
    await p.getByText('Sent', { exact: true }).waitFor({ state: 'hidden' });
    same('the board', await posts(board), ['one\ntwo']);
  }, BOTH);

  step('A double tap on Send posts once, a quick one and a slow one', async () => {
    const board = await newBoard(), p = await open(board);
    for (const [text, between] of [['quick', 0], ['slow', 200]]) {
      await box(p).fill(text);
      await tap(button(p, 'Send message'));
      await sleep(between);
      await tap(p.locator('[type=submit].btn'));
      await card(p, text).waitFor();
      await again();
    }
    same('the board', await posts(board), ['slow', 'quick']);
    same('it says', await p.locator('.toast').count(), 0);
  });

  step('Files picked go as what they are, whichever picker took them; Clear drops them', async (width, engine) => {
    const board = await newBoard(), p = await open(board);
    await p.getByLabel('Others').setInputFiles([file('gone.bin', 'x')]);
    await says(p, 'gone.bin');
    await button(p, 'Clear').click();
    await until('the name', () => p.getByText('gone.bin').count(), 0);
    await p.getByLabel('Images').setInputFiles(picture('shot.png'));
    await p.getByLabel('Videos').setInputFiles(FILM);
    const notes = file('notes.md', '# Notes\n\nread **me**');
    await p.getByLabel('Others').setInputFiles([picture(), notes, file('data.bin', Buffer.alloc(300000))]);
    await says(p, 'photo.png; notes.md; data.bin');
    // Everything the bar by the box says while they go: what it says as they are saved flashes by.
    await p.evaluate(() => {
      const bar = document.getElementById('uploadProgress');
      window.said = [];
      new MutationObserver(() => window.said.push(bar.textContent)).observe(bar, { childList: true, subtree: true });
    });
    // A slow link, which only Chromium's driver can make: under a second for these files.
    if (engine === 'chromium') await (await context.newCDPSession(p)).send('Network.emulateNetworkConditions',
      { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: 400000 });
    await send(p, 'with them');
    await p.locator('.message h1', { hasText: 'Notes' }).waitFor();
    await until('the picture', () => p.getByRole('img', { name: 'photo.png' }).evaluate((i) => i.naturalWidth), 40);
    const said = await p.evaluate(() => window.said);
    same('it said they are being saved', said.includes('Saving…'), true);
    if (engine === 'chromium') same('it said how far they are', said.some((s) => /^[1-9]\d?%$/.test(s)), true);
    same('the film has its player\'s controls', await p.locator('.message video').evaluate((v) => v.controls), true);
    same('the board', (await posts(board)).sort(),
      ['file data.bin', 'image photo.png', 'image shot.png', 'text notes.md', 'video film.mp4', 'with them']);
    same('the names', await p.getByText('photo.png; notes.md').count(), 0);
  });

  step('A drop anywhere posts its files, or its text; one into the text box is the box\'s', async () => {
    const board = await newBoard('read'), p = await open(board);
    // The driver's own drop asks first, as a browser does: a page that does not ask for it gets none.
    await p.locator('h2').drop({ files: [picture(), file('data.bin', 'x')], data: { 'text/plain': 'their names' } });
    await card(p, 'data.bin').waitFor();
    // And the page takes it for itself: else the browser opens a dropped file in the page's place.
    same('the page took it', await hand(p.locator('h2'), 'drop', [], { 'text/plain': 'dropped words' }), true);
    await card(p, 'dropped words').waitFor();
    same('the page took it', await hand(box(p), 'drop', [], { 'text/plain': 'for the box' }), false);
    await hand(box(p), 'drop', [file('second.bin', 'x')]);
    await card(p, 'second.bin').waitFor();
    same('the board', (await posts(board)).sort(), ['dropped words', 'file data.bin', 'file second.bin', 'image photo.png']);
    await endLogin();
    await p.reload();
    await hand(p.locator('h2'), 'drop', [picture('refused.png')]);
    await says(p, 'This board is read-only.');
  });

  step('What is dragged from the page itself is no post, a link pressed as the mouse slips too; the text box takes it',
    async (width, engine) => {
      const board = await newBoard('public'), p = await open(board);
      const text = '# Links\n\n**words** and [a page](https://example.com/a)';
      await call(board, '/message', { image: picture() });
      await send(p, text);
      await card(p, 'a page').waitFor();
      const link = (name) => p.getByRole('link', { name }), words = p.locator('.message strong');
      const drag = async (at, to) => {
        const b = await at.boundingBox(), [x, y] = [b.x + b.width / 2, b.y + b.height / 2];
        await p.mouse.move(x, y);
        await p.mouse.down();
        await p.mouse.move(x + 6, y + 2);
        await p.mouse.move(...(to || [x + 100, y + 8]), { steps: 4 });
        await p.mouse.up();
        await sleep(500);
      };
      // Playwright's WebKit takes the first 12 px for a click's, and hangs on a picture's drag.
      await words.dblclick();
      for (const at of [link('Copy Paste Board'), link(/Public board/), link('a page'), words,
        ...(engine === 'webkit' ? [] : [p.locator('.message img')])]) {
        await drag(at);
        same(`the board after ${await at.evaluate((e) => e.outerHTML.slice(0, 60))}`, await posts(board),
          [text, 'image photo.png']);
      }
      same('the page', new URL(p.url()).pathname, board.path);
      await words.dblclick();
      const field = await box(p).boundingBox();
      await drag(words, [field.x + 60, field.y + 20]);
      same('the text box', (await box(p).inputValue()).trim(), 'words');
      same('the board', await posts(board), [text, 'image photo.png']);
    }, [DESK], EVERY);

  step('A paste posts what was copied: text, a picture, files, and of a spreadsheet\'s cells the text', async () => {
    const board = await newBoard(), p = await open(board);
    await send(p, 'copied text');
    await button(card(p, 'copied text'), 'Copy').click();
    await until('the box', () => box(p).inputValue(), '');
    await p.locator('h2').click();
    await p.keyboard.press('ControlOrMeta+V');
    await until('the board', () => posts(board), ['copied text', 'copied text']);
    const cells = { 'text/plain': 'a\tb', 'text/html': '<table><tr><td>a<td>b</table>' };
    await hand(p.locator('body'), 'paste', [picture('cells.png')], cells);
    await until('the board', () => newest(board), 'a\tb');
    // A picture copied in a browser: an <img> beside it, and in Firefox its address as text.
    await hand(p.locator('body'), 'paste', [picture('image.png')],
      { 'text/plain': 'https://example.com/a.png', 'text/html': '<img src="https://example.com/a.png">' });
    await until('the board', () => newest(board), 'image image.png');
    await p.getByLabel('Others').focus();       // a picker keeps the focus after a pick, and takes no text
    await hand(p.getByLabel('Others'), 'paste', [], { 'text/plain': 'beside a picker' });
    await until('the board', () => newest(board), 'beside a picker');
    await box(p).focus();
    same('the page took the cells', await hand(box(p), 'paste', [picture('cells.png')], cells), false);
    await hand(box(p), 'paste', [file('kept.bin', 'x')], { 'text/plain': 'file:///tmp/kept.bin' });
    await until('the board', () => newest(board), 'file kept.bin');
    await hand(box(p), 'paste', [picture('alone.png')]);       // a screenshot, with no text beside it
    await until('the board', () => newest(board), 'image alone.png');
    const name = p.getByLabel('Private board name');
    await name.focus();
    same('the page took a name pasted into its field', await hand(name, 'paste', [], { 'text/plain': 'a name' }), false);
    same('posts', (await posts(board)).length, 7);
    // Firefox keeps picked files over a reload: they are named again, or they would go unseen with the next message.
    await p.getByLabel('Others').setInputFiles([file('left.bin', 'x')]);
    await p.reload();
    await p.locator(LIVE).waitFor({ state: 'attached' });
    await until('the picked files that are named', async () => await p.getByText('left.bin').count()
      === await p.getByLabel('Others').evaluate((picker) => picker.files.length));
  }, [DESK], EVERY);

  step('Stop ends an upload and keeps what was typed; a second tap on it sends nothing', async () => {
    const board = await newBoard(), p = await open(board);
    let held;
    const goes = await stand(p, /\/message$/, (r) => { held = r; });
    await p.getByLabel('Others').setInputFiles([file('kept.bin', 'x')]);
    await send(p, 'not yet');
    await button(p, 'Stop').dblclick();
    await says(p, 'Stopped');
    await held.abort().catch(() => {});       // else the driver would let it go, stopped or not
    await goes();
    await again();
    same('the box', await box(p).inputValue(), 'not yet');
    same('the board', await posts(board), []);
    await button(p, 'Send message').click();
    await until('the board', async () => (await posts(board)).sort(), ['file kept.bin', 'not yet']);
  });

  step('An upload that breaks off says so, keeps what was typed and looks at the board at once', async () => {
    // The poll that the server holds sits on the connection that broke.
    const board = await newBoard(), p = await open(board, { before: (p) => stand(p, /last-update\?wait/, () => {}) });
    const ends = [['the connection broke', (r) => r.abort()], ['a proxy gave up', (r) => r.fulfill({ status: 502 })]];
    for (const [text, reply] of ends) {
      await post(board, `before: ${text}`);
      await sleep(500);
      same('it shows by itself', await card(p, `before: ${text}`).count(), 0);
      const goes = await stand(p, /\/message$/, reply);
      await send(p, text);
      const said = p.locator('.toast, #uploadProgress').filter({ hasText: 'No answer. It may have arrived' });
      await until('it says, by the box and as a toast', () => said.count(), 2);
      await card(p, `before: ${text}`).waitFor({ timeout: SOON });
      same('the box', await box(p).inputValue(), text);
      await goes();
      await again();
      await button(p, 'Send message').click();
      await until('the board', () => newest(board), text);
      await until('the box', () => box(p).inputValue(), '');
      await again();
    }
  });

  step('What is typed while an upload runs stays, and nothing picked for it can be changed', async () => {
    const board = await newBoard(), p = await open(board);
    let arrive, choosers = 0;
    p.on('filechooser', () => { choosers++; });
    await stand(p, /\/message$/, (r) => { arrive = () => r.continue(); });
    await send(p, 'the first');
    await tap(button(p, 'Clear'));
    await tap(p.getByText('Others', { exact: true }));
    same('the box', await box(p).inputValue(), 'the first');
    await box(p).fill('the next');
    await until('the upload', () => !!arrive);
    arrive();
    await card(p, 'the first').waitFor();
    same('the box', await box(p).inputValue(), 'the next');
    same('the files to choose from opened', choosers, 0);
  });

  step('What can\'t be sent is said: nothing at all, or too much', async () => {
    const board = await newBoard(), p = await open(board);
    await button(p, 'Send message').click();
    await says(p, 'Nothing to send.');
    await again();
    await p.getByLabel('Others').setInputFiles([file('big.bin', Buffer.alloc(3 << 20))]);     // the server takes 2 MB
    await send(p, 'with a big one');
    await says(p, 'Too large');
    same('the box', await box(p).inputValue(), 'with a big one');
    same('the board', await posts(board), []);
  });

  step('A picked file that is gone since is said to be, and nothing is sent', async () => {
    const board = await newBoard(), p = await open(board);
    await box(p).fill('with it');
    await p.getByLabel('Others').evaluate(async (picker) => {
      const folder = await navigator.storage.getDirectory(), data = new DataTransfer();
      const at = await folder.getFileHandle('gone.bin', { create: true });
      const writer = await at.createWritable();
      await writer.write('was here');
      await writer.close();
      data.items.add(await at.getFile());
      picker.files = data.files;
      await folder.removeEntry('gone.bin');
    });
    await button(p, 'Send message').click();
    await says(p, "Nothing was sent: a file can't be read.");
    same('the board', await posts(board), []);
    same('the box', await box(p).inputValue(), 'with it');
  }, [DESK], ['chromium', 'firefox']);      // Playwright's WebKit keeps no file of a page's own to take away

  step('A send after the login has ended asks for the code, then goes; with the dialog closed it stays in the box', async () => {
    const board = await newBoard(), p = await open(board);
    await endLogin();
    await p.getByLabel('Others').setInputFiles([file('with.bin', 'x')]);
    await send(p, 'late');
    await says(p, 'Enter the current code');
    await p.keyboard.press('Escape');
    same('the box', await box(p).inputValue(), 'late');
    await again();
    await button(p, 'Send message').click();
    await says(p, 'Enter the current code');
    await giveCode(p, board);
    await card(p, 'late').waitFor();
    await button(p, 'Log out').waitFor();
    same('the board', (await posts(board)).sort(), ['file with.bin', 'late']);
    same('the box', await box(p).inputValue(), '');
  });

  step('Two pastes that met the ended login both go once the code is right, and none when the dialog is closed', async () => {
    const board = await newBoard(), p = await open(board);
    await endLogin();
    await stand(p, /\/message$/, async (r) => { await sleep(300); await r.continue(); });      // both on their way at once
    const two = (...texts) => Promise.all(texts.map((text) => hand(p.locator('body'), 'paste', [], { 'text/plain': text })));
    await two('dropped 1', 'dropped 2');
    await says(p, 'Enter the current code');
    await button(p, 'Close').click();
    await two('first', 'second');
    await says(p, 'Enter the current code');
    await sleep(500);
    await giveCode(p, board);
    await until('the board', async () => (await posts(board)).sort(), ['first', 'second']);
  });

  step('Before the page\'s script has run, nothing typed is lost and nothing moves', async () => {
    const board = await newBoard();
    for (const [owner, field] of [[true, box], [true, (p) => p.getByLabel('Private board name')], [false, null]]) {
      if (!owner) await endLogin();
      let load;
      const p = await context.newPage();
      p.on('pageerror', heard);
      await p.route(/scripts\.js/, (r) => { load = () => r.fallback(); });
      await p.goto(HOME + board.path, { waitUntil: 'commit' });
      await p.locator('#toasts').waitFor({ state: 'attached' });
      const parts = p.locator('h1, h2, input, textarea, button, .board-name, .perm-badge, a');
      // Not the cards' own: they come with the list, which the script draws.
      const places = () => parts.evaluateAll((all) => all.filter((el) => el.offsetParent && !el.closest('.message')).map((el) => {
        const { x, y, width } = el.getBoundingClientRect();
        return [el.textContent.trim(), ...[x, y, width].map(Math.round)].join(' ');
      }));
      if (field) {
        await field(p).fill('typed early');
        await (field === box ? button(p, 'Send message').click() : p.keyboard.press('Enter'));
        await sleep(300);
      }
      const before = await places();
      await until('the script is asked for', () => !!load);
      load();
      await p.locator(LIVE).first().waitFor({ state: 'attached' });
      if (field) same('the field', await field(p).inputValue(), 'typed early');
      same('what moved', (await places()).filter((at) => !before.includes(at)), []);
      if (field === box) {
        await button(p, 'Send message').click();
        await card(p, 'typed early').waitFor();
      }
      await p.close();
    }
  }, BOTH);

  // --- The address of a post
  // Whether a card is marked as the one that a link named: a ring that the first card of the page has not.
  const ringed = (at) => at.evaluate((el) =>
    getComputedStyle(el).boxShadow !== getComputedStyle(document.querySelector('.message')).boxShadow);
  step('A post\'s address opens the page at its card, ringed and ready for Tab; a scroll or a send lets go of it', async (width) => {
    const board = await newBoard();
    const target = await post(board, 'the one that is linked');
    // More than the 12 cards that are drawn first, so the linked one comes with the rest.
    for (let i = 0; i < 14; i++) await post(board, i % 2 ? { image: picture(`${i}.png`) } : `post ${i}\n${'line\n'.repeat(40)}`);
    const linked = (p) => card(p, 'the one that is linked'), there = (p) => onScreen(linked(p));
    const at = `${board.path}#message-${target}`, p = await open(at);
    await until('the card is on the screen', () => there(p));
    await until('its ring', () => ringed(linked(p)));
    await until('its ring', () => ringed(linked(p)), false);
    await p.keyboard.press('Tab');
    same('Tab goes to', await p.evaluate(() => document.activeElement.closest('.message')?.id), `message-${target}`);
    await p.mouse.move(600, 400);
    await p.mouse.wheel(0, -900);
    await until('the address', () => new URL(p.url()).hash, '');
    const other = await open(at);
    await until('the card is on the screen', () => there(other));
    await box(other).fill('sent from there');
    await box(other).press('Tab');
    await button(other, 'Send message').press('Enter');
    await until('the address', () => new URL(other.url()).hash, '');
    if (width !== DESK) return;
    // The address as an agent sends it, followed by someone who is logged out: the code, then the card.
    await context.clearCookies();
    const locked = await open(at);
    await button(locked, 'Enter code').click();
    await giveCode(locked, board);
    await until('the card is on the screen', () => there(locked));
  }, BOTH);

  step('A linked card stays on the screen when others post above it', async () => {
    const board = await newBoard();
    for (let i = 0; i < 8; i++) await post(board, `post ${i}\n${'line\n'.repeat(40)}`);
    const all = (await call(board, '/messages')).messages;
    for (const { id } of [all[2], all.at(-1)]) {        // one in the middle, and the last on the page
      const p = await open(`${board.path}#message-${id}`), linked = p.locator(`#message-${id}`);
      // Its top just under the window's, not above it nor far down: 16 px under it by the style, so 50 holds that too.
      const there = async () => { const { y } = await linked.boundingBox(); return y >= 0 && y < 50; };
      await until('its top is under the window\'s', there);
      const added = await post(board, `new above it\n${'line\n'.repeat(60)}`);
      await p.locator(`#message-${added}`).waitFor({ state: 'attached' });
      await sleep(300);
      await until('its top is still under the window\'s', there);
      await p.close();
    }
  }, BOTH);

  step('A link to another post, followed on the open page, goes to that card', async () => {
    const board = await newBoard();
    const target = await post(board, 'the first post');
    for (let i = 0; i < 6; i++) await post(board, `post ${i}\n${'line\n'.repeat(40)}`);
    await post(board, `**see** [the first](#message-${target})`);
    const p = await open(board);
    await p.getByRole('link', { name: 'the first' }).click();
    const named = card(p, 'the first post');
    await until('the card is on the screen', () => onScreen(named));
    await until('its ring', () => ringed(named));
    const added = await post(board, `new above it\n${'line\n'.repeat(60)}`);
    await p.locator(`#message-${added}`).waitFor({ state: 'attached' });
    await sleep(300);
    await until('the card stays on the screen', () => onScreen(named));
  });

  step('An address that names a button of the page gives it no focus, and the button works all the same', async () => {
    const board = await newBoard();
    await post(board, `**press** [here](${HOME}${board.path}#deleteAllBtn)`);
    const focused = (p) => p.evaluate(() => document.activeElement.id);
    const p = await open(`${board.path}#deleteAllBtn`);
    await sleep(300);
    same('the focus', await focused(p), '');
    await p.keyboard.press('Enter');
    await p.getByRole('link', { name: 'here' }).click();
    await sleep(300);
    same('the focus', await focused(p), '');
    const other = await brings('page', context, () =>
      p.evaluate(() => { window.open(location.href.replace('deleteAllBtn', 'themeToggle')); }));
    await other.locator(LIVE).waitFor({ state: 'attached' });
    await p.bringToFront();
    await other.bringToFront();
    await sleep(300);
    same('the focus in a tab opened beside it', await focused(other), '');
    await button(p, 'Open board').focus();
    await p.keyboard.press('Tab');
    same('the reader\'s own Tab goes to', await focused(p), 'deleteAllBtn');
    same('asked', asked, []);
    answer = false;
    await button(p, 'Delete all').click();
    same('asked', asked, ['Delete all messages on this board?']);
  });

  // --- Copying
  step('Copy gives a post\'s own text, and its rendering beside it; the focus stays, and later copies are their own', async () => {
    const board = await newBoard(), text = '# A title\n\n- **one**\n- `two`';
    await post(board, 'an older post');
    await post(board, text);
    const p = await open(board), copy = button(card(p, 'A title'), 'Copy');
    await copy.focus();
    await p.keyboard.press('Enter');
    await says(p, 'Text copied to clipboard!');
    same('the focus is on Copy', await copy.evaluate((el) => el === document.activeElement), true);
    let held = await clipboard(p);
    same('the text', held.text, text);
    same('the rendering', /<li><strong>one<\/strong><\/li>/.test(held.html), true);
    await button(card(p, 'A title'), 'Show Raw').click();
    await copy.click();
    await until('the rendering of what shows raw', async () => (held = await clipboard(p)).html, '');
    await button(card(p, 'an older post'), 'Copy').click();
    same('the text', (await clipboard(p)).text, 'an older post');
    await p.keyboard.press('ControlOrMeta+C');       // nothing is selected: the newest post
    same('the text', (await clipboard(p)).text, text);
    await card(p, 'an older post').locator('pre').selectText();
    await p.keyboard.press('ControlOrMeta+C');
    same('the text', (await clipboard(p)).text.trim(), 'an older post');
  }, [DESK], EVERY);

  step('Copy on a picture gives the picture, one far down the page too, and one that is pasted is posted', async () => {
    const board = await newBoard();
    await post(board, { image: picture('far.png') });
    for (let i = 0; i < 12; i++) await post(board, `post ${i}\n${'line\n'.repeat(30)}`);
    const p = await open(board);
    await button(card(p, 'far.png'), 'Copy').evaluate((el) => el.click());
    await says(p, 'Image copied to clipboard!');
    same('the clipboard', (await clipboard(p)).files, ['image/png']);
    await p.keyboard.press('ControlOrMeta+V');
    await until('the board', () => newest(board), 'image image.png');
    await until('the picture', () => p.locator('.message img').first().evaluate((i) => i.naturalWidth), 40);
    await button(card(p, 'post 11'), 'Copy').click();          // words on the clipboard in the picture's place
    await p.keyboard.press('ControlOrMeta+C');       // nothing is selected: the newest post, a picture
    await until('the clipboard', async () => (await clipboard(p)).files, ['image/png']);
    // Over plain HTTP a page may not hand over a picture: its link.
    const plain = await open(await newBoard('public', { owner: false }));
    await plain.goto(plain.url().replace('localhost:8000', 'wpaste.test'));
    await hand(plain.locator('h2'), 'drop', [picture('plain.png')]);
    await button(card(plain, 'plain.png'), 'Copy').click();
    await says(plain, 'Link copied to clipboard!');
  }, [DESK], EVERY);

  step('Copy Links gives the address of a post\'s own bytes', async () => {
    const board = await newBoard();
    await post(board, 'the words');
    await post(board, { file: file('data.txt', 'its bytes') });
    await post(board, { image: picture() });
    const p = await open(board);
    const links = [['the words', 'text/plain', 9], ['data.txt', 'text/plain', 9], ['photo.png', 'image/png', 100]];
    for (const [text, type, bytes] of links) {
      await button(card(p, text), 'Copy Links').click();
      await says(p, 'Link copied to clipboard!');
      const link = (await clipboard(p)).text;
      same('it starts with the site\'s address', link.startsWith(`${HOME}/`), true);
      same('what is at the link', await p.evaluate(async (url) => {
        const answer = await fetch(url);
        return [answer.headers.get('content-type').split(';')[0], (await answer.arrayBuffer()).byteLength];
      }, link), [type, bytes]);
    }
  }, [DESK], EVERY);

  step('While a dialog is open nothing is copied from the page or posted to it, and its field takes a paste', async () => {
    const board = await newBoard(), p = await open(board);
    await send(p, '123456');
    await button(card(p, '123456'), 'Copy').click();
    await until('the box', () => box(p).inputValue(), '');
    await post(board, 'the newest');
    await card(p, 'the newest').waitFor();
    await button(p, 'Log out').click();
    await button(p, 'Enter code').click();
    await p.keyboard.press('ControlOrMeta+V');       // the field has the focus
    same('the field', await p.getByLabel('Authenticator code').inputValue(), '123456');
    await button(p, 'Close').click();

    const second = await newBoard(), q = await open(second);
    await post(second, 'behind it');
    await card(q, 'behind it').waitFor();
    await openSettings(q);
    await button(q, 'Save').focus();
    await q.keyboard.press('ControlOrMeta+C');
    same('the clipboard', (await clipboard(q)).text, '123456');
    await q.keyboard.press('ControlOrMeta+V');
    // Nothing is posted, and the page still takes the drop: else the browser would open the file in the page's place.
    same('the page took it', await hand(q.locator('#modal'), 'drop', [file('data.bin', 'x')]), true);
    await sleep(500);
    same('the board', await posts(second), ['behind it']);
  }, [DESK], EVERY);

  // --- Drawing
  // What each post shows: on a board only its owner posts to, and where anyone may. A piece of the HTML it is drawn as;
  // PLAIN, its text as it is; SOURCE, the same with Show Rendered beside it. A file has its name.
  const PLAIN = 'plain', SOURCE = 'source';
  const SHAPES = [
    ['# Title\n\n- an item', '<h1>Title</h1>'],
    ['see [the page](https://example.com/a?b[]=1)', '<a href="https://example.com/a?b%5B%5D=1">the page</a>'],
    ['| a | b |\n|---|---|\n| 1 | 2 |', '<td>2</td>'],
    ['**a line**\nand the next', '<strong>a line</strong><br>'],
    ['**a line**\nand the next', '<strong>a line</strong>\nand', , 'wrapped.md'],
    ['A title alone\n=============\n\nin a file', '<h1>A title alone</h1>', , 'one-sign.markdown'],
    ['**at** https://example.com/x, me@example.com, www.example.com, //host/x', '<a href="https://example.com/x">'
      + 'https://example.com/x</a>, <a href="mailto:me@example.com">me@example.com</a>, www.example.com, //host/x'],
    // Code, configs, diffs and data, whatever signs of Markdown they hold
    ['# one comment\nx = 1', PLAIN],
    ['#!/bin/sh\n# a script\n- not a list', PLAIN],
    ['# a config\n- item\nname: x\nport: 8', PLAIN],
    ['int main() {\n  # a\n  - b\n}', PLAIN],
    ['{"text": "**bold** and [a](https://b.c)"}', PLAIN],
    ['diff --git a/x.md b/x.md\n--- a/x.md\n+++ b/x.md\n@@ -1 +1 @@\n-**old**\n+**new**', PLAIN],
    ['# Title\n\n**bold**', PLAIN, , 'notes.txt'],
    ['vector<int> v', PLAIN],
    ['diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n@@ -1 +1,2 @@\n Run it with **care**.\n+Then stop.',
      PLAIN],
    ['/**\n * Greets.\n */\nfunction hi(name) {\n\treturn `hi ${name}`;\n}', PLAIN],
    ['# Release\n\n- fixed the login\n\nNote: restart the server', '<h1>Release</h1>'],
    // HTML: source where a stranger may have sent it
    ['<h2>Plan</h2>\n<p>all <b>of</b> it</p>', '<h2>Plan</h2>', SOURCE],
    ['<p>by its name</p> and more', '<p>by its name</p>', SOURCE, 'page.html'],
    ['<system-reminder>a note</system-reminder>', PLAIN, SOURCE],
    ['<int> is a type', PLAIN, SOURCE],
    ['<h2>Log</h2>\n<pre>\n\n# building\n- **a.c**\n</pre>', '# building\n- **a.c**', '&lt;h2&gt;Log'],
    ['<!-- a note -->\n## Steps', PLAIN, SOURCE],
    ['<details>\n<summary>Fix</summary>\n\n- escape `</script>` here\n\n</details>', '<code>&lt;/script&gt;</code>',
      '&lt;details&gt;'],
    ['<h1 align="center">x</h1>\n\nThis is **bold** text.', '<strong>bold</strong>', '&lt;h1 '],
    // Markdown with HTML in it: text where a stranger may have sent it
    ['**a** <kbd>b</kbd>', '<strong>a</strong> <kbd>b</kbd>', '<strong>a</strong> &lt;kbd&gt;b'],
    ['<h1 align="center">x</h1>\n\n## Install\n\n- one', '<h1 align="center">x</h1>', '&lt;h1 align="center"&gt;x'],
    ['<details>\n<summary>Report</summary>\n\n- **one**\n\n</details>', '<li><strong>one</strong></li>', '&lt;details&gt;'],
    ['the <script> tag, `reads <int>` and <int> as a tag\n\n**after**',
      'the &lt;script&gt; tag, <code>reads &lt;int&gt;</code> and &lt;int&gt; as'],
    ['cp <source> <dest>\n\n**after**', 'cp &lt;source&gt; &lt;dest&gt;'],
    ['Use <details> (closed by `</details>`) to fold\n\n**after**', 'Use &lt;details&gt; (closed'],
    ['needs <video preload="none"> here\n\n**after**', 'needs &lt;video preload="none"&gt; here'],
    ['<svg width="40" height="9">\n\n<rect width="9" height="9"/>\n</svg>\n\n**after**', '<rect ', '&lt;rect '],
    ['<svg width="9">\n\nclose it with </svg> at the end\n\n**after**', '&lt;svg width="9"&gt;'],
    // Emphasis where no space parts the words
    ['**结论：**可以上线。', '<strong>结论：</strong>可以上线'],
    ['**x** これは**「強調」**です', 'これは<strong>「強調」</strong>です'],
    ['**x** ~~删除。~~后文', '<s>删除。</s>后文'],
    ['支持 **kwargs 参数（**必填**）', '支持 **kwargs 参数（<strong>必填</strong>）'],
    ['**x** 王**、李** 5*3*2', '王**、李** 5<em>3</em>2'],
    ['**x** 한국어**강조(괄호)**입니다', '한국어<strong>강조(괄호)</strong>입니다'],
    ['**x**\n\na**b.**c\n\n好的~~，明天见~~\n\n总价=单价*（1+税率）*数量\n\n**/*.md',
      'a**b.**c</p>\n<p>好的~~，明天见~~</p>\n<p>总价=单价*（1+税率）*数量</p>\n<p>**/*.md'],
    // More of HTML in Markdown: a tag closed in code, drawings wherever they stand, a film
    ['pass -t <s> for seconds\n\n**after**', 'pass -t &lt;s&gt; for'],
    ['<code>cat<<EOF</code> **x**', '<code>cat&lt;&lt;EOF</code> <strong>', '&lt;code&gt;cat'],
    ['- one\n\n  <svg width="9">\n\n  <rect width="9"/>\n  </svg>\n\n**after**', '<rect ', '&lt;rect '],
    ['<div>\n<svg\n  width="9"\n  height="9">\n\n<rect width="9"/>\n</svg><br>\n</div>\n\n**after**', '<rect ', '&lt;rect '],
    ['<progress value="1"></progress>\n<progress value="2"></progress>\n**after**',
      '<progress value="1"></progress>', '&lt;progress '],
    ['<video controls>\n<source src="a.mp4">\n\nno player\n</video>\n\n**after**', '<video controls="">', '&lt;video controls'],
    ['<!-- made by a tool -->\n<!doctype html>\n<html><body><p>a **bold** word</p></body></html>',
      '<p>a **bold** word</p>', '&lt;!doctype'],
    ['<style>\np { margin: 0 }\n\n* { color: red }\n</style>\n<div>a card</div>', '<div>a card</div>', SOURCE],
    // Too much for a browser to lay out at once: its source first, and rendered when asked
    ['**a** '.repeat(501), SOURCE],
  ];
  step('Each kind of post shows as what it is', async () => {
    for (const [perm, column] of [['private', 1], ['read', 1], ['append', 2], ['public', 2]]) {
      const shapes = perm === 'read' || perm === 'append' ? SHAPES.slice(-20) : SHAPES;
      const board = await newBoard(perm), ids = [];
      for (const [text, , , name] of shapes) ids.push(await post(board, name ? { text: file(name, text) } : text));
      const p = await open(board), wrong = [];
      await until('the posts', () => cards(p), shapes.length);
      for (const [i, [text, ...shown]] of shapes.entries()) {
        const at = p.locator(`#message-${ids[i]}`), expected = shown[column - 1] ?? shown[0], name = shown[2];
        const [html, shows, raw] = await at.evaluate((el) => [el.querySelector('.content-container').innerHTML,
          el.querySelector('.show-raw-button')?.textContent, el.querySelector('pre')?.textContent]);
        const right = expected === PLAIN ? !shows && raw === text
          : expected === SOURCE ? shows === 'Show Rendered' && raw === text : shows === 'Show Raw' && html.includes(expected);
        if (!right || (name && !html.includes(name))) wrong.push(`${text} is ${html}`);      // a file shows its name
      }
      same(`on a ${perm} board`, wrong, []);
      await p.close();
    }
  });

  step('Show Raw shows a post as it was sent, and stays while others post; Show Rendered brings it back', async () => {
    const board = await newBoard('public'), text = '<h2>A page</h2>\n<p>of a <b>stranger</b></p>';
    const markdown = '**bold** <kbd>key</kbd>  \nand more';
    await post(board, '**a** '.repeat(501));       // too long a paragraph to be drawn before it is asked for
    await post(board, markdown);
    await post(board, text);
    const p = await open(board), long = p.locator('.message').last();
    await button(card(p, 'bold'), 'Show Raw').click();
    await button(card(p, 'A page'), 'Show Rendered').click();
    await p.getByRole('heading', { name: 'A page' }).waitFor();
    await post(board, 'another');
    await card(p, 'another').waitFor();
    same('the source', await card(p, 'bold').locator('pre').textContent(), markdown);
    await p.getByRole('heading', { name: 'A page' }).waitFor();
    await button(card(p, 'bold'), 'Show Rendered').click();
    await card(p, 'bold').locator('strong').waitFor();
    same('a stranger\'s tag is text still', await card(p, 'bold').locator('kbd').count(), 0);
    await button(card(p, 'bold'), 'Copy').click();
    same('and in what Copy gives', (await clipboard(p)).html.includes('<kbd'), false);
    await button(long, 'Show Rendered').click();
    await until('the long one, drawn when asked', () => long.locator('strong').count(), 501);
    await button(card(p, 'A page'), 'Show Raw').click();
    same('the source', await card(p, 'A page').locator('pre').textContent(), text);
  });

  // Show Raw pressed, and then Show Rendered: how far the button is from where it was, once what comes late has come.
  const stays = async (it, where) => {
    for (const now of ['Show Rendered', 'Show Raw']) {
      const { x, y } = await it.boundingBox();
      await it.click();
      await sleep(600);
      const b = await it.boundingBox(), moved = [b.x - x, b.y - y].map(Math.round);
      same(`${where}: what the button does next`, await it.textContent(), now);
      same(`${where}, then ${now}: how far the button moved`, moved.map((by) => (Math.abs(by) <= 2 ? 0 : by)), [0, 0]);
    }
  };
  // The blank room between a post and its buttons.
  const room = (it) => it.evaluate((el) => {
    const post = el.closest('.message').querySelector('.content-container').getBoundingClientRect();
    return Math.round(el.parentNode.getBoundingClientRect().top - post.bottom);
  });
  const showRaw = (at) => at.getByRole('button', { name: /^Show R/ });

  step('Show Raw and Show Rendered stay where they were pressed, whatever the post\'s height becomes', async () => {
    const board = await chat(ALL, 'read'), id = await post(board, { image: picture() });
    // The first is higher as it is drawn, the second as it was sent, and the third holds pictures.
    const rows = [...Array(60).keys()], high = rows.map((i) => `## Part ${i}`).join('\n\n');
    const wide = '| a | b |\n| --- | --- |\n' + rows.map((i) => `| ${i} | ${'https://example.com/a/'.repeat(9)} |`).join('\n');
    const shots = [1, 2, 3, 4].map((i) => `![a](${board.path}/image/${id}?${i})`).join('\n\n');
    for (const text of [shots, wide, high]) await post(board, { text: file('long.md', text) });
    for (let i = 0; i < 12; i++) await post(board, `**${i}** ` + 'word '.repeat(150));
    const p = await open(board);
    await until('the cards', () => cards(p), 16);
    const at = (i) => showRaw(p.locator('.message').nth(i));
    for (const i of [12, 13, 14]) await stays(await reached(at(i)), `post ${i}`);
    // The button pressed by a key while it is below the screen.
    await at(12).focus();
    await p.evaluate(() => scrollTo(0, 500));
    await p.keyboard.press('Enter');
    await until('it was pressed', () => at(12).textContent(), 'Show Rendered');
    same('the page is where it was, and no room is left', [await p.evaluate(() => scrollY), await room(at(12))], [500, 0]);
  }, BOTH, EVERY);

  step('So they do on a post opened by its link, below cards that were never drawn, and the link is done with', async () => {
    const board = await newBoard('read');
    for (let i = 0; i < 4; i++) await post(board, `**${i}** ` + 'word '.repeat(150));
    const id = await post(board, { text: file('tall.md', '<p style="height: 450px">tall</p>') });
    for (let i = 0; i < 30; i++) await post(board, `**${i}** short`);
    const p = await open(`${board.path}#message-${id}`), it = showRaw(card(p, 'tall.md'));
    await until('it is on the screen', () => onScreen(it));
    await sleep(600);                // the link's own go-to has settled
    await stays(it, 'the linked post');
    await it.click();
    same('no room is left in the middle of a board', await room(it), 0);
    same('the address', new URL(p.url()).hash, '');
    const at = () => p.evaluate(() => scrollY), before = await at();
    await p.mouse.move(200, 300);
    await p.mouse.wheel(0, -900);
    await until('the page goes with the wheel', async () => await at() < before - 200);
  }, BOTH, EVERY);

  step('So they do on the newest post, at the page\'s top, and the next that comes begins on the screen', async () => {
    const board = await newBoard('read');
    await post(board, { text: file('new.md', '<p style="height: 100px">tall</p>') });
    const p = await open(board), it = showRaw(card(p, 'new.md'));
    await until('it is on the screen', () => onScreen(it));
    await stays(it, 'the post');
    await it.click();
    await post(board, 'the next\n'.repeat(20));
    await until('it begins on the screen', async () => {
      const b = await card(p, 'the next').boundingBox();
      return !!b && b.y > 0 && b.y < p.viewportSize().height;
    });
  }, BOTH, EVERY);

  step('Show Raw, then Delete, on the last post, taller than the screen, leaves the one above on the screen', async () => {
    const board = await newBoard();
    await post(board, { text: file('long.md', [...Array(60).keys()].map((i) => `## Part ${i}`).join('\n\n')) });
    for (const text of ['third', 'second', 'first']) await post(board, text);
    const p = await open(board), last = card(p, 'long.md');
    await (await reached(showRaw(last))).click();
    await button(last, 'Delete').click();
    await until('it is gone', () => last.count(), 0);
    await until('the one above is on the screen', () => onScreen(card(p, 'third')));
  }, BOTH, EVERY);

  step('A stranger\'s HTML does nothing before a click: it fetches nothing and holds nobody\'s page', async () => {
    const board = await newBoard('public', { owner: false });
    const tags = [...Array(4000).keys()].map((i) => `<b class=${i}>`).join('');     // parsed, they hold a page for 13 s and more
    await post(board, `<img src="/static/asked-for.png"><p>${tags}<p>a`);
    await post(board, `<p>${tags}<p>a</p>`);       // the same as a page that looks whole
    await post(board, { file: file('drawing.svg', '<svg xmlns="http://www.w3.org/2000/svg"/>') });
    await post(board, `**x** <img src="/static/asked-for.png"> ![a](/static/logo.png)`);
    let fetched = 0;
    const from = Date.now(), p = await context.newPage();
    p.on('request', (r) => { fetched += /asked-for|\/file\//.test(r.url()); });
    await p.goto(HOME + board.path);
    await until('the posts', () => cards(p), 4);
    await send(p, 'the page works');
    await card(p, 'the page works').waitFor();
    same('it is there soon', Date.now() - from < LONG_WAIT, true);
    same('fetched', fetched, 0);
    same('pictures', await card(p, 'drawing.svg').locator('img').count(), 0);
  });

  // What the server was asked since the last look, for itself or for another site: the addresses that match.
  const asksFor = async (of) => (await (await fetch(`${SERVER}/asked`, { headers: NO_WAIT })).json())
    .filter((one) => of.test(one)).map((one) => one.split(' ')[1].replace(HOME, '')).sort();
  step('A picture in a stranger\'s text is a link: nothing is asked for before a tap, and a tap goes there', async () => {
    const theirs = await newBoard('read'), away = 'http://other.example';       // another board of this site, and another site
    const ours = `${theirs.path}/image/${await post(theirs, { image: picture() })}`;
    const long = `${away}/${'long'.repeat(60)}.png`, shown = `${long.slice(0, 200)}…`;      // an address too long to show
    const markdown = `**a report** ![a chart](${away}/chart.png) ![](${away}/bare.png) ![ours](${ours}) `
      + `[![the build](${away}/badge.png)](${away}/builds) ![](data:image/png;base64,${PNG.toString('base64')}) `
      + `![](${long}) <img src="${away}/raw.png">`;
    const page = `<h2>A page</h2><img src="${away}/img.png" alt="a photo"><img srcset="${away}/srcset.png 1x" alt="a wide one">
      <picture><source srcset="${away}/source.png"><img src="${away}/unused.png" alt="a view"></picture><img src="${ours}">
      <video controls src="${away}/film.mp4" poster="${away}/poster.png"></video><audio src="${away}/tone.wav"></audio>
      <video controls><source src="${away}/other.webm">no player</video><table background="${away}/table.png"></table>
      <svg width="40" height="20"><image width="9" height="9" href="${away}/svg.png"/><rect width="9" height="9" fill="red"/></svg>
      <svg width="40" height="20"><linearGradient id="g"><stop stop-color="lime"/></linearGradient>
      <circle r="9" fill="url(#g)"/><circle r="9" mask="url(${away}/mask.png#a)"/></svg>
      <input type="image" src="${away}/input.png">
      <p style="background: url(${away}/style.png)">a</p><p style="background: ur\\6c (${away}/spelt.png)">b</p>
      <p style="background: image-set('${away}/set.png' 1x)">c</p><p style="color: rgb(255, 0, 0); font-family: 'A B'">d</p>
      <p style="background: image-set('#' 0.1x, '${away}/second.png' 1x)">e</p>`;
    const of = /other\.example|\/image\//, now = async () => { await sleep(700); return asksFor(of); };
    for (const perm of ['append', 'public', 'private']) {
      const board = await newBoard(perm);
      const id = await post(board, { text: file('page.html', page) });
      await post(board, markdown);
      await asksFor(of);
      const p = await open(board), report = card(p, 'a report'), at = card(p, 'page.html');
      await until('the posts', () => cards(p), 2);
      if (perm === 'private') {            // what its owner posts shows as it always did
        const all = ['badge', 'bare', 'chart', 'img', 'input', 'mask', 'poster', 'raw', 'second', 'set', 'source', 'spelt',
          'srcset', 'style', 'svg', 'table'];
        same('asked for', [...new Set(await now())].filter((one) => !/\.(mp4|wav|webm)$/.test(one)),
          [ours, ...all.map((name) => `${away}/${name}.png`), long].sort());
        // Opened to strangers while the page is: what comes from then on is a link, and what is there stays.
        await call(board, '/settings', { perm: 'public' });
        await p.locator('.perm-badge', { hasText: 'public' }).waitFor();
        await post(board, `**another** ![a late one](${away}/late.png)`);
        await p.getByRole('link', { name: 'a late one' }).waitFor();
        same('asked for', await now(), []);
        same('the pictures that were there', await report.locator('img').count(), 7);
        continue;
      }
      same('asked for', await now(), []);
      const links = (card) => card.locator('.content-container a').evaluateAll((all) => all.map((a) => [a.textContent, a.href]));
      same('its links', await links(report), [['a chart', `${away}/chart.png`], [`${away}/bare.png`, `${away}/bare.png`],
        ['ours', HOME + ours], ['the build', `${away}/builds`], [shown, long], [`${away}/raw.png`, `${away}/raw.png`]]);
      same('it reads', await report.locator('.content-container').innerText(),
        `a report a chart ${away}/bare.png ours the build Picture ${shown} <img src="${away}/raw.png">`);
      await button(report, 'Copy').click();
      same('what Copy gives', /<img/.test((await clipboard(p)).html), false);
      await button(at, 'Show Rendered').click();
      await at.getByRole('heading', { name: 'A page' }).waitFor();
      same('asked for, once it is shown', await now(), []);
      same('its links', await links(at), [['a photo', `${away}/img.png`], ['a view', `${away}/unused.png`],
        [ours, HOME + ours], ...['film.mp4', 'tone.wav', 'other.webm'].map((name) => [`${away}/${name}`, `${away}/${name}`])]);
      same('its words', await Promise.all(['a wide one', 'no player'].map((words) => at.getByText(words).count())), [1, 1]);
      same('its own colours', [await at.locator('rect').getAttribute('fill'), await at.getByText('d', { exact: true })
        .evaluate((el) => getComputedStyle(el).color)], ['red', 'rgb(255, 0, 0)']);
      same('its own gradient', await at.locator('circle').first().getAttribute('fill'), `url(#user-content-${id}-g)`);
      await report.getByRole('link', { name: 'a chart' }).click();
      await until('a tap goes there', async () => p.url(), `${away}/chart.png`);
    }
  }, [DESK], EVERY);

  // A report that would act as the page: twice, as two posts made from one template.
  const QUOTED = '<img src="/x" onerror="alert(1)">';       // a script that runs where the post is not cleaned
  const REPORT = `<h1>Report</h1><style>body { display: none }</style>${QUOTED}
    <p><a href="#part">to the part</a>, <a href="#top">to the top</a></p>
    <form action="/delete_all" method="post"><input name="message" value="x"><button id="message">Continue</button></form>
    <label for="deleteAllBtn">press me</label> <label for="agree">agree</label><input type="checkbox" id="agree">
    <button popover id="modal">open</button><button command="show-modal" commandfor="modal">ask</button>
    <span id="messages"></span><b id="deleteAllBtn">no button</b>
    <svg width="40" height="20"><defs><linearGradient id="shade"><stop stop-color="rgb(0,128,0)"/></linearGradient></defs>
    <rect width="40" height="20" fill="url(#shade)"/></svg>
    ${'<p>text</p>'.repeat(60)}<h2 id="part">The part</h2>
    <div style="position:fixed;inset:-2000px;background:red;z-index:99999">over everything</div>
    <div style="position:absolute;bottom:-60px;left:0;width:900px;height:80px;background:red">over the buttons</div>`;
  step('A post keeps to its card: it presses, covers, names and restyles nothing of the page or of its twin', async () => {
    const board = await newBoard();
    await post(board, `**quoted** ${QUOTED}`);      // Markdown, as an agent's report that quotes a page holds it
    const first = await post(board, REPORT), second = await post(board, REPORT);      // the two on the screen, on top
    const p = await open(board), sent = [];
    p.on('request', (r) => { if (r.method() === 'POST') sent.push(r.url()); });
    const twins = [second, first].map((id) => p.locator(`#message-${id}`));
    await p.getByRole('heading', { name: 'Report' }).first().waitFor();
    await until('the quoted picture is tried', () => card(p, 'quoted').locator('img').evaluate((i) => i.complete));
    for (const twin of twins) {
      // Each is clicked as it is, whatever the report draws over it, once its card is on the screen, as a person has it.
      await twin.getByRole('heading', { name: 'Report' }).scrollIntoViewIfNeeded();
      await twin.getByText('press me').evaluate((el) => el.click());
      await twin.getByText('agree', { exact: true }).evaluate((el) => el.click());
      same('its box is ticked', await twin.locator('[type=checkbox]').isChecked(), true);
      await twin.getByText('Continue').evaluate((el) => el.click());
      same('what of it would open above the page', await twin.locator('[popover], [command]').count(), 0);
      await twin.getByRole('link', { name: 'to the part' }).evaluate((el) => el.click());
      await until('its part is on the screen', () => onScreen(twin.getByRole('heading', { name: 'The part' })));
      const shade = await twin.locator('rect').evaluate((el) => el.getAttribute('fill').match(/#(.+?)"?\)/)[1]);
      same('its drawing has its colour', await twin.locator(`[id="${shade}"]`).count(), 1);
      same('its forms', await twin.locator('form').count(), 0);
    }
    await twins[0].getByRole('link', { name: 'to the top' }).evaluate((el) => el.click());
    await until('the page is at its top', () => p.evaluate(() => scrollY), 0);
    same('sent', sent, []);
    same('asked', asked, []);
    await send(p, 'the page works');
    await card(p, 'the page works').waitFor();
    await button(twins[0], 'Delete').click();
    await until('the posts', () => cards(p), 3);
    await button(p, 'Delete all').click();
    await until('the board', () => posts(board), []);
  });

  step('A board that changes leaves alone what did not: a sound that plays, a selection', async () => {
    const board = await newBoard();
    const sound = await post(board, { file: await book('wav', { seconds: 60 }, 'tone.wav') });
    await post(board, 'words to select');
    await post(board, `<audio controls src="${board.path}/file/${sound}"></audio>`);
    await post(board, 'to be deleted');
    const p = await open(board), audio = p.locator('audio');
    await audio.waitFor();
    await p.locator('h2').click();
    await audio.evaluate((el) => el.play());
    await card(p, 'words to select').locator('pre').selectText();
    await post(board, 'a new one');
    await card(p, 'a new one').waitFor();
    await button(card(p, 'to be deleted'), 'Delete').evaluate((el) => el.click());
    await until('the posts', () => cards(p), 4);
    await call(board, '/settings', { perm: 'read' });
    await says(p, 'read-only');
    const at = await audio.evaluate((el) => el.currentTime);
    await until('the sound plays on', () => audio.evaluate((el, at) => !el.paused && el.currentTime > at, at));
    same('the selection', await p.evaluate(() => getSelection().toString().trim()), 'words to select');
  });

  step('A long board shows its newest posts before the whole list is asked for, then all, in order', async () => {
    const board = await newBoard('read'), texts = [...Array(60).keys()].map((i) => `post ${i} of many`);
    for (const text of texts) await post(board, text);
    const drawn = (p) => p.locator('.message pre').allTextContents(), all = [...texts].reverse();
    // Each answer held back until it is let go.
    const lists = [];
    let asked, release, come;
    const coming = new Promise((resolve) => { come = resolve; });
    const p = await open(board, { ready: '#messages', before: async (p) => {
      p.on('request', (r) => { const { pathname, search } = new URL(r.url()); if (pathname.endsWith('/messages')) lists.push(search); });
      [asked, release] = await held(p, /limit=/);
      await p.route(/\/messages$/, async (r) => { await coming; await r.continue(); });
    } });
    await asked;
    await sleep(500);
    same('the lists asked for', lists, ['?limit=12']);
    release();
    await until('the posts', () => drawn(p), all.slice(0, 12));
    come();
    await until('the posts', () => drawn(p), all);
    same('the lists asked for', lists, ['?limit=12', '']);
    await p.close();
    let tries = 0;
    const q = await open(board, { before: (p) => p.route(/\/messages$/, (r) => (tries++ ? r.continue() : r.abort())) });
    await until('the posts after a failure', () => cards(q), 60);
  });

  step('On a long board a new post shows before the whole list, asked for after the newest, has come; a deleted one goes with that', async () => {
    const board = await newBoard('read'), texts = [...Array(14).keys()].map((i) => `post ${i} of many`), ids = [];
    for (const text of texts) ids.push(await post(board, text));
    const p = await open(board), drawn = () => p.locator('.message pre').allTextContents();
    await until('the posts', drawn, [...texts].reverse());
    // Every card that comes or goes from now on.
    await p.locator('#messages').evaluate((list) => {
      window.moves = [];
      const note = (sign, cards) => cards.forEach((el) => window.moves.push(sign + el.querySelector('pre').textContent));
      new MutationObserver((all) => all.forEach((one) => { note('-', one.removedNodes); note('+', one.addedNodes); }))
        .observe(list, { childList: true });
    });
    // The whole list is held back until `go`.
    let go;
    const goes = new Promise((resolve) => { go = resolve; });
    await p.route(/\/messages$/, async (r) => { await goes; await r.continue(); });
    await post(board, 'a new one');
    await card(p, 'a new one').waitFor({ timeout: SOON });
    same('the posts', await drawn(), ['a new one', ...[...texts].reverse()]);
    await call(board, `/delete/${ids[1]}`, {});
    go();
    const left = ['a new one', ...texts.filter((text) => text !== texts[1]).reverse()];
    await until('the posts', drawn, left);
    same('what came and went', await p.evaluate(() => window.moves), ['+a new one', `-${texts[1]}`]);
    // While the newest are held back no whole list is asked for.
    const lists = [];
    p.on('request', (r) => { const { pathname, search } = new URL(r.url()); if (pathname.endsWith('/messages')) lists.push(search); });
    const [asked, release] = await held(p, /limit=/);
    await post(board, 'one more');
    await asked;
    await sleep(500);
    same('the lists asked for', lists, ['?limit=12']);
    release();
    await until('the lists asked for', () => lists, ['?limit=12', '']);
    await until('the posts', drawn, ['one more', ...left]);
    // Newest that never come hold the whole list no longer than a poll waits, and nothing is said of them.
    await p.route(/limit=/, () => {});
    // 9 s at worst (the page's next poll, 5 s away, then the newest's deadline, 4 s), too near the context's 10: twice that.
    const whole = p.waitForRequest(/\/messages$/, { timeout: 20000 });
    const [, come] = await held(p, /\/messages$/);
    await post(board, 'the last');
    await whole;
    same('the dot', await dotSays(p), 'live');
    come();
    await card(p, 'the last').waitFor();
  });

  step('The newest posts asked for before a login in another tab do not log the page out when they come after it', async () => {
    const board = await newBoard('read', { owner: false });
    for (let i = 0; i < 13; i++) await post(board, `post ${i}`);
    const p = await open(board), other = await open(board);
    await until('the posts', () => cards(p), 13);
    await button(other, 'Log in').click();
    await other.keyboard.type(await code(board.secret));
    const [asked, release] = await held(p, /limit=/);      // as the board is before the login
    await post(board, 'a new one');
    await asked;
    await other.keyboard.press('Enter');
    await button(p, 'Settings').waitFor();          // the login opens this tab too
    await p.route(/\/messages$/, () => {});          // and no whole list puts right what comes next
    const came = p.waitForResponse(/limit=/);        // none, and the step fails, when the page has given up on it
    release();
    await came;
    await sleep(500);
    same('it is still logged in', await button(p, 'Settings').count(), 1);
  });

  step('A new post shows while a long board is still being drawn, and the rest of the board comes under it', async () => {
    const board = await newBoard('read'), long = '- **item** with `code` and [a link](https://example.com/x)\n'.repeat(500);
    for (let i = 0; i < 40; i++) await post(board, `post ${i}\n\n${long}`);
    // A slow device: a frame every 200 ms.
    const slow = () => { const next = requestAnimationFrame; window.requestAnimationFrame = (f) => next(() => setTimeout(f, 200)); };
    const p = await open(board, { before: (p) => p.addInitScript(slow) });
    await until('more than its first cards', async () => await cards(p) > 12);
    await p.route(/\/messages$/, () => {});        // the whole list does not come again
    await post(board, 'on top');
    await card(p, 'on top').waitFor({ timeout: SOON });
    await until('the posts', () => cards(p), 41);
  });

  step('A post that can\'t be rendered shows its source, and the rest of the board shows', async () => {
    const board = await newBoard();
    for (const text of ['plain words', '**bold** words', '<h2>a page</h2>']) await post(board, text);
    const lost = [['markdown-it', ['**bold** words']], ['render', ['**bold** words', '<h2>a page</h2>']]];
    for (const [library, plain] of lost) {
      const p = await context.newPage();
      await p.route(new RegExp(`js/(vendor/)?${library}`), (r) => r.abort());
      await p.goto(HOME + board.path);
      await until('the posts', () => cards(p), 3);
      same('the sources', (await p.locator('.message pre').allTextContents()).sort(), [...plain, 'plain words'].sort());
      await send(p, `without ${library}`);
      await card(p, `without ${library}`).waitFor();
      await call(board, `/delete/${(await call(board, '/messages')).messages[0].id}`, {});
      await p.close();
    }
  });

  step('What does not fit in a right-to-left list can be scrolled to', async () => {
    const board = await newBoard();
    await post(board, `**א**\n\n${[...Array(14).keys()].map((i) => `${'  '.repeat(i)}- רשימה ${i}.`).join('\n')}`);
    const p = await open(board), deepest = p.getByText('רשימה 13.');
    await deepest.waitFor();
    same('it starts on the screen', (await deepest.boundingBox()).x > 0, false);
    await p.locator('.markdown-body > ul').hover({ position: { x: 20, y: 20 } });
    await p.mouse.wheel(-600, 0);
    await until('it is on the screen', async () => (await deepest.boundingBox()).x > 0);
  }, [PHONE]);

  step('Hebrew and Arabic start on the right, code in them reads from the left, and long mixed text holds no page', async () => {
    const board = await newBoard();
    await post(board, 'שלום עולם!');
    await post(board, `**שלום** \`--force\` עולם\n\n- הרץ:\n\n  \`\`\`\n  rm -rf ./build/\n  \`\`\``);
    await post(board, '**an English post**');
    await post(board, 'مرحبا بالعالم!');
    await post(board, '1\u0800'.repeat(4000));
    await post(board, `**x** ${'1\u0800'.repeat(4000)}`);
    const from = Date.now(), p = await open(board);
    await until('the posts', () => cards(p), 6);
    // Whether a text's first letter is drawn to the left of its last one.
    const reads = (at, text) => at.evaluate((el, text) => {
      const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      while (walk.nextNode()) {
        const node = walk.currentNode, from = node.data.indexOf(text);
        if (from < 0) continue;
        const place = (i) => {
          const range = document.createRange();
          range.setStart(node, i);
          range.setEnd(node, i + 1);
          return range.getBoundingClientRect();
        };
        const box = node.parentElement.closest('pre, p, li').getBoundingClientRect();
        const one = place(from), last = place(from + text.length - 1);
        const side = (left) => (left ? 'left' : 'right');
        return [`from the ${side(one.x < last.x)}`, `on the ${side(one.x + one.right < box.x + box.right)}`];
      }
    }, text);
    same('the plain post', await reads(card(p, 'שלום עולם!'), 'שלום'), ['from the right', 'on the right']);
    same('its mark', await reads(card(p, 'שלום עולם!'), 'שלום עולם!'), ['from the right', 'on the right']);
    same('an Arabic one', await reads(card(p, 'مرحبا'), 'مرحبا بالعالم!'), ['from the right', 'on the right']);
    const mixed = card(p, '--force');
    same('the Markdown post', await reads(mixed, 'שלום'), ['from the right', 'on the right']);
    same('an option in it', (await reads(mixed, '--force'))[0], 'from the left');
    same('a command in it', await reads(mixed, 'rm -rf ./build/'), ['from the left', 'on the left']);
    same('the English post', await reads(card(p, 'an English'), 'an English'), ['from the left', 'on the left']);
    same('it is all there soon', Date.now() - from < LONG_WAIT, true);   // broken at their words alone, the long two hold WebKit
  });

  step('A drawing, a picture no browser draws and a film none plays each have their file to save', async () => {
    const board = await newBoard();
    const drawing = file('drawing.svg', '<svg xmlns="http://www.w3.org/2000/svg" width="30" height="20"></svg>');
    const broken = { name: 'camera.png', buffer: PNG.subarray(0, 40) };
    for (const what of [{ file: drawing }, { image: broken }, { video: FILM }]) await post(board, what);
    const p = await open(board);
    await until('the drawing', () => card(p, 'drawing.svg').locator('img').evaluate((i) => i.naturalWidth), 30);
    for (const { name } of [drawing, broken, FILM]) {
      const saved = await brings('download', p, () => card(p, name).getByRole('link', { name }).click());
      same('saved as', saved.suggestedFilename(), name);
    }
    same('a broken picture is left', await card(p, 'camera.png').locator('img').count(), 0);
  });

  step('A picture too large for the page is not fetched by it: it shows as a file, and Open shows it', async () => {
    const board = await newBoard('public', { owner: false }), p = await open(board), most = 1024 * 1024;     // the check's server's
    let fetched = 0;
    p.on('request', (r) => { fetched += r.url().includes('/file/'); });
    for (const [name, size] of [['at-most.png', most], ['over.png', most + 1]]) {
      await p.getByLabel('Images').setInputFiles({ ...picture(name), buffer: Buffer.concat([PNG, Buffer.alloc(size - PNG.length)]) });
      await button(p, 'Send message').click();
      await card(p, name).waitFor();
      await again();
    }
    await until('the one', () => p.getByRole('img', { name: 'at-most.png' }).evaluate((i) => i.naturalWidth), 40);
    same('the other', [await card(p, 'over.png').locator('img').count(), fetched], [0, 0]);
    const tab = await brings('popup', p, () => card(p, 'over.png').getByRole('link', { name: 'Open' }).click());
    await until('it opened', () => tab.locator('img').evaluate((i) => i.naturalWidth), 40);
    const saved = await brings('download', p, () => card(p, 'over.png').getByRole('link', { name: 'over.png' }).click());
    same('saved as', saved.suggestedFilename(), 'over.png');
  });

  step('A card says when it was posted, in the visitor\'s own words and time zone', async () => {
    const board = await newBoard();
    await post(board, 'now');
    const p = await open(board), { timestamp } = (await call(board, '/messages')).messages[0];
    same('it says', await p.locator('.msg-time').textContent(), new Date(timestamp * 1000).toLocaleString('de-DE',
      { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Tokyo' }));
  }, [DESK], TWO, { locale: 'de-DE', timezoneId: 'Asia/Tokyo' });

  // --- A plugin's buttons
  step('One tap on an option posts one answer, also when a second tap lands on another option', async () => {
    const board = await newBoard('append', { owner: false });
    const id = await post(board, 'Ship it?\n\n```options\nYes\nNo\nLater\n```');
    const p = await open(board), answers = () => posts(board).then((all) => all.slice(0, -1));
    await tap(button(p, 'Yes'));
    await sleep(100);
    await tap(p.getByText('No', { exact: true }).last());
    await says(p, 'Sent');
    await card(p, `re ${id}: Yes`).waitFor();
    same('the answers', await answers(), [`re ${id}: Yes`]);
    await button(p, 'Later').click();
    await card(p, `re ${id}: Later`).waitFor();
    // Until the answer has come, however late, the card stays where it is, though a new list was on its way at the tap: a
    // post above it would move another button under the second tap.
    let arrive, coming;
    const slow = await stand(p, /\/p\/options\//, (r) => { arrive = () => r.continue(); });
    const list = await stand(p, /\/messages$/, async (r) => { coming = true; await sleep(600); await r.continue(); });
    await post(board, 'meanwhile');
    await until('the list is on its way', () => coming);
    await button(p, 'No').click();
    const at = await p.getByText('No', { exact: true }).last().boundingBox();
    await post(board, 'and then');
    await sleep(1500);
    same('the buttons moved', await p.getByText('No', { exact: true }).last().boundingBox(), at);
    arrive();
    await card(p, `re ${id}: No`).waitFor();
    await card(p, 'and then').waitFor();
    await slow();
    await list();
    for (const [status, words] of [[400, 'Action failed'], [502, 'No answer. It may have arrived'],
      [401, 'Enter the current code']]) {
      const refused = await stand(p, /\/p\/options\//, (r) => r.fulfill({ status }));
      await Promise.all([says(p, words), button(p, 'Later').click()]);     // looked for from before the tap: it goes after 3 s
      await refused();
      await until('the button takes a tap again', () => button(p, 'Later').isEnabled());
    }
    // One whose answer never comes is given up after a while: its button takes a tap again, and the page says so.
    const q = await open(board, { before: (p) => p.clock.install() });
    await stand(q, /\/p\/options\//, () => {});
    await button(q, 'Later').click();
    await Promise.all([says(q, 'No answer. It may have arrived'), q.clock.runFor(31000)]);
    await until('the button takes a tap again', () => button(q, 'Later').isEnabled());
  });

  step('Open shows a report as it was designed, in a tab of its own with no hold on the page', async () => {
    const board = await newBoard();
    await post(board, { file: file('report.html', '<style>h1 { color: rgb(1, 2, 3) }</style><h1>Q3</h1>') });
    const p = await open(board);
    const tab = await brings('popup', p, () => card(p, 'report.html').getByRole('link', { name: 'Open' }).click());
    same('its colour', await tab.locator('h1').evaluate((el) => getComputedStyle(el).color), 'rgb(1, 2, 3)');
    same('its opener', await tab.evaluate(() => opener), null);
  });

  step('A page a stranger sent is saved at its address, not shown; a picture, a sound and a text are shown there', async () => {
    for (const perm of ['private', 'public']) {
      const board = await newBoard(perm), p = await open(board);
      const address = async (what) => `${HOME}${board.path}/file/${await post(board, { file: what })}`;
      const page = await address(file('page.html', '<h1>A page</h1>')), q = await context.newPage();
      if (perm === 'private') {
        await q.goto(page);
        await q.getByRole('heading', { name: 'A page' }).waitFor();
      } else {
        const saved = await brings('download', q, () => q.goto(page).catch(() => {}));       // which says that it went to no page
        same('saved as', saved.suggestedFilename(), 'page.html');
        const source = await brings('popup', p, () => card(p, 'page.html').getByRole('link', { name: 'Open' }).click());
        await says(source, '<h1>A page</h1>');
      }
      await q.goto(await address(picture()));
      await until('the picture', () => q.locator('img').evaluate((i) => i.naturalWidth), 40);
      await q.goto(await address(await book('wav', { seconds: 1 }, 'tone.wav')));
      await until('the sound', () => q.evaluate(() => document.querySelector('video, audio')?.duration), 1);
      await q.goto(await address(file('notes.txt', '<h1>as it is</h1>')));
      await says(q, '<h1>as it is</h1>');
    }
  });

  // --- A board
  step('A board shows what others post by itself, one after the other, at once', async () => {
    const board = await newBoard('read', { owner: false });
    await post(board, 'the first');
    const p = await open(board);
    await card(p, 'the first').waitFor();
    for (const text of ['the second', 'the third']) {
      await post(board, text);
      await card(p, text).waitFor({ timeout: SOON });
      await until('the dot beats', () => dot(p).evaluate((el) => el.getAnimations({ subtree: true }).length), 1, 900);
    }
    same('in order', await p.locator('.message pre').allTextContents(), ['the third', 'the second', 'the first']);
    await call(board, `/delete/${(await call(board, '/messages')).messages[0].id}`, {});
    await until('the posts', () => cards(p), 2);
    same('what a reader of the board is offered: the box, Delete on a card, Delete all', [await box(p).isVisible(),
      await button(card(p, 'the first'), 'Delete').isVisible(), await button(p, 'Delete all').isVisible()],
    [false, false, false]);
  });

  step('Posts go on coming where a poll that waits is cut on its way, and after the server\'s clock was set back', async () => {
    const board = await newBoard('read', { owner: false });
    const cut = async (r) => { await sleep(4500); await r.fulfill({ status: 504 }).catch(() => {}); };
    const p = await open(board, { before: (p) => p.route(/last-update\?wait/, cut) });
    for (const end = Date.now() + 5500; Date.now() < end; await sleep(100)) same('the dot', await dotSays(p), 'live');
    await post(board, 'after the cut');
    await card(p, 'after the cut').waitFor();
    await p.unroute(/last-update\?wait/);
    await stand(p, /last-update$/, (r) => r.fulfill({ json: { last_update: 1 } }));
    await post(board, 'after the step back');
    await card(p, 'after the step back').waitFor();
  });

  step('A page that slept shows at once what came meanwhile', async () => {
    const board = await newBoard('read', { owner: false });
    // The page's first held poll is out before the connection fails: it goes after the whole list, which the dot, live
    // from the newest posts alone, does not wait for.
    let holds;
    const p = await open(board, { before: (p) => { holds = p.waitForRequest(/last-update\?wait/); } });
    await holds;
    await stand(p, /last-update\?wait/, () => {});            // the connection died without a word
    await post(board, 'the last one it saw');
    await card(p, 'the last one it saw').waitFor();
    await sleep(300);
    await post(board, 'while it slept');
    await sleep(1000);
    await p.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await card(p, 'while it slept').waitFor({ timeout: SOON });
  });

  step('The dot says when the server can\'t be reached or doesn\'t answer, and goes live again with what was missed', async () => {
    const board = await newBoard('read', { owner: false }), p = await open(board);
    await dot(p).getByText('live').waitFor();
    await context.setOffline(true);
    await dot(p).getByText('offline').waitFor();
    await post(board, 'missed');
    await context.setOffline(false);
    await card(p, 'missed').waitFor();
    await dot(p).getByText('live').waitFor();
    // A proxy that answers for a server that is down, met by the poll that the page makes when it hears it is online.
    await stand(p, /last-update/, (r) => r.fulfill({ status: 502 }));
    await p.evaluate(() => window.dispatchEvent(new Event('online')));
    await dot(p).getByText('offline').waitFor();
    await p.close();
    const q = await context.newPage();
    await q.clock.install();
    await q.goto(HOME + board.path);
    await card(q, 'missed').waitFor();
    const answers = await stand(q, /last-update/, () => {});
    await q.clock.runFor(45000);
    await dot(q).getByText('offline').waitFor();
    await answers();
    await q.clock.runFor(10000);
    await dot(q).getByText('live').waitFor();
  });

  step('A board that is left open keeps its login: the page asks for itself once a day', async () => {
    const board = await newBoard(), p = await context.newPage();
    await p.clock.install();
    await p.goto(HOME + board.path);
    await p.locator(LIVE).waitFor({ state: 'attached' });
    let asks = 0;
    p.on('request', (r) => { asks += r.url() === HOME + board.path; });
    await p.clock.fastForward(24 * 60 * 60 * 1000 + 1000);
    await until('it asks for itself', () => asks, 1);
  });

  step('A new board is set up by name with an authenticator\'s code, which can be typed at once', async () => {
    const p = await open('/'), name = `Check ${run} ${++count}`, path = `/b/${name.toLowerCase().replaceAll(' ', '-')}`;
    await p.getByLabel('Private board name').fill(name);
    await p.keyboard.press('Enter');
    await says(p, 'Create board');
    await until('the QR code', () => p.getByRole('img', { name: 'TOTP QR code' }).evaluate((i) => i.naturalWidth > 100));
    const secret = await p.locator('#secretText').textContent();
    await p.keyboard.type('000000');
    await p.keyboard.press('Enter');
    await p.getByRole('alert').getByText(/code/i).waitFor();
    await button(p, 'Copy').last().click();
    same('the secret copied', (await clipboard(p)).text, secret);
    await p.getByLabel('Authenticator code').fill(await code(secret));
    await button(p, 'Create & enter').click();
    await p.waitForURL(`**${path}`);
    await button(p, 'Settings').waitFor();
    await send(p, 'the first post');
    await card(p, 'the first post').waitFor();
    made.push({ path, secret });
    // Its name again, from the public board, logged out: the code opens it.
    await button(p, 'Log out').click();
    await says(p, 'This board is private.');
    const other = await open('/');
    await other.getByLabel('Private board name').fill(name);
    await button(other, 'Open board').click();
    await says(other, 'Enter the current code');
    await giveCode(other, { secret });
    await other.waitForURL(`**${path}`);
    await card(other, 'the first post').waitFor();
    await card(p, 'the first post').waitFor();          // the login opens the other tab of the board too
    await openSettings(p);
    await button(p, 'Delete board').click();
    await p.waitForURL(HOME + '/');
    same('asked', asked.length, 1);
    await until('the other tab', () => dotSays(other), 'no board');
    await openSettings(other);
    await button(other, 'Delete board').click();        // gone already, as after an answer that was lost
    await other.waitForURL(HOME + '/');
    // The name of a board that anyone may read opens it.
    const known = await newBoard('public', { owner: false });
    await other.getByLabel('Private board name').fill(known.path.slice(3));
    await other.keyboard.press('Enter');
    await other.waitForURL(`**${known.path}`);
  });

  // --- The boards this browser has opened
  const showBoards = (p) => button(p, 'Boards you have opened').click();
  const slugOf = (board) => board.path.slice(3);
  // What the open list says, a line for each board: its name, and why it is struck out.
  const listed = (p) => p.locator('.opened-boards li').evaluateAll((all) => all.map((line) =>
    [...line.children].map((part) => part.textContent).filter((text) => text !== '×').join(': ')));
  const places = (p) => p.locator('.opened-boards li').evaluateAll((all) => all.map((line) => line.getBoundingClientRect().top));
  // What it says when it is opened anew.
  const listedNow = async (p) => { await p.keyboard.press('Escape'); await showBoards(p); return listed(p); };
  const removes = (board) => call(board, '/delete_board', {});
  // A tap on the name in a struck line, which leads nowhere.
  const tapDead = async (p, line) => {
    const url = p.url();
    await tap(p.locator('.opened-boards li').nth(line).locator('b'));
    await sleep(500);
    same('the page after a tap on a struck line', [p.url(), await p.getByRole('dialog').isVisible()], [url, true]);
  };

  step('A board once opened is in the list on every page, the last opened first; a tap goes there, and Back shows no list', async () => {
    const [one, two, three] = [await newBoard(), await newBoard('read', { owner: false }), await newBoard('private', { owner: false })];
    const p = await open('/');
    await showBoards(p);
    await says(p, 'Boards you open show up here.');
    await says(p, 'This list is kept in this browser only.');
    await button(p, 'Close').click();
    for (const { path } of [one, two, three]) {
      await p.goto(HOME + path);
      await p.locator(LIVE).waitFor({ state: 'attached' });
    }
    // A name that was never set up is no board, and stays out.
    await p.goto(HOME + unused());
    await until('the dot', () => dotSays(p), 'no board');
    await p.goto(HOME + one.path.toUpperCase().replace('/B/', '/b/'));
    await p.locator(LIVE).waitFor({ state: 'attached' });
    // A locked board is in it too, and the one that is shown is no link: a tap would lose what is typed.
    await box(p).fill('half typed');
    await showBoards(p);
    same('the list', await listed(p), [`${slugOf(one)} (this board)`, slugOf(three), slugOf(two)]);
    same('its links', await p.locator('.opened-boards a').allTextContents(), [slugOf(three), slugOf(two)]);
    await tap(p.locator('.opened-boards li').first().locator('span'));
    same('the text box', await box(p).inputValue(), 'half typed');
    await p.goto(HOME);
    await showBoards(p);
    const link = p.getByRole('link', { name: slugOf(two) });
    // A tab of its own leaves the list open here.
    const tab = await brings('page', context, () => link.click({ modifiers: ['ControlOrMeta'] }));
    await tab.waitForURL(`**${two.path}`);
    await tab.close();
    same('the list is open', await link.isVisible(), true);
    // A browser keeps the page as it was left and shows that at Back; the driver's loads it anew, so it is looked at as it
    // is left.
    await p.evaluate(() => addEventListener('pagehide', () =>
      sessionStorage.setItem('left', document.querySelector('[role=dialog]').checkVisibility() ? 'with the list' : 'without')));
    await tap(link);
    await p.waitForURL(`**${two.path}`);
    same('the page was left', await p.evaluate(() => sessionStorage.getItem('left')), 'without');
    await p.goto(HOME);
    same('the list', await listedNow(p), [slugOf(two), slugOf(one), slugOf(three)]);
  }, BOTH, EVERY);

  step('× takes one board off the list, also at a double tap and with another tab open; Enter twice on the button goes to the last one', async () => {
    const boards = [await newBoard(), await newBoard(), await newBoard()], names = boards.map(slugOf).reverse();
    const p = await open(boards[0]);
    // The only board there is, and the one that is shown: Enter twice opens the list and closes it.
    await button(p, 'Boards you have opened').focus();
    await p.keyboard.press('Enter');
    await says(p, '(this board)');
    await p.keyboard.press('Enter');
    same('the list is open', await p.getByRole('dialog').isVisible(), false);
    const home = await open('/');
    await showBoards(home);
    for (const board of boards.slice(1)) await (await open(board)).close();
    const other = await open('/');
    await showBoards(other);
    const forget = button(other, `Forget ${names[1]}`), at = await forget.boundingBox();
    for (let i = 0; i < 2; i++) await other.mouse.click(at.x + at.width / 2, at.y + at.height / 2);
    await until('the list', () => listed(other), [names[0], `${names[1]}: forgotten`, names[2]]);
    await tapDead(other, 1);
    // This tab's list is from before the two others were opened.
    await button(home, `Forget ${names[2]}`).click();
    same('the list', await listedNow(home), [names[0]]);
    // By the keyboard one goes on from where the × was, and a second Enter forgets no other.
    for (const board of boards.slice(1)) await (await open(board)).close();
    await other.reload();
    await showBoards(other);
    await button(other, `Forget ${names[0]}`).focus();
    await other.keyboard.press('Enter');
    await other.keyboard.press('Enter');
    same('the list', await listed(other), [`${names[0]}: forgotten`, names[1]]);
    await other.keyboard.press('Tab');
    same('what has the focus', await other.evaluate(() => document.activeElement.textContent), names[1]);
    for (const board of boards.slice(1)) await (await open(board)).close();
    await other.reload();
    await button(other, 'Boards you have opened').focus();
    await other.keyboard.press('Enter');
    await other.getByRole('dialog').waitFor();
    await other.keyboard.press('Enter');
    await other.waitForURL(`**${boards[2].path}`);
  });

  step('A board that is gone is struck out in the list and then off it; nothing but the board\'s own server says so', async () => {
    const boards = [await newBoard(), await newBoard(), await newBoard()], names = boards.map(slugOf).reverse(), p = await open('/');
    for (const board of boards) await (await open(board)).close();
    await removes(boards[1]);
    // A proxy in front of a server that is down answers with a page of its own, or anything else.
    const answers = [(r) => r.abort(), (r) => r.fulfill({ status: 404, body: '<h1>Not Found</h1>' }),
      (r) => r.fulfill({ status: 404, json: { exists: false } }), (r) => r.fulfill({ status: 200, json: null })];
    for (const answer of answers) {
      let asked = 0;
      const back = await stand(p, /\/access$/, async (r) => { await answer(r); asked++; });
      same('the list', await listedNow(p), names);
      await until('the boards asked for', () => asked, 3);
      await sleep(200);
      same('the list after another\'s answer', await listed(p), names);
      await back();
    }
    const [asked, go] = await held(p, /\/access$/);
    await listedNow(p);
    await asked;
    const before = await places(p);
    go();
    await until('the list', () => listed(p), [names[0], `${names[1]}: removed`, names[2]]);
    same('the places of its lines', await places(p), before);
    await tapDead(p, 1);
    await p.unroute(/\/access$/);
    same('the list', await listedNow(p), [names[0], names[2]]);
  });

  step('A long list and a long name fit in the dialog, and a line says the name of a board\'s address', async (width) => {
    // What a board calls itself is its maker's, and may read like another's.
    const marked = await newBoard('private', { display: '<b>x</b>' }), p = await open(marked);
    const long = ['w'.repeat(64), ...[20, 24, 28, 32, 36, 40].map((length) => 'made-up-'.repeat(9).slice(0, length) + 'x')];
    await p.evaluate((names) => names.forEach((name, i) => localStorage.setItem('wpaste-opened:' + name, 99 - i)),
      [...long, ...[...Array(20).keys()].map((i) => `made-up-${run}-${i}`)]);
    await p.goto(HOME);
    // None of these was ever set up, so each would be struck out: held back.
    const back = await stand(p, /\/access$/, (r) => r.abort());
    await showBoards(p);
    same('the list', (await listed(p)).slice(0, 2), ['b-x-b', 'w'.repeat(64)]);
    same('where it leads', await p.locator('.opened-boards a').first().getAttribute('href'), marked.path);
    same('the page is as wide as', await wide(p), width);
    same('the dialog scrolls sideways', await p.locator('.modal-card').evaluate((el) => el.scrollWidth > el.clientWidth), false);
    same('each × is on the screen', await p.locator('.opened-boards button').evaluateAll((all) =>
      all.filter((el) => { const { left, right, width } = el.getBoundingClientRect(); return left < 0 || right > innerWidth || width < 44; }).length), 0);
    const last = p.locator('.opened-boards li').last();
    await last.scrollIntoViewIfNeeded();
    same('the last line is on the screen', await onScreen(last), true);
    // However long a name is, forgetting it moves nothing.
    await p.locator('.modal-card').evaluate((el) => el.scrollTo(0, 0));
    const before = await places(p);
    for (const name of long) await button(p, `Forget ${name}`).evaluate((el) => el.click());
    same('the first lines', (await listed(p)).slice(1, 8), long.map((name) => `${name}: forgotten`));
    same('the places of its lines', await places(p), before);
    await back();
    // What names no board is none of the list's.
    await p.evaluate(() => {
      localStorage.clear();
      for (const name of ['', '../x', 'X', 'main', 'a b']) localStorage.setItem(`wpaste-opened:${name}`, '1');
      localStorage.setItem('wpaste-name', 'x');
    });
    same('the list', await listedNow(p), []);
  }, BOTH);

  step('Boards opened at the same moment are all in the list', async () => {
    const boards = [];
    for (let i = 0; i < 8; i++) boards.push(await newBoard());
    const p = await open('/');
    await Promise.all(boards.map((board) => open(board)));
    await showBoards(p);
    same('the list', (await listed(p)).sort(), boards.map(slugOf).sort());
  }, BOTH, EVERY);

  step('A double click on a line of the list goes to its board and presses nothing there or under it', async () => {
    // There anyone may delete: the browser keeps the login of the board made last alone.
    const [there, here] = [await newBoard('public'), await newBoard()], texts = [...Array(6).keys()].map((i) => `post ${i}`);
    for (const board of [there, here]) {
      for (const text of texts) await post(board, text);
    }
    await (await open(there)).close();
    const p = await open(here, { before: (p) => p.addInitScript(() =>
      addEventListener('click', () => { window.tappedAt = performance.now(); }, true)) });
    const middle = (b) => [b.x + b.width / 2, b.y + b.height / 2];
    const under = () => button(card(p, 'post 2'), 'Delete');
    // A card's Delete is brought to the height of a line, where it may stand by chance; and for good: cards drawn on
    // the way there move it, in WebKit.
    const brought = (y) => until('the Delete is at the line', async () => {
      const off = middle(await under().boundingBox())[1] - y;
      await p.evaluate((by) => scrollBy(0, by), off);
      await sleep(300);
      return Math.abs(middle(await under().boundingBox())[1] - y) < 2;
    });
    // This board's list open, a Delete under the line that leads to that one: where to click.
    const overLine = async () => {
      await p.goto(HOME + here.path);
      await until('the cards', () => cards(p), texts.length);
      await showBoards(p);
      const line = await p.getByRole('link', { name: slugOf(there) }).boundingBox();
      const x = middle(await under().boundingBox())[0], y = middle(line)[1];
      same('the Delete is within the line', x > line.x && x < line.x + line.width, true);
      await brought(y);
      return [x, y];
    };
    const arrived = () => until('the page', () => new URL(p.url()).pathname, there.path);

    // The next page takes a moment to come, as over a network: the second tap lands on the page being left, and may
    // count as a first one, so only the list over that page keeps it from the Delete.
    let at = await overLine();
    const slowly = async (r) => { await sleep(700); await r.continue().catch(() => {}); };
    const back = await stand(p, `**${there.path}`, slowly);
    for (let i = 0; i < 2; i++) await p.mouse.click(...at);
    // (waitForURL takes the first of two goings for failed, in Firefox.)
    await arrived();
    await p.locator(LIVE).waitFor({ state: 'attached' });
    same('the board that was left', await posts(here), [...texts].reverse());
    await back();

    // The next board is drawn before the second click, which finds a Delete there half a second on, as a second one.
    at = await overLine();
    await p.mouse.click(...at);
    await arrived();
    await until('the cards', () => cards(p), texts.length);
    await brought(at[1]);
    await sleep(500);
    same('under the pointer', await p.evaluate(([x, y]) => document.elementFromPoint(x, y).textContent, at), 'Delete');
    await p.mouse.down({ clickCount: 2 });
    await p.mouse.up({ clickCount: 2 });
    await sleep(500);
    same('the board it led to', await posts(there), [...texts].reverse());

    // A phone may count both taps of a double one as a first: right after a board is reached a tap presses nothing,
    // and a later one does. Tried again where the page took longer than that to come.
    await until('a tap within half a second of leaving', async () => {
      const before = await posts(there);
      await p.goto(HOME + here.path);
      await showBoards(p);
      await p.getByRole('link', { name: slugOf(there) }).click();
      await arrived();
      const first = button(p.locator('.message').first(), 'Delete');
      await first.waitFor();
      same('it is on the screen', await onScreen(first), true);
      await tap(first);
      const tapped = await p.evaluate(() => window.tappedAt);
      same('the tap landed', tapped > 0, true);
      if (tapped >= 500) return false;
      await sleep(500);
      same('the board it led to', await posts(there), before);
      await tap(first);
      await until('the posts left', async () => (await posts(there)).length, before.length - 1);
      return true;
    });
  }, BOTH, EVERY);

  step('Nor does its second tap log one out of the board it goes to; a later one does', async () => {
    const board = await newBoard();
    await (await open(board)).close();
    const p = await open('/');
    // Pressed in the page itself, and tried again where the page took longer than that to come.
    const tapped = () => p.evaluate(() => {
      const early = performance.now() < 450;
      if (early) document.getElementById('ctxLogout').dispatchEvent(new MouseEvent('click', { detail: 1, bubbles: true }));
      return early;
    });
    await until('a tap within half a second of leaving', async () => {
      await p.goto(HOME);
      await showBoards(p);
      await p.getByRole('link', { name: slugOf(board) }).click();
      await until('the page', () => new URL(p.url()).pathname, board.path);
      await p.locator(LIVE).waitFor({ state: 'attached' });     // the page's script has bound it
      return tapped();
    });
    await sleep(600);
    await p.reload();
    await button(p, 'Settings').waitFor();
    await sleep(600);
    await button(p, 'Log out').click();
    await says(p, 'This board is private.');
  }, BOTH);

  step('A board set up elsewhere while its page was open is in the list once one has logged in there', async () => {
    const path = unused(), p = await open(path, { ready: '[data-state=missing]' });
    const board = await newBoard('private', { owner: false, path });
    await says(p, 'This board is private.');
    await button(p, 'Enter code').click();
    await giveCode(p, board);
    await button(p, 'Settings').waitFor();
    await showBoards(p);
    same('the list', await listed(p), [`${slugOf(board)} (this board)`]);
  });

  step('A page that was locked as its board was removed leads to its setup, by its name and by a login', async () => {
    const board = await newBoard('private', { owner: false }), p = await open(board);
    await says(p, 'This board is private.');
    await removes(board);
    await p.getByLabel('Private board name').fill(slugOf(board));
    await p.keyboard.press('Enter');
    await says(p, `Create board “${slugOf(board)}”`);
    await button(p, 'Close').click();
    await button(p, 'Enter code').click();
    await giveCode(p, board);
    await says(p, `Create board “${slugOf(board)}”`);
  });

  step('The board field says whole what it is for at every width, on the main board, which has the most beside it', async () => {
    const p = await open('/');
    for (const width of [320, 360, 375, 390, 600, 899, 900, 1280]) {
      await p.setViewportSize({ width, height: 760 });
      same(`the page at ${width}`, await wide(p), width);
      same(`the hint's room at ${width}`, await p.getByLabel('Private board name').evaluate((el) => {
        const style = getComputedStyle(el), pen = document.createElement('canvas').getContext('2d');
        pen.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
        return pen.measureText(el.placeholder).width <= el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
      }), true);
    }
  });

  step('The page of a board that is gone leads to its setup, by Log in and by its name', async () => {
    const board = await newBoard(), p = await open(board);
    await removes(board);
    await until('the dot', () => dotSays(p), 'no board');
    const byName = async () => {
      await p.getByLabel('Private board name').fill(slugOf(board));
      await p.keyboard.press('Enter');
      await says(p, `Create board “${slugOf(board)}”`);
    };
    await byName();                     // on the page that was open as it went
    await p.goto(HOME + board.path);    // and by a bookmark
    await until('the dot', () => dotSays(p), 'no board');
    await byName();
    await button(p, 'Close').click();
    await button(p, 'Log in').click();
    await says(p, `Create board “${slugOf(board)}”`);
    const secret = await p.locator('#secretText').textContent();
    await p.keyboard.type(await code(secret));
    await p.keyboard.press('Enter');
    await button(p, 'Settings').waitFor();
    await send(p, 'a new board');
    await card(p, 'a new board').waitFor();
    made.push({ path: board.path, secret });
    same('the list', (await showBoards(p), await listed(p)), [`${slugOf(board)} (this board)`]);
  });

  step('What was typed on the page of a board that is gone is there once the board is set up from it', async () => {
    const board = await newBoard(), p = await open(board);
    await box(p).fill('half typed');
    await removes(board);
    await until('the dot', () => dotSays(p), 'no board');
    await p.getByLabel('Private board name').fill(slugOf(board));
    await p.keyboard.press('Enter');
    await says(p, `Create board “${slugOf(board)}”`);
    const secret = await p.locator('#secretText').textContent();
    await p.keyboard.type(await code(secret));
    await p.keyboard.press('Enter');
    await until('the dot', () => dotSays(p), 'live');
    made.push({ path: board.path, secret });
    same('a dialog is over the page', await p.getByRole('dialog').isVisible(), false);
    same('the text box', await box(p).inputValue(), 'half typed');
  });

  step('A login opens every tab of the board, though the list one asked for before it comes last', async () => {
    const board = await newBoard('read', { owner: false });
    for (let i = 0; i < 13; i++) await post(board, `post ${i}`);
    await post(board, 'Which?\n\n```options\nYes\n```');      // its button is for those who may post
    const p = await open(board), other = await open(board);
    await other.route(/\/messages/, async (r) => late(r, (await context.cookies()).length ? 0 : 1500));
    await p.route(/\/login$/, (r) => late(r, 400));      // the board has changed before the browser has the cookie
    await button(p, 'Log in').click();
    await giveCode(p, board);
    for (const tab of [p, other]) await button(tab, 'Settings').waitFor();
    await sleep(2000);
    for (const tab of [p, other]) {
      const has = [await button(tab, 'Settings').count(), await cards(tab), await button(tab, 'Delete').count(),
        await button(tab, 'Yes').count()];
      same('logged in, with its posts and the post\'s button', has, [1, 14, 14, 1]);
    }
  });

  step('After ten wrong codes the dialog takes the next codes one by one and lets the owner in', async () => {
    const board = await newBoard('private', { owner: false });
    const wrong = { method: 'POST', headers: NO_WAIT, body: new URLSearchParams({ code: '000000' }) };
    for (let i = 0; i < 10; i++) await fetch(`${SERVER}${board.path}/login`, wrong);
    const p = await open(board);
    await button(p, 'Enter code').click();
    const now = Date.now();       // three codes in a row, whatever the clock does while they are typed
    for (const steps of [-1, 0, 1]) {
      await giveCode(p, board, steps, now);
      if (steps < 1) await until('the field', () => p.getByLabel('Authenticator code').inputValue(), '');
    }
    await button(p, 'Settings').waitFor();
  });

  step('A board that is closed while it is open shows no post and asks for the code, until it is given', async () => {
    const board = await newBoard('public', { owner: false });
    await post(board, 'seen by all');
    const p = await open(board);
    await card(p, 'seen by all').waitFor();
    await call(board, '/settings', { perm: 'private' });
    await says(p, 'This board is private.');
    same('the posts', await cards(p), 0);
    same('what is left', [await box(p).isVisible(), await button(p, 'Delete all').isVisible()], [false, false]);
    same('it is called', await p.locator('.perm-badge').textContent(), 'private');
    await button(p, 'Enter code').click();
    await giveCode(p, board);
    await card(p, 'seen by all').waitFor();
    await post(board, 'one more');
    await card(p, 'one more').waitFor();
  });

  step('Settings are saved, and what would delete posts now asks first', async () => {
    const board = await newBoard('private'), p = await open(board);
    await post(board, 'old enough');
    await sleep(1100);
    const field = p.getByLabel('Auto-delete messages after'), readable = p.getByRole('radio', { name: /Read-only/ });
    await openSettings(p);
    await readable.check();
    await field.fill('7d');
    await button(p, 'Save').click();
    await says(p, 'Settings saved');
    await says(p, 'read-only');
    same('asked', asked, []);
    await p.reload();
    await openSettings(p);
    same('what it shows', [await readable.isChecked(), await field.inputValue()], [true, '7d']);
    same('a stranger', (await fetch(`${SERVER}${board.path}/messages`)).status, 200);
    await field.fill('soon');
    await button(p, 'Save').click();
    await p.getByRole('alert').getByText(/./).waitFor();
    const lost = await stand(p, /\/settings$/, (r) => r.abort());
    await button(p, 'Save').click();
    await p.getByRole('alert').getByText('No answer from the server. Try again.').waitFor();
    await lost();
    threw.length = 0;               // a request that got no answer ends what asked for it
    answer = false;
    await field.fill('1s');
    await button(p, 'Save').click();
    await until('asked', () => asked, ['This deletes 1 message now. Save?']);
    await sleep(500);            // a page that took Cancel for yes has sent its change by now
    same('the board', await posts(board), ['old enough']);
    answer = true;
    await button(p, 'Save').click();
    await until('the posts', () => cards(p), 0);
  });

  step('What the owner turns off in Settings goes from every open page by itself, and comes back when turned on', async () => {
    const board = await newBoard('read'), p = await open(board), other = await open(board);
    await post(board, 'Which?\n\n```options\nYes\n```');
    await post(board, { file: file('notes.txt', 'words') });
    const buttons = async (tab) => [await button(tab, 'Yes').count(), await tab.getByRole('link', { name: 'Open' }).count()];
    for (const tab of [p, other]) await until('the buttons', () => buttons(tab), [1, 1]);
    for (const [name, left] of [['Answer buttons', [0, 1]], [/^Open for/, [0, 0]]]) {
      await openSettings(p);
      await p.getByRole('checkbox', { name }).uncheck();
      await button(p, 'Save').click();
      await says(p, 'Settings saved');
      for (const tab of [p, other]) await until('the buttons', () => buttons(tab), left);
    }
    await p.reload();
    await openSettings(p);
    // Another owner turns one on while this dialog is open: what was not touched here is left as they set it.
    await call(board, '/settings', { on: 'options' });
    await p.getByRole('checkbox', { name: /^Open for/ }).check();
    await button(p, 'Save').click();
    for (const tab of [p, other]) await until('the buttons', () => buttons(tab), [1, 1]);
    await openSettings(p);
    same('what it shows', await p.getByRole('checkbox', { name: /^(Open for|Answer)/ }).evaluateAll((all) => all.map((el) => el.checked)),
      [true, true]);
    await button(p, 'Close').click();
    // Settings of a board whose login has ended asks for the code.
    await endLogin();
    await button(p, 'Settings').click();
    await says(p, 'Enter the current code');
  });

  step('A double click on Delete takes one post, though the next card\'s Delete comes under its second', async () => {
    const board = await newBoard();
    for (const text of ['one', 'two', 'three']) await post(board, text);
    const p = await open(board);
    await until('the cards', () => cards(p), 3);
    const at = (text) => button(card(p, text), 'Delete').boundingBox();
    const first = await at('three');
    await p.mouse.click(first.x + first.width / 2, first.y + first.height / 2);
    await until('the cards', () => cards(p), 2);
    same('the next card\'s Delete is where that one was', Math.abs((await at('two')).y - first.y) < 2, true);
    await p.mouse.down({ clickCount: 2 });
    await p.mouse.up({ clickCount: 2 });
    await sleep(500);
    same('the board', await posts(board), ['two', 'one']);
    await tap(button(card(p, 'two'), 'Delete'));        // and one tap is one post
    await until('the board', () => posts(board), ['one']);
  }, BOTH, EVERY);

  step('Delete and Delete all: what can\'t be deleted says why, and an ended login asks for the code', async () => {
    const board = await newBoard(), p = await open(board);
    for (const text of ['one', 'two', 'three']) await post(board, text);
    await until('the posts', () => cards(p), 3);
    for (const name of ['Delete', 'Delete all']) {
      const message = `${name}: the file can't be removed`;
      const full = await stand(p, /\/delete/, (r) => r.fulfill({ status: 500, json: { message } }));
      await button(p, name).first().click();
      await says(p, message);
      await full();
    }
    const lost = await stand(p, /\/delete/, (r) => r.abort());
    await button(p, 'Delete').first().click();
    await says(p, 'No answer from the server. Try again.');
    await lost();
    threw.length = 0;               // a request that got no answer ends what asked for it
    await button(card(p, 'three'), 'Delete').click();
    await until('the board', () => posts(board), ['two', 'one']);
    await until('the posts', () => cards(p), 2);
    await endLogin();
    await button(card(p, 'two'), 'Delete').click();
    await says(p, 'Enter the current code');
    await giveCode(p, board);
    await button(p, 'Log out').waitFor();
    answer = false;
    await button(p, 'Delete all').click();
    await sleep(500);
    same('the board', await posts(board), ['two', 'one']);
    answer = true;
    await button(p, 'Delete all').click();
    await until('the board', () => posts(board), []);
    await until('the posts', () => cards(p), 0);
  });

  step('Names are shown as the text they are: a board\'s, a file\'s, an option\'s', async () => {
    const markup = '<b onclick="x">x</b>', board = await newBoard('private', { display: '<b>x</b>' });
    await post(board, { file: file(`${markup}.bin`, 'x') });
    await post(board, { image: picture(`${markup}.png`) });
    await post(board, { video: { ...FILM, name: `${markup}.mp4` } });
    await post(board, { text: file(`${markup}.md`, 'words') });
    await call(board, '/settings', { on: 'names' });
    await call(board, '/message', { message: `Which?\n\n\`\`\`options\n${markup}\n\`\`\``, name: markup });
    const p = await open(board);
    for (const ending of ['bin', 'png', 'mp4', 'md']) await card(p, `${markup}.${ending}`).waitFor();
    await button(p, markup).waitFor();
    same('who wrote it', await p.locator('.msg-name').allTextContents(), [markup]);
    same('what a name made of itself', await p.locator('b').count(), 0);
    same('the board\'s name', await p.locator('.board-name').textContent(), '<b>x</b>');
    await openSettings(p);
    await says(p, 'Settings — “<b>x</b>”');
    await button(p, 'Close').click();
    await button(p, 'Log out').click();
    await button(p, 'Enter code').click();
    await says(p, 'Board “<b>x</b>”');
  });

  step('With the site\'s storage blocked the board, its theme and a book work', async () => {
    const block = () => Object.defineProperty(window, 'localStorage', { get() { throw new Error('blocked'); } });
    const board = await newBoard(), p = await open(board, { before: (p) => p.addInitScript(block) });
    await showBoards(p);
    await says(p, 'Boards you open show up here.');
    await button(p, 'Close').click();
    const reader = await read(board, 'plain_book', {}, { before: (p) => p.addInitScript(block) });
    await until('the book', async () => (await inView(reader)).startsWith('Chapter 1|'));
    await p.bringToFront();
    await p.getByLabel('Dark theme').click();
    await until('the theme', () => ground(p), 'dark');
    await endLogin();
    await send(p, 'sent');
    await says(p, 'Enter the current code');
    await giveCode(p, board);
    await card(p, 'sent').waitFor();
    // A name, and who gives a reaction, last as long as the page.
    await call(board, '/settings', { on: 'names,reactions' });
    await p.getByLabel('Your name').fill('Ann');
    for (const text of ['one', 'two']) {
      await again();
      await send(p, text);
      await card(p, text).locator('.msg-name', { hasText: 'Ann' }).waitFor();
    }
    await offer(card(p, 'two'));
    await button(card(p, 'two'), '🎉').click();
    await button(card(p, 'two'), '🎉 1').click();
    await until('the reactions', () => reactions(card(p, 'two')), []);
  });

  // --- Boards that are more like a chat: names, replies, reactions
  const ALL = 'names,replies,reactions';
  const chat = async (features = 'names', perm = 'append', whose) => {
    const board = await newBoard(perm, whose);
    await call(board, '/settings', { on: features });
    return board;
  };
  const yourName = (p) => p.getByLabel('Your name');
  // Who wrote each post, by its card's head line: what stands there before the kind of post.
  const writers = (p) => p.locator('.message-meta').evaluateAll((all) => all.map((head) => head.firstChild.textContent)
    .map((first) => (/^(text|image|video|file)$/.test(first) ? '' : first)));

  step('Names, Replies and Reactions are off in Settings, and ticked there they come to the board', async () => {
    const board = await newBoard(), p = await open(board);
    await post(board, 'a post');
    await openSettings(p);
    const three = p.getByRole('checkbox', { name: /^(Names|Replies|Reactions)$/ });
    same('as they stand', await three.evaluateAll((all) => all.map((el) => el.checked)), [false, false, false]);
    for (const name of ['Names', 'Replies', 'Reactions']) await p.getByRole('checkbox', { name, exact: true }).check();
    await button(p, 'Save').click();
    await yourName(p).waitFor();
    await button(card(p, 'a post'), 'Reply').waitFor();
    await button(card(p, 'a post'), 'React').waitFor();
  });

  step('A name typed once goes with everything this browser posts, and stands first on the card', async () => {
    const board = await chat(), p = await open(board), other = await open(board);
    await yourName(p).fill('李 Ann');
    await yourName(p).press('Enter');            // sends nothing, though the box holds something
    await send(p, 'typed');
    await card(p, 'typed').waitFor();
    await again();
    same('the name after a send', await yourName(p).inputValue(), '李 Ann');
    await box(p).fill('dropped again');
    await button(p, 'Clear').click();
    same('the name after Clear', await yourName(p).inputValue(), '李 Ann');
    await p.locator('h2').click();
    await hand(p.locator('body'), 'paste', [], { 'text/plain': 'pasted' });
    await card(p, 'pasted').waitFor();
    await hand(p.locator('h2'), 'drop', [file('dropped.bin', 'x')]);
    await card(p, 'dropped.bin').waitFor();
    await until('who wrote them', () => writers(p), ['李 Ann', '李 Ann', '李 Ann']);
    // The browser's own name: in its other tab too, and after a reload. A post of somebody with none has none.
    await until('the name in the other tab', () => yourName(other).inputValue(), '李 Ann');
    await yourName(other).fill('');
    await send(other, 'by nobody');
    await until('who wrote them', () => writers(p), ['', '李 Ann', '李 Ann', '李 Ann']);
    await yourName(other).fill('Ben');
    await p.reload();
    same('the name after a reload', await yourName(p).inputValue(), 'Ben');
    await post(board, 'Ship?\n\n```options\nYes\n```');
    await button(p, 'Yes').click();
    await until('who wrote them', () => writers(p), ['Ben', '', '', '李 Ann', '李 Ann', '李 Ann']);
    same('the board', (await posts(board)).slice(-4), ['by nobody', 'file dropped.bin', 'pasted', 'typed']);
  }, BOTH);

  step('A board without names has no field for one and sends none', async () => {
    const board = await newBoard('append'), named = await chat(), p = await open(named);
    await yourName(p).fill('Ann');
    const q = await open(board), sent = [];
    q.on('request', (r) => { if (r.method() === 'POST') sent.push(r.postData()); });
    same('the field shows', await yourName(q).isVisible(), false);
    await send(q, 'a post');
    await card(q, 'a post').waitFor();
    same('a name was sent', sent.some((body) => body.includes('Ann')), false);
    same('who wrote it', await writers(q), ['']);
  });

  // A post by somebody, which may answer another.
  const said = async (board, name, message, reply = '') =>
    (await call(board, '/message', { message, name, reply })).posts[0].id;
  step('A name has a colour of its own, the same wherever it stands, and it reads in both themes', async () => {
    const board = await chat('names,replies'), p = await open(board), names = p.locator('.msg-name');
    const inks = (of) => of.evaluateAll((all) => all.map((el) => getComputedStyle(el).color));
    const first = await said(board, 'Ann', 'one');
    await said(board, 'Ben', 'two', first);
    await said(board, 'ann', 'three');         // as a phone and a laptop may write one name
    await until('who wrote them', () => names.allTextContents(), ['ann', 'Ben', 'Ann']);
    const [ann, ben, before] = await inks(names);
    same('Ann has one colour', before, ann);
    same('Ben has the same', ben === ann, false);
    await (await reached(button(card(p, 'three'), 'Reply'))).click();
    same('in the answered line and above the box', await inks(p.locator('.whose')), [ann, ann]);
    await p.reload();
    await names.nth(2).waitFor();
    same('after a reload', await inks(names), [ann, ben, ann]);
    // Names that differ by a number are no likelier to look alike than others: of 24 kinds of colour (a twelfth of the
    // circle in either shade) ten have over six.
    for (let i = 0; i < 10; i++) await said(board, `visitor ${i}`, `post ${i}`);
    await until('the posts', () => names.count(), 13);
    const kinds = new Set((await inks(names)).slice(0, 10).map((ink) => ink.match(/[\d.]+/g)).map(([light, , hue]) => `${light} ${Math.floor(hue / 30)}`));
    same('kinds of colour', kinds.size > 6, true);
    // Every colour that a name can have, each on a name of its own beside the newest post's.
    await names.first().evaluate((name) => {
      for (let i = 0; i < 720; i++) {
        const one = name.cloneNode();
        one.textContent = `hue ${i % 360}, shade ${i < 360 ? 0 : 1}`;
        one.style.setProperty('--hue', i % 360);
        one.style.setProperty('--shade', i < 360 ? 0 : 1);
        name.after(one);
      }
    });
    for (const theme of ['light', 'dark']) {
      if (theme === 'dark') await p.getByLabel('Dark theme').click();
      await until('the theme', () => ground(p), theme);
      await until(`what does not read, ${theme}`, () => unreadable(p), []);     // a busy WebKit takes its time to redraw
    }
  });

  // What the line above the text box says; none when it is not there.
  const answering = async (p) => (await p.locator('#replyTo').isVisible() ? p.locator('#replyTo .answers').textContent() : '');
  const ARROW = '↩\uFE0E ';       // what begins it, and the line on the answering card: an arrow that no phone draws as an emoji

  step('Reply puts the post above the text box, the next send answers it, and a tap on the answered line goes there', async (width) => {
    const board = await chat('names,replies');
    await said(board, 'Ann', "\nthe new version is up\n\nI tried it a few times");
    for (let i = 0; i < 14; i++) await said(board, '', `post ${i}\n${'line\n'.repeat(12)}`);
    const p = await open(board);
    await until('the posts', () => cards(p), 15);
    await (await reached(button(card(p, 'I tried it'), 'Reply'))).click();
    same('above the box', await answering(p), `${ARROW}Ann: “the new version is up”`);
    for (const at of [p.locator('#replyTo'), box(p)]) await until('it is on the screen', () => onScreen(at));
    await p.keyboard.type('which ones?');       // the cursor is there
    await button(p, 'Send message').click();
    const line = card(p, 'which ones?').getByRole('link', { name: /^↩/ });
    await line.waitFor();
    same('the answered line', await line.textContent(), `${ARROW}Ann: “the new version is up”`);
    same('above the box', await answering(p), '');
    same('it is one line', (await line.boundingBox()).height < 40, true);
    await again();
    await line.click();
    await until('the answered post is on the screen', () => onScreen(card(p, 'I tried it').locator('pre').first()));
    same('it is ringed', await card(p, 'I tried it').evaluate((el) => (el.classList.contains('linked') || new Promise((go) => setTimeout(() => go(el.classList.contains('linked')), 200)))), true);
    // The one after it answers nothing, nor does one whose reply was dropped, by the line's × or by Clear.
    await send(p, 'and another thing');
    await card(p, 'and another thing').waitFor();
    for (const drop of ['Answer no post', 'Clear']) {
      await p.getByText('Sent', { exact: true }).waitFor({ state: 'hidden' });        // it goes by itself, and Clear moves up then
      await (await reached(button(card(p, 'which ones?'), 'Reply'))).click();
      await button(p, drop).click();
      same(`above the box after ${drop}`, await answering(p), '');
      await again();
      await send(p, `after ${drop}`);
      await card(p, `after ${drop}`).waitFor();
    }
    same('the answered lines', await p.locator('.message > .answers').count(), 1);
  }, BOTH);

  step('A drop answers too; when a send fails the reply is back above the box, and goes after a login', async () => {
    const board = await chat('names,replies', 'private'), p = await open(board);
    await said(board, 'Ann', 'the question');
    await yourName(p).fill('Ben');
    const reply = () => button(card(p, 'the question').last(), 'Reply').click();
    const answers = (text) => card(p, text).getByRole('link').filter({ hasText: `${ARROW}Ann: “the question”` });
    await reply();
    await hand(p.locator('h2'), 'drop', [file('answer.bin', 'x')]);
    await answers('answer.bin').waitFor();
    same('above the box', await answering(p), '');
    await reply();
    const lost = await stand(p, /\/message$/, (r) => r.abort());
    await send(p, 'typed answer');
    await says(p, 'No answer. It may have arrived');
    same('above the box', await answering(p), `${ARROW}Ann: “the question”`);
    await lost();
    await again();
    await button(p, 'Send message').click();
    await answers('typed answer').waitFor();
    same('above the box', await answering(p), '');
    await again();
    // The login has ended: one drop as a reply and one that is none, both sent again once the code was right.
    await reply();
    await endLogin();
    // Both are on their way at once, and the one that is no reply is refused first, so it is sent again first too.
    await stand(p, /\/message$/, async (r) => { await sleep(r.request().postData().includes('late') ? 600 : 300); await r.continue(); });
    await hand(p.locator('h2'), 'drop', [], { 'text/plain': 'late answer' });
    await hand(p.locator('h2'), 'drop', [], { 'text/plain': 'beside it' });
    await says(p, 'Enter the current code');
    await sleep(800);
    await giveCode(p, board);
    await answers('late answer').waitFor();
    await card(p, 'beside it').waitFor();
    same('the other one answers', await card(p, 'beside it').locator('.answers').count(), 0);
    await until('above the box', () => answering(p), '');
    await until('who wrote them', () => writers(p).then((all) => all.sort()), ['Ann', 'Ben', 'Ben', 'Ben', 'Ben']);
  });

  // What a card carries: who wrote it, and what it answers.
  const carries = async (at) => [...await at.locator('.msg-name').allTextContents(), ...await at.locator('.answers').allTextContents()];

  step('What is sent again after a login is what was sent, whatever the page heard or was pressed meanwhile', async () => {
    const board = await chat('names,replies', 'private'), p = await open(board);
    await said(board, '', 'the first');
    await said(board, '', 'the second');
    const reply = async (to) => (await reached(button(card(p, to).last(), 'Reply'))).click();
    // A send that meets the ended login, and the list the page asks for in its place does too, before the code is typed.
    // While it goes another name is typed and, where `pressed`, Reply is on another post.
    const meets = async (go, pressed) => {
      await yourName(p).fill('Ben');
      await endLogin();
      let release;
      const typed = new Promise((resolve) => { release = resolve; });
      const slow = await stand(p, /\/message$/, async (r) => { await typed; await r.continue(); });
      await go();
      await yourName(p).fill('Cat');
      if (pressed) await reply(pressed);
      release();
      await says(p, 'Enter the current code');
      await slow();
      await post(board, 'meanwhile');        // the poll that the server holds answers, and the list meets the ended login
      await says(p, 'This board is private.');
      await giveCode(p, board);
      await card(p, 'the second').first().waitFor();
    };
    await reply('the first');
    await meets(() => send(p, 'typed answer'), 'the second');
    await until('what it carries', () => carries(card(p, 'typed answer')), ['Ben', `${ARROW}“the first”`]);
    await until('above the box', () => answering(p), `${ARROW}“the second”`);       // the next one's, as it was pressed
    await button(p, 'Answer no post').click();
    await again();
    await meets(() => send(p, 'typed alone'), 'the first');
    await until('what it carries', () => carries(card(p, 'typed alone')), ['Ben']);
    await until('above the box', () => answering(p), `${ARROW}“the first”`);
    await again();
    await meets(() => hand(p.locator('h2'), 'drop', [file('dropped.bin', 'x')]));
    await until('what it carries', () => carries(card(p, 'dropped.bin')), ['Ben', `${ARROW}“the first”`]);
    await until('above the box', () => answering(p), '');
    await reply('the second');
    await again();
    await meets(() => send(p, 'typed again'));
    await until('what it carries', () => carries(card(p, 'typed again')), ['Ben', `${ARROW}“the second”`]);
    await until('above the box', () => answering(p), '');
    // The login ends while a reply is being written: the line is still there after it.
    await reply('the second');
    await endLogin();
    await post(board, 'once more');
    await says(p, 'This board is private.');
    await button(p, 'Enter code').click();
    await giveCode(p, board);
    await card(p, 'once more').waitFor();
    await until('above the box', () => answering(p), `${ARROW}“the second”`);
  });

  step('Above the text box Reply says of a post what its card can: a file\'s name, or a pasted text\'s first line', async () => {
    const board = await chat('replies');
    await post(board, { text: file('notes.md', '# Notes\n\nfirst line of the file') });
    await post(board, { file: file('data.bin', 'x') });
    await post(board, `**${'😀'.repeat(120)}**`);
    await post(board, '\n# The title\n\n**more** under it\nand more');
    await post(board, 'long\n'.repeat(20000));          // over 64 KiB: a file, though pasted
    const p = await open(board);
    await until('the posts', () => cards(p), 5);
    const line = async (has) => {
      await (await reached(button(card(p, has).last(), 'Reply'))).click();
      return (await answering(p)).replace(/“[\w]{8}\.txt”$/, '“(its id).txt”');
    };
    same('a text file', await line('notes.md'), `${ARROW}“notes.md”`);
    same('a file', await line('data.bin'), `${ARROW}“data.bin”`);
    same('a long line, cut between characters', await line('😀'), `${ARROW}“${'😀'.repeat(99)}…”`);
    same('a paste shown as Markdown', await line('under it'), `${ARROW}“The title”`);
    same('a paste that is a file', await line('.txt'), `${ARROW}“(its id).txt”`);
  });

  step('Reply names a post\'s writer as its card does now', async () => {
    const board = await chat('names,replies');
    await said(board, 'Ann', 'a question');
    const p = await open(board), at = card(p, 'a question');
    const line = async (names) => {
      await call(board, '/settings', { [names ? 'on' : 'off']: 'names' });
      await until('who wrote it', () => writers(p), [names ? 'Ann' : '']);
      await button(at, 'Reply').click();
      return answering(p);
    };
    await until('who wrote it', () => writers(p), ['Ann']);
    same('with names turned off', await line(false), `${ARROW}“a question”`);
    await p.reload();                       // a card whose button was made while names were off
    same('and on again', await line(true), `${ARROW}Ann: “a question”`);
  });

  step('A quote of right-to-left words shows their beginning, on the card and above the text box', async () => {
    const board = await chat('names,replies'), name = 'Ann '.repeat(15).trim();    // long enough to take its share of the line
    for (const words of ['שלום לכולם, ' + 'זאת ההודעה הארוכה שלי '.repeat(5), 'left to right, ' + 'and so it goes on '.repeat(5)]) {
      await said(board, '', `an answer to ${words.slice(0, 4)}`, await said(board, name, words));
    }
    const p = await open(board);
    // Whether the first letter of the quoted words, and the last, can be seen. (WebKit gives a letter that an ellipsis
    // hides no width.)
    const ends = (at) => at.locator('.words').evaluate((el) => {
      const text = el.firstChild, boxes = [el, el.closest('.answers')].map((box) => box.getBoundingClientRect());
      return [0, text.length - 1].map((i) => {
        const range = document.createRange();
        range.setStart(text, i);
        range.setEnd(text, i + 1);
        const letter = range.getBoundingClientRect();
        return letter.width > 0 && boxes.every((box) => letter.left >= box.left - 1 && letter.right <= box.right + 1);
      });
    });
    for (const start of ['שלום', 'left']) {
      const answer = card(p, `an answer to ${start}`);
      await until('what shows on the card', () => ends(answer.locator('.answers')), [true, false]);
      await (await reached(button(card(p, start).last(), 'Reply'))).click();
      await until('what shows above the box', () => ends(p.locator('#replyTo')), [true, false]);
      same('the line is one', (await p.locator('#replyTo .answers').boundingBox()).height < 40, true);
    }
  }, BOTH);

  step('A reply set while another send goes stays for the next one, whether that one arrives or fails', async () => {
    const board = await chat('replies'), p = await open(board);
    await post(board, 'the first');
    await post(board, 'the second');
    const reply = async (to) => (await reached(button(card(p, to).last(), 'Reply'))).click();
    for (const [text, end] of [['arrives', (r) => r.continue()], ['fails', (r) => r.abort()]]) {
      await reply('the first');
      let tapped;
      const second = new Promise((go) => { tapped = go; });
      const slow = await stand(p, /\/message$/, async (r) => { await second; await end(r); });
      await send(p, text);
      await reply('the second');
      tapped();
      await (text === 'arrives' ? card(p, text).waitFor() : says(p, 'No answer. It may have arrived'));
      await slow();
      same(`above the box once it ${text}`, await answering(p), `${ARROW}“the second”`);
      await again();
    }
    same('what the first answered', await card(p, 'arrives').locator('.answers').textContent(), `${ARROW}“the first”`);
  });

  step('What is quoted and who wrote it are text, whatever was typed', async () => {
    const markup = '<b>x</b>', board = await chat('names,replies', 'private');
    await said(board, '', 'an answer', await said(board, markup, `\`${markup}\``));
    const p = await open(board);
    await until('the answered line', () => p.locator('.message > .answers').textContent(), `${ARROW}${markup}: “${markup}”`);
    same('who wrote it', await writers(p), ['', markup]);
    await button(p.locator('.message').last(), 'Reply').click();
    same('above the box', await answering(p), `${ARROW}${markup}: “\`${markup}\`”`);
    same('drawn as markup', await p.locator('.answers b, .msg-name b').count(), 0);
  });

  step('An answer button\'s reply answers its question, and the line says when the answered post is gone', async () => {
    const board = await chat('names,replies', 'public', { owner: false }), p = await open(board);
    const question = await said(board, 'Claude', 'Ship it?\n\n```options\nYes\n```');
    await button(p, 'Yes').click();
    const line = card(p, `re ${question}: Yes`).locator('.answers');
    await until('the answered line', () => line.textContent(), `${ARROW}Claude: “Ship it?”`);
    await button(card(p, 'Ship it?').last(), 'Delete').click();
    await until('the answered line', () => line.textContent(), `${ARROW}a message that is gone`);
    same('a link', await card(p, `re ${question}: Yes`).getByRole('link', { name: /^↩/ }).count(), 0);
  });

  // Somebody else's reaction, or with on '0' the end of it.
  const reacts = (board, id, emoji, i = 0, on = '1') => call(board, `/react/${id}`, { emoji, on, me: `somebody${i}`.padEnd(22, '-') });
  // A card's reactions as they stand there, each of this browser's own with a star; and all that ＋ offers, when it is open.
  const reactions = (at) => at.locator('.given > *').evaluateAll((all) =>
    all.map((el) => el.textContent + (el.getAttribute('aria-pressed') === 'true' ? '*' : '')));
  const offered = (at) => at.locator('.all > *').allTextContents();
  // Opens ＋ and waits until a tap counts: none on the list does for half a second where the opening scrolled the page.
  const offer = async (at) => { await button(at, 'React').click(); await sleep(600); };
  // Two taps at one place, `between` ms apart, on whatever is there at each.
  const tapTwice = async (what, between) => {
    const p = what.page(), b = await what.boundingBox(), once = async () => { await p.mouse.down(); await p.mouse.up(); };
    await p.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
    await once();
    await sleep(between);
    await once();
  };
  const EMOJI = '👍 👎 ❤️ 😂 🤣 😮 😢 😡 🎉 🔥 👏 🙏 👀 ✅ 💯 💩'.split(' ');

  step('＋ offers what can be given, a tap gives it, a second tap takes one\'s own back, and every page shows it at once', async () => {
    // As long as a phone's screen has room for, so that ＋ stands at its end.
    const board = await chat('reactions'), id = await post(board, `a post${'\nline'.repeat(9)}`), p = await open(board), other = await open(board);
    const at = card(p, 'a post'), there = card(other, 'a post');
    await button(at, 'React').click();
    same('what it offers', await offered(at), EMOJI);
    same('it is on the screen', await onScreen(at.locator('.all')), true);
    await post(board, 'meanwhile');
    await card(p, 'meanwhile').waitFor();
    same('what it offers once a list has come', await offered(at), EMOJI);
    await sleep(600);        // the opening scrolled, where ＋ stood at the screen's end
    await button(at, '💩').click();
    await until('the reactions', () => reactions(at), ['💩 1*'], SOON);
    same('what it offers after a pick', await offered(at), []);
    await until('in the other tab', () => reactions(there), ['💩 1*'], SOON);
    await reacts(board, id, '💩');
    await reacts(board, id, '👍');
    for (const tab of [at, there]) await until('the reactions', () => reactions(tab), ['👍 1', '💩 2*']);
    await button(at, '💩 2').click();
    await until('the reactions', () => reactions(at), ['👍 1', '💩 1']);
    await button(at, '👍 1').click();
    await until('the reactions', () => reactions(at), ['👍 2*', '💩 1']);
    await p.reload();
    await until('the reactions after a reload', () => reactions(at), ['👍 2*', '💩 1']);
    await offer(at);
    same('its own, among what it offers', await at.locator('.all [aria-pressed=true]').allTextContents(), ['👍']);
    await button(at, 'React').click();
    same('what it offers once closed', await offered(at), []);
  }, BOTH);

  step('A double tap on a reaction is one tap, also on the last one, and nothing else comes under it', async () => {
    const board = await chat(ALL, 'public', { owner: false }), p = await open(board);
    const id = await said(board, 'Ann', 'a post'), at = card(p, 'a post');
    await said(board, '', 'an answer', id);
    await at.last().waitFor();
    const still = async () => Math.round((await button(at.last(), 'Reply').boundingBox()).y);
    for (const between of [0, 250]) {
      await offer(at.last());
      const before = await still();
      await tapTwice(at.last().locator('.all > *').last(), between);
      same('what is below has not moved', await still(), before);
      same('the tapped one shows', await at.last().locator('.all [aria-pressed=true]').allTextContents(), ['💩']);
      await until('the reactions', () => reactions(at.last()), ['💩 1*']);
      await sleep(600);
      await tapTwice(button(at.last(), '💩 1'), between);
      same('it still stands there', await reactions(at.last()), ['💩 1']);
      await until('the reactions', () => reactions(at.last()), []);
      await sleep(600);
    }
    same('the board', await posts(board), ['an answer', 'a post']);
    same('above the box', await answering(p), '');
  }, BOTH);

  step('A reaction that is not taken says why and shows as it was', async () => {
    const board = await chat('reactions', 'private'), id = await post(board, 'a post'), p = await open(board), at = card(p, 'a post');
    await reacts(board, id, '👍');
    await until('the reactions', () => reactions(at), ['👍 1']);
    const ends = [[(r) => r.fulfill({ status: 400, json: { error: 'It is full.' } }), 'It is full.'],
      [(r) => r.fulfill({ status: 404, body: '<p>none</p>' }), 'Action failed'], [(r) => r.abort(), 'No answer. It may have arrived']];
    for (const [reply, words] of ends) {
      const refused = await stand(p, /\/react\//, reply);
      await Promise.all([says(p, words), button(at, '👍 1').click()]);
      await refused();
      await until('the reactions', () => reactions(at), ['👍 1']);
      await until('it takes a tap again', () => at.locator('.reactions').evaluate((el) => el.inert), false);
    }
    await endLogin();
    await button(at, '👍 1').click();
    await says(p, 'Enter the current code');
    await giveCode(p, board);
    await until('the reactions', () => reactions(at), ['👍 1']);
    await button(at, '👍 1').click();
    await until('the reactions', () => reactions(at), ['👍 2*']);
  });

  // What has the focus, by its name or its words; 'nothing' when it is the page itself.
  const focused = (p) => p.evaluate(() => {
    const el = document.activeElement;
    return el === document.body ? 'nothing' : el.getAttribute('aria-label') || el.textContent.trim() || el.id;
  });

  step('A browser is somebody else on each board', async () => {
    const by = [], boards = [await chat('reactions'), await chat('reactions')];
    for (const board of boards) {
      await post(board, 'a post');
      const p = await open(board), at = card(p, 'a post');
      await offer(at);
      await button(at, '🎉').click();
      await until('the reactions', () => reactions(at), ['🎉 1*']);
      by.push((await call(board, '/messages')).messages[0].reactions[0].by[0]);
    }
    same('the same on both', by[0] === by[1], false);
    const back = await open(boards[0]);
    await until('the reactions on the first, once it is somebody else on the second', () => reactions(card(back, 'a post')), ['🎉 1*']);
  });

  step('What ＋ has opened stays open while others react to that post', async () => {
    const board = await chat('reactions'), id = await post(board, 'a post'), p = await open(board), at = card(p, 'a post');
    await button(at, 'React').click();
    await reacts(board, id, '🎉');
    await until('the reactions', () => reactions(at), ['🎉 1']);
    same('what it offers', await offered(at), EMOJI);
  });

  step('A double tap on ＋ at the screen\'s end gives nothing, and a key gives what it is pressed on at once', async () => {
    const board = await chat('reactions');
    for (let i = 0; i < 8; i++) await post(board, `older ${i}\nline\nline`);       // room to scroll up under the one
    await post(board, `a post${'\nline'.repeat(30)}`);
    const p = await open(board), at = card(p, 'a post'), more = button(at, 'React');
    await until('the posts', () => cards(p), 9);
    const toTheEnd = async () => {
      await more.evaluate((el) => window.scrollBy(0, el.getBoundingClientRect().bottom - innerHeight + 2));
      await sleep(300);
    };
    const given = async () => (await call(board, '/messages')).messages[0].reactions || [];
    for (const between of [60, 250]) {
      await toTheEnd();
      const stood = (await more.boundingBox()).y;
      await tapTwice(more, between);
      same('the opening scrolled', (await more.boundingBox()).y < stood - 40, true);
      await sleep(800);
      same('what was given', await given(), []);
      if ((await offered(at)).length) await more.click();
      await until('what it offers', () => offered(at), []);
    }
    await toTheEnd();
    await more.focus();
    await p.keyboard.press('Enter');
    await at.locator('.all [value="💩"]').focus();
    await p.keyboard.press('Enter');
    await until('the reactions', () => reactions(at), ['💩 1*']);
  }, BOTH);

  step('Right after ＋ has scrolled the page no tap on a card counts, as something else then stands where ＋ did', async () => {
    const board = await chat('reactions');
    for (let i = 0; i < 4; i++) await post(board, `older ${i}\nline\nline`);
    await reacts(board, await post(board, `a post${'\nline'.repeat(30)}`), '👍');
    const p = await open(board), at = card(p, 'a post'), more = button(at, 'React');
    await until('the posts', () => cards(p), 5);
    await more.evaluate((el) => window.scrollBy(0, el.getBoundingClientRect().bottom - innerHeight + 2));
    await sleep(300);
    const stood = (await more.boundingBox()).y;
    await tap(more);
    await tap(button(at, '👍 1'));
    same('the opening scrolled', (await more.boundingBox()).y < stood - 40, true);
    await sleep(700);
    same('what a tap right after gave', await reactions(at), ['👍 1']);
    same('what it offers', await offered(at), EMOJI);
    await tap(button(at, '👍 1'));
    await until('what a later tap gave', () => reactions(at), ['👍 2*']);
  }, BOTH);

  step('The focus stays on a reaction through a tap and the lists that follow, and the reply\'s × gives it to the text box', async () => {
    const board = await chat('reactions,replies'), id = await post(board, 'a post'), p = await open(board), at = card(p, 'a post');
    const press = async (on) => { await on.focus(); await p.keyboard.press('Enter'); };     // a key goes to what has the focus
    await press(button(at, 'React'));
    await press(at.locator('.all [value="💩"]'));
    await until('the reactions', () => reactions(at), ['💩 1*']);
    await until('the focus after a pick', () => focused(p), 'React');
    await button(at, '💩 1').focus();
    await reacts(board, id, '💩');
    await until('the reactions', () => reactions(at), ['💩 2*']);
    await until('the focus when another gives it', () => focused(p), '💩 2');
    await p.keyboard.press('Enter');
    await until('the reactions', () => reactions(at), ['💩 1']);
    await until('the focus after a key', () => focused(p), '💩 1');
    await reacts(board, id, '💩', 0, '0');
    await until('the reactions', () => reactions(at), []);
    await until('the focus when its button is gone', () => focused(p), 'React');
    // A tap leaves no ring behind.
    await reacts(board, id, '👍');
    await button(at, '👍 1').click();
    await until('the reactions', () => reactions(at), ['👍 2*']);
    same('a ring', await p.evaluate(() => document.activeElement.matches(':focus-visible')), false);
    await button(at, 'Reply').click();
    await until('that a reply is set, as a screen reader is told', () => p.getByRole('status').filter({ hasText: '“a post”' }).count(), 1);
    await press(button(p, 'Answer no post'));
    same('the focus', await focused(p), 'message');
  });

  step('What the list shows of who reacted makes nothing that another browser takes for its own', async () => {
    const board = await chat('reactions'), id = await post(board, 'a post'), p = await open(board), at = card(p, 'a post');
    await offer(at);
    await button(at, '👍').click();
    await until('the reactions', () => reactions(at), ['👍 1*']);
    const [shown] = (await call(board, '/messages')).messages[0].reactions[0].by;
    await call(board, `/react/${id}`, { emoji: '💩', on: '1', me: shown.padEnd(22, '-').slice(0, 22) });
    await until('the reactions', () => reactions(at), ['👍 1*', '💩 1']);
  });

  step('A browser knows its own reaction in its other tab too, when the answer that names it comes last', async () => {
    const board = await chat('reactions');
    await post(board, 'a post');
    const p = await open(board), other = await open(board), at = card(p, 'a post'), there = card(other, 'a post');
    // The answer is held until the other tab has drawn the list without it, and not for long after.
    await stand(p, /\/react\//, (r) => late(r, () => until('in the other tab', () => reactions(there), ['👍 1'], SOON).catch(() => {})));
    await offer(at);
    await button(at, '👍').click();
    for (const tab of [at, there]) await until('the reactions', () => reactions(tab), ['👍 1*']);
  });

  step('A reaction whose answer was lost is known as one\'s own after the next tap', async () => {
    const board = await chat('reactions');
    await post(board, 'a post');
    const p = await open(board), at = card(p, 'a post');
    const lost = await stand(p, /\/react\//, (r) => late(r, () => r.abort()));
    await offer(at);
    await button(at, '👍').click();
    await says(p, 'No answer. It may have arrived');
    await until('the reactions', () => reactions(at), ['👍 1']);
    await lost();
    const taps = () => until('it takes a tap again', () => at.locator('.reactions').evaluate((el) => el.inert), false);
    await taps();
    await button(at, '👍 1').click();
    await until('the reactions', () => reactions(at), ['👍 1*']);
    await taps();           // the answer has come, which says the mark
    await p.reload();
    await until('the reactions after a reload', () => reactions(at), ['👍 1*']);
  });

  step('A tab opened before its board was set up offers what can be given, once it is', async () => {
    const p = await open(`/b/check-${run}-${count + 1}`, { ready: '[data-state=missing]' });      // the next board's
    const board = await chat('reactions', 'private', { owner: false });
    await post(board, 'a post');
    await button(p, 'Log in').click();
    await says(p, 'Enter the current code');       // once the server has said that the board is there now
    await giveCode(p, board);
    await button(card(p, 'a post'), 'React').click();
    await until('what it offers', () => offered(card(p, 'a post')), EMOJI);
  });

  step('Who may not post on a board sees who answered whom and what they gave, and can do neither', async () => {
    const board = await chat(ALL, 'read', { owner: false });
    const question = await said(board, 'Ann', 'a question');
    await said(board, 'Ben', 'an answer', question);
    await reacts(board, question, '🎉');
    const p = await open(board);
    await card(p, 'an answer').getByRole('link').filter({ hasText: `${ARROW}Ann: “a question”` }).waitFor();
    same('the reactions', await reactions(card(p, 'a question').last()), ['🎉 1']);
    const can = async () => [await button(p, 'Reply').count(), await button(p, 'React').count(), await button(p, '🎉 1').count()];
    same('Reply, ＋ and what was given, to tap', await can(), [0, 0, 0]);
    await call(board, '/settings', { perm: 'append' });
    await until('Reply, ＋ and what was given, to tap', can, [2, 2, 1]);
  });

  step('What is turned on or off shows on an open page by itself, and leaves the cards as they are', async () => {
    const board = await chat(ALL), p = await open(board);
    const titled = await said(board, 'Ben', '**A title**', await said(board, 'Ann', 'a question'));
    await reacts(board, titled, '🎉');
    await card(p, 'A title').waitFor();
    await button(p, 'Show Raw').click();
    await p.evaluate(() => { window.first = document.querySelector('.message'); });
    await button(p, 'Reply').first().click();
    const shows = async () => [await yourName(p).isVisible(), await writers(p), await p.locator('.message .answers').allTextContents(),
      await button(p, 'Reply').count(), !!await answering(p), await reactions(p), await button(p, 'React').count(),
      await button(p, 'Show Rendered').count(), await p.evaluate(() => window.first === document.querySelector('.message'))];
    await until('with all', shows, [true, ['Ben', 'Ann'], [`${ARROW}Ann: “a question”`], 2, true, ['🎉 1'], 2, 1, true]);
    await call(board, '/settings', { off: 'names' });
    await until('without names', shows, [false, ['', ''], [`${ARROW}“a question”`], 2, true, ['🎉 1'], 2, 1, true]);
    await call(board, '/settings', { off: 'reactions' });
    await until('without reactions too', shows, [false, ['', ''], [`${ARROW}“a question”`], 2, true, [], 0, 1, true]);
    await call(board, '/settings', { off: 'replies' });
    await until('with none', shows, [false, ['', ''], [], 0, false, [], 0, 1, true]);
    // Then a card is as it was before any of this: nothing of it is left there, hidden or empty.
    same('the card\'s parts', await p.locator('.message').first().evaluate((el) => [...el.children].map((part) => part.className)),
      ['message-meta', 'content-container', 'buttons-container']);
    same('its buttons', await p.locator('.message').first().locator('.buttons-container > *').evaluateAll((all) =>
      all.map((el) => el.className)), ['copy-button', 'copy-link-button', 'plugin-buttons', 'delete-button', 'show-raw-button']);
    await call(board, '/settings', { on: 'reactions' });
    await until('with reactions alone', shows, [false, ['', ''], [], 0, false, ['🎉 1'], 2, 1, true]);
    await call(board, '/settings', { on: ALL });
    await until('with all again', shows, [true, ['Ben', 'Ann'], [`${ARROW}Ann: “a question”`], 2, false, ['🎉 1'], 2, 1, true]);
    same('the buttons in their order', (await p.locator('.message').first().locator('.buttons-container').innerText()).split('\n').slice(0, 4),
      ['🎉 1', '＋', 'Reply', 'Copy']);
  });

  // --- How it looks
  const wide = (p) => p.evaluate(() => document.scrollingElement.scrollWidth);
  const NASTY = 'a\u0628'.repeat(80);         // letters that turn the line's direction at each
  step('Nothing is wider than the screen, whatever is posted, and every button is in its card', async (width) => {
    const board = await newBoard();
    await post(board, 'w'.repeat(3000));
    await post(board, `| ${'a wide table | '.repeat(40)}\n|${'---|'.repeat(40)}\n| ${'cell | '.repeat(40)}`);
    await post(board, `**deep**\n\n${[...Array(12).keys()].map((i) => `${'  '.repeat(i)}- level ${i}`).join('\n')}`);
    await post(board, '<svg width="3000" height="20"><rect width="3000" height="20"/></svg><p>wide</p>');
    for (const name of ['n'.repeat(240), NASTY]) await post(board, { file: file(`${name}.bin`, 'x') });
    await post(board, `Which?\n\n\`\`\`options\n${NASTY}\n${'o'.repeat(200)}\n\`\`\``);
    await call(board, '/settings', { on: ALL });
    for (const name of ['W'.repeat(64), NASTY]) {
      const id = await said(board, name, 'a post by a long name');
      await said(board, name, 'an answer', await said(board, name, NASTY, id));
      for (const [i, emoji] of EMOJI.entries()) await reacts(board, id, emoji, i);
    }
    const p = await open(board);
    await until('the posts', () => cards(p), 13);
    await button(p.locator('.message').nth(1), 'React').click();
    await button(p.locator('.message').nth(1), 'Reply').click();
    await p.getByText('How to use').click();
    same('the page is as wide as', await wide(p), width);
    same('what sticks out of its card', await p.evaluate(() => {
      const right = (el) => el.getBoundingClientRect().right;
      return [...document.querySelectorAll('.message :is(button, .plugin-button, .content-container > a, .msg-name, .answers)')]
        .filter((el) => right(el) > right(el.closest('.message'))).map((el) => el.textContent.slice(0, 20));
    }), []);
    // The table and the drawing, and on a phone the list: what can't wrap.
    same('what scrolls sideways', await p.locator('.content-container').evaluateAll((all) =>
      all.filter((el) => el.scrollWidth > el.clientWidth + 1).length), width === PHONE ? 3 : 2);
    await openSettings(p);
    same('the page with a dialog is as wide as', await wide(p), width);
    same('Save is on the screen', await onScreen(button(p, 'Save')), true);
  }, BOTH);

  step('No field is under 16 px, which an iPhone zooms into', async () => {
    const board = await newBoard(), p = await open(board);
    const small = () => p.locator('input:not([type=file], [type=radio], [type=checkbox]), textarea').evaluateAll((all) =>
      all.filter((el) => parseFloat(getComputedStyle(el).fontSize) < 16).map((el) => el.id));
    same('on the board', await small(), []);
    await openSettings(p);
    same('in Settings', await small(), []);
    await button(p, 'Close').click();
    await button(p, 'Log out').click();
    await button(p, 'Enter code').click();
    same('in the login', await small(), []);
    await p.goto(HOME);
    await p.getByLabel('Private board name').fill(`check-${run}-none`);
    await p.keyboard.press('Enter');
    await says(p, 'Create board');
    same('in the setup', await small(), []);
  }, BOTH);

  step('On a phone the first post is on the first screen, and a tap beside the open text box lands where it was meant', async () => {
    const board = await newBoard();
    await post(board, 'the first post');
    const p = await open(board);
    let choosers = 0;
    p.on('filechooser', () => { choosers++; });
    await until('the first post is on the screen', () => onScreen(card(p, 'the first post').locator('pre')));
    const starts = (await card(p, 'the first post').boundingBox()).y;
    same('and starts above', starts < 450, true);
    const height = async () => Math.round((await box(p).boundingBox()).height), folded = await height();
    await box(p).focus();
    await until('the box opens', async () => await height() > folded);
    const b = await p.getByText('Videos', { exact: true }).boundingBox();
    await p.mouse.move(b.x + 5, b.y + b.height / 2);
    await p.mouse.down();
    await p.mouse.up();
    await until('the files to choose from open', () => choosers, 1);
    await until('the box folds', height, folded);
    await box(p).fill('text');
    await until('the box stays open with text in it', async () => await height() > folded);
    const top = async (at) => (await at.boundingBox()).y;
    same('the help comes last', await top(p.getByText('How to use')) > await top(card(p, 'the first post')), true);
    // Last: the login to this board takes the first one's place.
    const full = await chat(ALL), q = await open(full);
    await post(full, 'the first post');
    await card(q, 'the first post').waitFor();
    same('with a name\'s field it starts a line lower', (await card(q, 'the first post').boundingBox()).y - starts < 55, true);
  }, [PHONE]);

  // What has too little contrast to be read (WCAG 2: 4.5 to 1), of all that shows text.
  // A card that is off the screen is not drawn (content-visibility), and WebKit leaves a colour that was changing there
  // where it stood: every card is drawn first, and given time for its colours' 0.15 s.
  const unreadable = async (p) => {
    await p.evaluate(() => document.querySelectorAll('.message').forEach((el) => { el.style.contentVisibility = 'visible'; }));
    await sleep(300);
    return looked(p);
  };
  const looked = (p) => p.evaluate(() => {
    // Red, green, blue and how solid, each 0 to 255, as the screen gets them, however the colour is written (oklch).
    const draw = document.createElement('canvas').getContext('2d', { willReadFrequently: true }), known = new Map();
    const parts = (colour) => {
      if (!known.has(colour)) {
        draw.clearRect(0, 0, 1, 1);
        draw.fillStyle = colour;
        draw.fillRect(0, 0, 1, 1);
        known.set(colour, [...draw.getImageData(0, 0, 1, 1).data]);
      }
      return known.get(colour);
    };
    const light = (colour) => {
      const [r, g, b] = parts(colour).slice(0, 3).map((c) => (c / 255 <= 0.04045 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4));
      return 0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05;
    };
    const ground = (el) => {
      const colour = el ? getComputedStyle(el).backgroundColor : 'rgb(255, 255, 255)';
      return parts(colour)[3] === 0 ? ground(el.parentElement) : colour;
    };
    const hasText = (el) => el.placeholder || [...el.childNodes].some((node) => node.nodeType === 3 && node.data.trim());
    return [...document.body.querySelectorAll('*')].filter((el) => {
      if (!hasText(el) || !el.checkVisibility() || el.closest('svg, script')) return false;
      const [one, other] = [light(getComputedStyle(el, el.placeholder ? '::placeholder' : null).color), light(ground(el))];
      return Math.max(one, other) / Math.min(one, other) < 4.5;
    }).map((el) => el.placeholder || el.textContent.trim().slice(0, 30));
  });
  const ground = (p) => p.evaluate(() =>
    (parseInt(getComputedStyle(document.body).backgroundColor.slice(4)) < 128 ? 'dark' : 'light'));
  step('All text can be read in both themes, on the board, in a post, in the dialogs and where something failed', async () => {
    for (const colorScheme of ['light', 'dark']) {
      const board = await newBoard();
      await post(board, '# Title\n\n> a quote with `code` and [a link](https://example.com)\n\n```options\nYes\n```');
      await post(board, { file: file('data.bin', 'x') });
      const last = await post(board, '<p>dark ink</p><p style="color:#222">on no ground</p>');
      await call(board, '/settings', { on: ALL });
      await said(board, 'Ann', 'an answer', last);
      await said(board, 'Ben', 'one that lost its question', 'AAAAAAAA');
      await reacts(board, last, '👍');
      const p = await open(board);
      await p.emulateMedia({ colorScheme });
      await until('the posts', () => cards(p), 5);
      await button(card(p, 'on no ground'), '👍 1').click();
      await until('the reaction', () => button(card(p, 'on no ground'), '👍 2').count(), 1);
      await button(p, 'React').first().click();
      await button(p, 'Reply').first().click();
      await p.getByText('How to use').click();
      await stand(p, /\/message$/, (r) => r.abort());
      await send(p, 'x');
      await says(p, 'No answer');
      await sleep(900);            // the buttons' colours, which change over 0.15 s, and Send's half second
      same(`${colorScheme}, the board`, await unreadable(p), []);
      await openSettings(p);
      same(`${colorScheme}, Settings`, await unreadable(p), []);
      await button(p, 'Log out').last().click();
      await says(p, 'This board is private.');
      same(`${colorScheme}, a closed board`, await unreadable(p), []);
      await p.evaluate((name) => localStorage.setItem(`wpaste-opened:${name}`, '1'), `check-${run}-none`);
      await showBoards(p);
      await p.getByText('removed', { exact: true }).waitFor();
      same(`${colorScheme}, the list of boards`, await unreadable(p), []);
      await p.goto(HOME);
      await p.getByLabel('Private board name').fill(`check-${run}-none`);
      await p.keyboard.press('Enter');
      await says(p, 'Create board');
      same(`${colorScheme}, the setup`, await unreadable(p), []);
      await p.close();
    }
  });

  step('The theme follows the device until it is switched, then stays, in every tab and from the first look', async () => {
    const p = await open('/'), other = await open('/'), toggle = p.getByLabel('Dark theme');
    const both = async (what, theme) => {
      await until(what, async () => [await ground(p), await ground(other)], [theme, theme]);
      same('the switch', await toggle.getAttribute('aria-pressed'), String(theme === 'dark'));
    };
    await both('at first', 'light');
    for (const tab of [p, other]) await tab.emulateMedia({ colorScheme: 'dark' });
    await both('the device turned dark', 'dark');
    // A tab opened now, on a dark device with nothing chosen: dark before the page's script has run, and the switch says
    // so once it has. After a choice, what was chosen shows from that first look.
    const opened = async (theme) => {
      let load;
      const early = await context.newPage();
      await early.emulateMedia({ colorScheme: 'dark' });
      await early.route(/scripts\.js/, (r) => { load = () => r.fallback(); });
      await early.goto(HOME, { waitUntil: 'commit' });
      await early.locator('#toasts').waitFor({ state: 'attached' });
      await until('before the page\'s script', () => ground(early), theme);
      await until('the script is asked for', () => !!load);
      load();
      await until('its switch', () => early.getByLabel('Dark theme').getAttribute('aria-pressed'), String(theme === 'dark'));
      await early.close();
    };
    await opened('dark');
    await toggle.click();
    await both('switched', 'light');
    await opened('light');
    await toggle.click();                         // back on the device's own: it is followed again
    await both('switched back', 'dark');
    for (const tab of [p, other]) await tab.emulateMedia({ colorScheme: 'light' });
    await both('the device turned light', 'light');
  });

  // --- The book reader. The books are made by tests/epub_books.py, which says what each of them holds.
  const SHOWN = '#place:text-matches("%"), .reader-error:not([hidden])';
  const read = async (board, name, query, options) => {
    const id = await post(board, { file: await book(name, query, `${name}.epub`) });
    return open(`${board.path}/p/preview/${id}`, { ready: SHOWN, ...options });
  };
  const openBook = async (...how) => read(await newBoard('read'), ...how);
  const chapter = (p) => p.frames().at(-1);
  // What of a chapter's own text, pictures and players is within the window; 'nothing yet' while it loads. A damaged
  // chapter's stand-in is a line of text with no element around it.
  const inView = (p) => chapter(p).evaluate(() => {
    const { left } = frameElement.getBoundingClientRect(), { innerWidth } = parent;
    const shows = (box) => left + box.right > 2 && left + box.left < innerWidth - 2 && box.height > 1;
    const all = [...document.querySelectorAll('h1, p, div, text, img, audio, video, body:not(:empty, :has(*))')];
    return all.filter((el) => [...el.getClientRects()].some(shows))
      .map((el) => el.id || el.textContent.trim().slice(0, 24) || el.localName).join('|') || 'nothing yet';
  }).catch(() => 'nothing yet');
  const settled = () => sleep(400);              // the reader takes the next turn once this one is all done, 0.1 s and more
  // Another page is in view, or another chapter's. On a busy host the reader may still be at the turn before, and then
  // drops what comes: what turned nothing for 3 s, five times what the slowest chapter here takes to load, is done again.
  const turns = async (what, p, act) => {
    let before;
    await until('a page shows', async () => (before = await inView(p)) !== 'nothing yet');
    const frame = chapter(p), turned = async () => {
      const now = await inView(p);
      return now !== 'nothing yet' && (now !== before || chapter(p) !== frame);
    };
    await act();
    await until('', turned, true, 3000).catch(act);
    await until(`${what} turns the page`, turned);
    await settled();
    return before;
  };
  const lands = async (where, p, text) => { await until(where, async () => (await inView(p)).includes(text)); await settled(); };
  // As lands, at the element with that id: its letters alone are in a link's own words too.
  const landsOn = async (where, p, id) => {
    await until(where, async () => (await inView(p)).split('|').includes(id));
    await settled();
  };
  // The three touches of a finger that moves left along an element of a frame or of the page: only Chromium takes real
  // ones from a driver.
  const swipe = (at, selector) => at.evaluate(async (selector) => {
    const el = document.querySelector(selector);
    for (const [type, x] of [['touchstart', 300], ['touchmove', 200], ['touchmove', 100], ['touchend', 60]]) {
      const event = new Event(type, { bubbles: true, cancelable: true });
      const touch = { screenX: x, screenY: 300, clientX: x, clientY: 300 };
      Object.defineProperty(event, 'touches', { value: type === 'touchend' ? [] : [touch] });
      Object.defineProperty(event, 'changedTouches', { value: [touch] });
      el.dispatchEvent(event);
      // No wait after the last: a turn of a fixed layout takes the frame away, this script with it.
      if (type !== 'touchend') await new Promise((resolve) => setTimeout(resolve, 20));
    }
  }, selector);
  // Goes on by Next until `there` is true.
  const goOn = async (p, there) => {
    for (let turn = 0; turn < 150; turn++) {
      if (await there()) return;
      await turns('Next', p, () => button(p, 'Next page').click());
    }
    throw new Error('the book did not get there');
  };

  step('A book opens from the board, turns by key, button and tap, and opens again where it was left', async (width) => {
    const board = await newBoard();
    await post(board, { file: await book('plain_book', {}, 'novel.epub') });
    const home = await open(board);
    const p = await brings('popup', home, () => card(home, 'novel.epub').getByRole('link', { name: 'Open' }).click());
    p.on('pageerror', heard);
    const side = (part) => () => p.mouse.click(width * part, 400), key = (name) => () => p.keyboard.press(name);
    await p.locator(SHOWN).waitFor();
    same('its picture', await chapter(p).locator('img').evaluate((i) => i.naturalWidth), 120);
    const pages = [];
    const forth = [key('ArrowRight'), key('PageDown'), key('Space'), () => button(p, 'Next page').click(), side(0.9)];
    const back = [key('ArrowLeft'), key('PageUp'), key('Shift+Space'), () => button(p, 'Previous page').click(), side(0.1)];
    const WAYS = ['an arrow', 'Page', 'Space', 'the button', 'a tap'];
    for (const [i, act] of forth.entries()) pages.push(await turns(WAYS[i], p, act));
    const far = await inView(p);
    await p.reload();
    await lands('where it was left', p, far);
    for (const [i, act] of back.entries()) {
      await turns(`${WAYS[i]}, back,`, p, act);
      await until(`${WAYS[i]} goes back`, () => inView(p), pages.pop());
    }
    // Its links: to the chapter's end, and by a drawing's link to the last chapter.
    await chapter(p).locator('#to-end').click();
    await landsOn('its end', p, 'end');
    await turns('Next', p, key('ArrowRight'));
    same('the next chapter', (await inView(p)).startsWith('Chapter 2|'), true);
    await turns('back', p, key('ArrowLeft'));
    while (!(await inView(p)).startsWith('Chapter 1|')) await turns('back', p, key('ArrowLeft'));
    await chapter(p).locator('#to-last').click();
    await lands('the last chapter', p, 'Chapter 3|');
    // A tap on text of the last chapter that takes the focus turns one page, as anywhere.
    const last = await inView(p);
    await turns('a tap', p, side(0.9));
    await turns('a tap back', p, side(0.1));
    same('one page each', await inView(p), last);
    await p.getByRole('link', { name: 'Board' }).click();
    await card(p, 'novel.epub').waitFor();
  }, BOTH);

  step('A book is read in the board\'s theme, and follows it', async () => {
    const p = await openBook('plain_book'), other = await open('/');
    const ink = () => chapter(p).evaluate(() =>
      [getComputedStyle(document.querySelector('p')).color, getComputedStyle(document.documentElement).backgroundColor]
        .map((colour) => (parseInt(colour.slice(4)) < 128 ? 'dark' : 'light')));
    await until('ink and paper', ink, ['dark', 'light']);
    await other.getByLabel('Dark theme').click();
    await until('ink and paper', ink, ['light', 'dark']);
    same('and the page around it', await ground(p), 'dark');
    // A page of a fixed layout was made for white paper, and stays on it.
    const fixed = await openBook('dark_book');
    const colours = () => [getComputedStyle(document.querySelector('p')).color, getComputedStyle(frameElement).backgroundColor];
    same('ink and paper', await chapter(fixed).evaluate(colours), ['rgb(0, 0, 0)', 'rgb(255, 255, 255)']);
    // On a dark device too: the second page says it can be dark.
    await fixed.emulateMedia({ colorScheme: 'dark' });
    await fixed.keyboard.press('ArrowRight');
    await until('ink and paper of the page that says light or dark', async () => (await Promise.all(fixed.frames().slice(1)
      .map((frame) => frame.evaluate(() => document.querySelector('p')?.textContent.startsWith('Light or dark, by')
        && [getComputedStyle(document.querySelector('p')).color, getComputedStyle(frameElement).backgroundColor])
        .catch(() => null)))).filter(Boolean), [['rgb(0, 0, 0)', 'rgb(255, 255, 255)']]);
  });

  step('A book in Arabic turns from right to left', async () => {
    const p = await openBook('plain_book', { language: 'ar' }), first = await inView(p);
    const ways = [[() => p.keyboard.press('ArrowLeft'), () => p.keyboard.press('ArrowRight')],
      [() => p.mouse.click(60, 400), () => p.mouse.click(1220, 400)],
      [() => button(p, 'Next page').click(), () => button(p, 'Previous page').click()]];
    for (const [on, back] of ways) {
      await turns('the left', p, on);
      await turns('the right', p, back);
      await until('back at the start', () => inView(p), first);
    }
    const [next, previous] = [await button(p, 'Next page').boundingBox(), await button(p, 'Previous page').boundingBox()];
    same('Next is on the left', next.x < previous.x, true);
  });

  step('A second tap while a chapter loads skips nothing, and the pages go on turning', async () => {
    const p = await openBook('slow_book'), on = () => p.touchscreen.tap(PHONE * 0.9, 400);
    await goOn(p, async () => (await inView(p)).includes('Paragraph 30'));
    for (let round = 0; round < 2; round++) {
      await on();
      await sleep(150);
      await on();
      await lands('the second chapter\'s first page', p, 'Chapter 2|');
      await lands('and it stays there', p, 'Chapter 2|');
      await turns('Next', p, on);
      await turns('back', p, () => p.keyboard.press('ArrowLeft'));
      await turns('back', p, () => p.keyboard.press('ArrowLeft'));
    }
  }, [PHONE], TWO, { hasTouch: true });

  step('A sound in a book plays, its slider turns no page, and the book opens again on its page', async (width, engine) => {
    const p = await openBook('media_book'), address = p.url(), sound = () => chapter(p).locator('#alone');
    await p.goto(HOME);
    await p.goto(address);
    await p.locator(SHOWN).waitFor();
    const plays = () => until('the sound plays', () => sound().evaluate((el) => el.currentTime > 0));
    const pictures = await chapter(p).evaluate(() => [...document.images].slice(0, 6).map((i) => [i.naturalWidth, i.width]));
    same('its pictures, as they are', pictures, Array(6).fill([10, 10]));
    for (const next of ['root-mark', 'alone']) {        // by each chapter's link to a picture near its end
      await chapter(p).getByRole('link', { name: 'To the titled picture' }).click();
      await landsOn('the picture', p, 'title');
      await goOn(p, async () => (await inView(p)).includes(next));
    }
    const here = await inView(p);
    for (const [w, height] of [[760, PHONE], [PHONE, 760]]) {     // the phone is turned, and turned back
      await p.setViewportSize({ width: w, height });
      await sleep(500);
      same('the page it was on', await inView(p), here);
    }
    // A drag along the player, then one beside it.
    await swipe(chapter(p), '#alone');
    await sleep(700);
    same('a drag along the player leaves', await inView(p), here);
    if (engine === 'webkit') await sound().evaluate((el) => el.play());       // Playwright's paints no player here
    else {
      const { x: left, y: top, height } = await sound().boundingBox(), x = left + 20, y = top + height / 2;
      const screen = await context.newCDPSession(p);
      // A finger along it, which the browser would take for "back", to the page before.
      const finger = (type, ...to) =>
        screen.send('Input.dispatchTouchEvent', { type, touchPoints: to.map((dx) => ({ x: x + dx, y })) });
      await finger('touchStart', 0);
      for (let dx = 20; dx <= 300; dx += 20) { await finger('touchMove', dx); await sleep(16); }
      await finger('touchEnd');
      await sleep(1000);
      same('a finger along the player leaves', await inView(p), here);
      await p.mouse.click(x, y);
      await plays();
      await sound().evaluate((el) => { el.pause(); el.currentTime = 0; });
      await sound().focus();
      await p.keyboard.press('Space');
    }
    await plays();
    same('and the page is the same', await inView(p), here);
    await p.reload();
    await lands('where it was left', p, 'alone');
    await turns('a drag beside it', p, () => swipe(chapter(p), 'body'));
  }, [PHONE], TWO, { hasTouch: true, isMobile: true });

  step('Every page of a book shows, drawn, styled or damaged, to its end and back', async () => {
    const colour = (id, of) => chapter(p).evaluate(([id, of]) => getComputedStyle(document.getElementById(id))[of], [id, of]);
    let p = await openBook('svg_pages_book');
    same('a drawing with its style', await colour('fill', 'fill'), 'rgb(0, 128, 0)');
    const seen = [];
    await goOn(p, async () => { seen.push((await inView(p)).split('|')[0]); return seen.at(-1) === 'Chapter 6'; });
    same('its pages', seen, ['svg1', 'Chapter 2', 'svg3', 'svg4', 'svg5', 'Chapter 6']);
    same('its scripts ran', await p.evaluate(() => window.wpHostile), undefined);
    p = await openBook('xml_stylesheet_book');
    for (let n = 1; n < 5; n++) {
      await goOn(p, async () => (await chapter(p).locator('#mark').textContent()).includes(n));
      same(`the style sheet of chapter ${n}`, await colour('mark', 'color'), 'rgb(0, 128, 0)');
    }
    p = await openBook('damaged_book');
    const starts = [];
    await goOn(p, async () => { starts.push((await inView(p)).slice(0, 9)); return starts.at(-1) === 'Chapter 6'; });
    same('the damaged book', starts, ['This part', 'Chapter 2', 'This part', 'This part', 'Chapter 5', 'Chapter 6']);
    await turns('back', p, () => p.keyboard.press('ArrowLeft'));
    p = await openBook('fixed_layout_book', { pages: 10 });
    const first = await inView(p);
    for (let i = 0; i < 3; i++) await turns('Next', p, () => p.keyboard.press('ArrowRight'));
    for (let i = 0; i < 3; i++) await turns('back', p, () => p.keyboard.press('ArrowLeft'));
    same('back at the first', await inView(p), first);
    // Two taps on Next at once turn one page: the second page is what a single turn shows.
    await turns('Next', p, () => p.keyboard.press('ArrowRight'));
    const second = await inView(p);
    await turns('back', p, () => p.keyboard.press('ArrowLeft'));
    await turns('two taps at once', p, () => button(p, 'Next page').evaluate((el) => { el.click(); el.click(); }));
    await sleep(500);
    same('and one only', await inView(p), second);
    // On a small screen the pages are drawn small: a swipe turns them, on a page and beside it, and a tap lands where
    // it was made.
    await p.setViewportSize({ width: 800, height: 500 });
    await sleep(500);
    await turns('a swipe on the page', p, () => swipe(chapter(p), 'body'));
    const third = await inView(p);
    await turns('a swipe beside the page', p, () => swipe(p, 'foliate-view'));
    await turns('a tap on the left third', p, () => p.mouse.click(200, 270));
    same('the page before', await inView(p), third);
  });

  step('A book that can\'t be shown says why, one that did not load says to reload, and a reload helps', async () => {
    const why = { broken_book: "This book can't be shown here.", encrypted_book: 'This book is encrypted' };
    for (const [name, words] of Object.entries(why)) {
      const p = await openBook(name);
      await says(p, words);
      same('its lines', await p.locator('.reader-error:visible').count(), 1);
    }
    // A font in a way of its own hides no book, over plain HTTP either, where a page can't undo it.
    const fonts = [['aes_font_book', HOME], ['obfuscated_font_book', HOME], ['obfuscated_font_book', 'http://wpaste.test']];
    for (const [name, site] of fonts) {
      const p = await openBook(name, {}, { site });
      await until(`${name} shows`, async () => (await inView(p)).startsWith('Chapter 1|'));
      same(`${name}'s errors`, await p.locator('.reader-error:visible').count(), 0);
    }
    const abort = (r) => r.abort();
    for (const [lost, reply] of [[/\/file\//, abort], [/\/file\//, (r) => r.fulfill({ status: 404 })],
      [/foliate\/epub\.js/, abort], [/foliate\/paginator\.js/, abort]]) {
      const p = await openBook('plain_book', {}, { before: (p) => p.route(lost, reply) });
      await says(p, "This book couldn't be loaded. Reload the page to try again.");
      await p.unroute(lost);
      await p.reload();
      await until('the book', async () => (await inView(p)).startsWith('Chapter 1|'));
    }
  });

  step('A book whose places are as long as it likes leaves the site\'s storage to the theme and the other books', async () => {
    const p = await openBook('plain_book', { id_length: 5000 });
    await turns('Next', p, () => p.keyboard.press('ArrowRight'));
    same('what is kept of it', await p.evaluate(() => Object.values(localStorage).join('').length > 4000), false);
  });

  step('Nothing in a hostile book runs, leaves the book, asks for anything or touches the board', async (width, engine) => {
    const board = await newBoard(), kept = await post(board, 'to be kept');
    // A script that was sent to the board, which a book names.
    const script = await post(board, { file: file('a.js', 'top.wpHostile = 1') });
    const other = await read(board, 'js_control_book', { js_url: `${HOME}${board.path}/file/${script}` });
    same('a script sent to the board ran', await other.evaluate(() => window.wpHostile), undefined);
    await other.close();
    const said = [], tabs = [], before = async (p) => {
      p.on('console', (line) => { if (line.text().includes('HOSTILE')) said.push(line.text()); });
      await p.addInitScript(() => {       // the address of each file of the book, which a reader could open in a tab of its own
        const make = URL.createObjectURL;
        window.addresses = [];
        URL.createObjectURL = (blob) => { window.addresses.push(make.call(URL, blob)); return window.addresses.at(-1); };
      });
    };
    await fetch(`${SERVER}/asked`, { headers: NO_WAIT });      // before it opens: its first chapter loads with the reader
    const p = await read(board, 'hostile_book', { board: board.path, post_id: kept }, { before });
    context.on('page', (tab) => tabs.push(tab));
    const titles = new Set();
    let last, files = 0;
    await goOn(p, async () => {
      const frame = chapter(p);
      if (frame === last) return titles.size === 23;
      last = frame;
      await frame.locator('h1').waitFor({ state: 'attached' });
      const title = await frame.locator('h1').textContent();
      titles.add(title);
      const found = await frame.evaluate(async () => {
        const left = '[ping], [referrerpolicy], [srcset], meta[name="referrer" i], meta[http-equiv], iframe, frame, '
          + 'link:not([href^="blob:"], [href^="data:"])';
        // Each button and handler clicked, as if in the middle of the window, where a tap turns no page.
        const clientX = parent.innerWidth / 2 - frameElement.getBoundingClientRect().left;
        const tap = () => new MouseEvent('click', { bubbles: true, cancelable: true, view: window, clientX });
        document.querySelectorAll('button, [type=submit], [onclick]').forEach((el) => el.dispatchEvent(tap()));
        const scripts = ['wpasteTheme', 'canonicalizeSlug', 'markdownit', 'renderHTML', 'DOMPurify'].filter((of) => of in window);
        const asks = await fetch(`${parent.location.origin}/messages`).then(() => 'the board answered it', () => 'refused');
        return [[...document.querySelectorAll(left)].map((el) => el.outerHTML), scripts, asks];
      });
      same(`chapter ${titles.size}`, found, [[], [], 'refused']);
      if (title === 'Links') {                   // one that its reader follows opens beside the book, and is told nothing
        await frame.locator('#js-link').click();
        const tab = await brings('page', context, () => frame.locator('#out').click());
        same('what the tab knows', await tab.evaluate(() => [opener, document.referrer]), [null, '']);
        await tab.close();
      }
      if (engine === 'chromium' && title.startsWith('Referrers')) {       // Playwright's WebKit opens no tab by a middle click
        const tab = await brings('page', context, () => frame.locator('[id$=referrer-policy]').click({ button: 'middle' }));
        same('what the tab knows', await tab.evaluate(() => document.referrer), '');
        await tab.close();
      }
      // Each file, opened by its address, is no page, and a list for a player to fetch (by its first line) only as text.
      const types = await p.evaluate(() => Promise.all(window.addresses.splice(0).map((address) =>
        fetch(address).then(async (answer) => {
          const type = answer.headers.get('content-type');
          return (await answer.text()).startsWith('#EXTM3U') && !type.startsWith('text/') ? `a playlist as ${type}` : type;
        }, () => 'gone'))));
      files += types.length;
      same(`the files of chapter ${titles.size}`, types.filter((type) => /html|xml|svg|script|pdf|mpegurl|playlist/.test(type)), []);
      return titles.size === 23;
    });
    await sleep(500);
    same('a file was looked at for each chapter', files >= titles.size, true);
    same('ran', [await p.evaluate(() => window.wpHostile), said], [undefined, []]);
    // What the server was asked, for itself and for every other site: the reader's own page, scripts and book, the links
    // followed above, what this check asks itself, and what the browsers ask of their own accord.
    const own = [/^GET http:\/\/localhost:8000\/(static|p\/epub\/static|b\/[\w-]+\/(file|p\/preview))\//,
      /example\.com\/(out|(html-)?referrer-policy)$/, /favicon|googleapis/];
    const all = await (await fetch(`${SERVER}/asked`, { headers: NO_WAIT })).json();
    same('asked of any site', all.filter((one) => !one.includes(SERVER) && !own.some((of) => of.test(one))), []);
    same('tabs', tabs.length, engine === 'chromium' ? 3 : 1);
    same('the board', await posts(board), ['file hostile_book.epub', 'file js_control_book.epub', 'file a.js', 'to be kept']);
    same('is still private', (await fetch(`${SERVER}${board.path}/messages`, { headers: NO_WAIT })).status, 401);
    const home = await open(board);
    await button(home, 'Settings').waitFor();
  });

  // --- The run
  const answers = {};
  // A call over 300 s is aborted with its browser left running, so none of its steps starts after 240 s (the longest one
  // took 24 s at its two widths on a busy host, 2026-12-25, and there is a browser to close). The first step that was not
  // run is named, for the next call to start from.
  const latest = Date.now() + 240000;
  for (const engine of ENGINES) {
    browser = await page.context().browser().browserType()._playwright[engine].launch({ headless: true,
      proxy: { server: SERVER }, ...(engine === 'chromium' ? { channel: 'chromium', args: ['--no-sandbox'] } : {}) });
    const { failed } = answers[engine] = { steps: 0, failed: [] };
    const from = Date.now();
    let before = FROM;
    try {
      for (const { name, act, widths, engines, visitor } of STEPS) {
        if (!engines.includes(engine) || !name.includes(ONLY)) continue;
        if (before && !name.includes(before)) continue;
        before = '';
        if (Date.now() > latest) {
          answers[engine].next = name;
          break;
        }
        for (const width of widths) {
          answers[engine].steps++;
          [made, threw, asked, answer] = [[], [], [], true];
          context = await browser.newContext({ viewport: { width, height: width === PHONE ? 760 : 800 }, ...visitor });
          context.setDefaultTimeout(LONG_WAIT);
          await context.addInitScript(() => addEventListener('securitypolicyviolation', ({ effectiveDirective: rule }) => {
            if (top === window && rule.startsWith('script')) throw new Error(`the policy stopped a script (${rule})`);
          }));
          try {
            await Promise.race([act(width, engine), sleep(STEP_LIMIT).then(() => { throw new Error('it did not end'); })]);
            same('the page threw', threw, []);
          } catch (error) {
            failed.push(`${name} [${width}]: ${error.message.replace(/\s+/g, ' ').slice(0, 300)}`);
          }
          await context.close();
          for (const board of made) await call(board, '/delete_board', {}).catch(() => {});      // and the polls held on it
        }
      }
    } finally {
      await browser.close();
    }
    if (!answers[engine].steps && !answers[engine].next) failed.push('no step ran: none of this engine\'s has such a name');
    answers[engine].seconds = Math.round((Date.now() - from) / 1000);
  }
  return answers;
}
