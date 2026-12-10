'''A long board's page loads fast: the page fetches its list as soon as its script runs, and the list carries its own
clock, so the first cards wait for neither window.onload nor a /last-update round trip. The browser side is checked by
whole statements (no test runs the page's scripts; the browser checks are by hand).'''
import app as wpaste
from conftest import code_lines, new_board


# --- the list starts at once ------------------------------------------------------------------------------------
def test_the_list_carries_the_boards_clock(client):
    client.post('/message', data={'message': 'one'})
    answer = client.get('/messages').get_json()
    assert answer['last_update'] == client.get('/last-update').get_json()['last_update']
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'two'})
    answer = client.get(f'/b/{slug}/messages').get_json()
    assert answer['last_update'] == client.get(f'/b/{slug}/last-update').get_json()['last_update']
    assert answer['last_update'] == wpaste.boards.state(slug).last_update


def test_the_lists_clock_is_read_before_the_list_is_built(client, monkeypatch):
    '''A post that lands while the list is built is not in it, and the clock the list carries is the one before that
    post, so the page's next poll finds the clock moved and fetches the list again (read after the build, the page
    would keep a list without the post until something else changed).'''
    client.post('/message', data={'message': 'before'})
    real = wpaste.live_rows

    def a_post_lands_meanwhile(state):
        rows = real(state)
        wpaste.store_paste(state, 'landed meanwhile')
        return rows

    monkeypatch.setattr(wpaste, 'live_rows', a_post_lands_meanwhile)
    before = wpaste.default_board.last_update
    answer = client.get('/messages').get_json()
    assert [m['content'] for m in answer['messages']] == ['before']
    assert answer['last_update'] == before
    assert client.get('/last-update').get_json()['last_update'] != answer['last_update']


def test_the_first_poll_fetches_the_list_at_once(client):
    '''The page polls as soon as its script runs, not at window.onload (which waits for every file the page loads),
    and while nothing has been drawn (lastKnownUpdate is 0: the first poll, or one after a first list that failed) a
    poll fetches the list itself, no /last-update first. The clock drawn is the one the list carries, set where the
    list is drawn; the live dot pulses there too.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert not [line for line in scripts if 'window.onload' in line]
    assert scripts[-2:] == ['if (BOARD_LOCKED) renderLocked(); else applyPermUI();', 'checkForUpdates();']
    start = scripts.index('async function pollOnce() {')
    assert scripts[start:start + 6] == [
        'async function pollOnce() {', 'if (lastKnownUpdate === 0) {', 'await fetchMessages();', 'return;', '}',
        'let response;']
    assert [line for line in scripts if 'lastKnownUpdate' in line] == [
        'let lastKnownUpdate = 0;', 'if (lastKnownUpdate === 0) {', 'if (data.last_update === lastKnownUpdate) return;',
        'lastKnownUpdate = result.last_update;']
    start = scripts.index('renderMessages(result.messages);')
    assert scripts[start:start + 4] == [
        'renderMessages(result.messages);', 'lastKnownUpdate = result.last_update;', 'pulseLive();', '}']
    # A first list that answers says the server is live, as a poll of the clock does.
    start = scripts.index('result = await response.json();', scripts.index('async function fetchMessages() {'))
    assert scripts[start:start + 6] == [
        'result = await response.json();', '} catch (e) {', "setConnState('error', 'bad response');", 'return;', '}',
        "setConnState('live');"]


# --- the first screenful first, the rest in chunks ---------------------------------------------------------------
def test_a_list_is_drawn_from_the_top_its_first_cards_at_once_and_the_rest_a_chunk_at_a_time(client):
    '''renderMessages removes the cards gone from the list, then draws the list from the top: the first FIRST_CARDS new
    cards at once, then, after each frame the browser draws, a chunk of about CHUNK_MS, so the first cards show without
    waiting for the rest and no chunk holds the page for long. A card already built is only put in place (with its
    buttons and Delete as of this list), so a list that comes while another is drawn replaces it and starts again from
    the top: what ends up drawn is what drawing it whole would draw, in its order, and no card is built twice. Like
    any draw of the list, a chunk waits while an action button's hold is open; the board cleared for its locked panel
    ends the drawing.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert 'const FIRST_CARDS = 12;' in scripts and 'const CHUNK_MS = 30;' in scripts
    assert [line for line in scripts if 'drawing' in line and 'drawing.' not in line] == [
        'let drawing = null;', 'drawing = null;', 'drawing = { list: list, at: 0, next: messagesDiv.firstChild,',
        'if (!drawCards(drawing, FIRST_CARDS, Infinity)) drawRest(drawing);', 'drawing = null;',
        'if (drawing !== state || drawCards(state, Infinity, CHUNK_MS)) return;']
    start = scripts.index('function renderMessages(list) {')
    assert scripts[start:start + 13] == [
        'function renderMessages(list) {',
        "const messagesDiv = document.getElementById('messages');",
        'const live = new Set(list.map((m) => m.id));',
        'for (const [id, entry] of renderedMessages) {',
        'if (!live.has(id)) {',
        'entry.el.remove();',
        'renderedMessages.delete(id);',
        '}',
        '}',
        'drawing = { list: list, at: 0, next: messagesDiv.firstChild,',
        "deleteDisplay: canDelete() ? '' : 'none' };",
        'if (!drawCards(drawing, FIRST_CARDS, Infinity)) drawRest(drawing);',
        '}',
    ]
    start = scripts.index('function drawCards(state, cards, ms) {')
    assert scripts[start:start + 29] == [
        'function drawCards(state, cards, ms) {',
        "const messagesDiv = document.getElementById('messages');",
        'const end = performance.now() + ms;',
        'while (state.at < state.list.length) {',
        'const message = state.list[state.at];',
        'let entry = renderedMessages.get(message.id);',
        'if (!entry) {',
        'if (cards === 0 || performance.now() >= end) return false;',
        'entry = buildMessage(message);',
        'renderedMessages.set(message.id, entry);',
        'cards--;',
        '} else {',
        'const key = JSON.stringify(message.buttons || []);',
        'if (key !== entry.buttonsKey) {',
        'drawPluginButtons(entry.pluginButtons, message);',
        'entry.buttonsKey = key;',
        '}',
        '}',
        'entry.deleteButton.style.display = state.deleteDisplay;',
        'if (entry.el === state.next) {',
        'state.next = state.next.nextSibling;',
        '} else {',
        'messagesDiv.insertBefore(entry.el, state.next);',
        '}',
        'state.at++;',
        '}',
        'drawing = null;',
        'return true;',
        '}',
    ]
    start = scripts.index('async function drawRest(state) {')
    assert scripts[start:start + 10] == [
        'async function drawRest(state) {',
        'for (;;) {',
        'await afterNextFrame();',
        'await actionHoldsEnded();',
        'if (drawing !== state || drawCards(state, Infinity, CHUNK_MS)) return;',
        '}',
        '}',
        'function afterNextFrame() {',
        'return new Promise((resolve) => requestAnimationFrame(() => setTimeout(resolve, 0)));',
        '}',
    ]
    start = scripts.index('function clearMessages() {')
    assert scripts[start:start + 5] == [
        'function clearMessages() {', 'drawing = null;', 'renderedMessages.clear();',
        "document.getElementById('messages').innerHTML = '';", '}']


