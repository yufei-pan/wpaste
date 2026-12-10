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