# --- one date formatter ------------------------------------------------------------------------------------------
def test_one_date_formatter_gives_every_cards_time(client):
    '''A card's time comes from one Intl.DateTimeFormat made once, with the options toLocaleString was given (the same
    text: toLocaleString makes such a formatter on every call, 18.5 ms over 477 cards on the largest board, 0.4 ms
    with one formatter).'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert not [line for line in scripts if 'toLocaleString(' in line]
    assert [line for line in scripts if 'DateTimeFormat' in line or 'CARD_TIME' in line] == [
        "const CARD_TIME = new Intl.DateTimeFormat([], { dateStyle: 'medium', timeStyle: 'short' });",
        'timeTag.textContent = CARD_TIME.format(new Date(message.timestamp * 1000));']


# --- no forced layout ---------------------------------------------------------------------------------------------
LAYOUT_READS = ('offsetWidth', 'offsetHeight', 'offsetTop', 'offsetLeft', 'offsetParent', 'clientWidth', 'clientHeight',
                'clientTop', 'clientLeft', 'scrollWidth', 'scrollHeight', 'scrollTop', 'scrollLeft',
                'getBoundingClientRect', 'getClientRects', 'getComputedStyle', 'innerText', 'scrollIntoView', 'scrollTo',
                'scrollBy', 'focus()')


def test_the_live_dot_restarts_its_pulse_across_a_frame(client):
    '''pulseLive restarts the dot's animation by taking its class off and putting it back after the next frame, never
    by reading the layout (a read right after a long list goes in made the browser lay out the whole page then: 121 ms
    of the 420 ms to the first cards on the largest board). Nothing else in the page's script reads the layout either
    (focus() moves the focus back after a copy, never inside the list's drawing).'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index('function pulseLive() {')
    assert scripts[start:start + 6] == [
        'function pulseLive() {', "const el = document.getElementById('liveDot');", 'if (!el) return;',
        "el.classList.remove('pulse');", "afterNextFrame().then(() => el.classList.add('pulse'));", '}']
    reads = [line for line in scripts if any(name in line for name in LAYOUT_READS)]
    assert reads == ['if (previous && previous.focus) previous.focus();', 'if (focusable) focusable.focus();']
