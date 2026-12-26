'''A long board's page loads fast: the page fetches its list as soon as its script runs, and the list carries its own
clock, so the first cards wait for neither window.onload nor a /last-update round trip. The browser side is checked by
whole statements (no test runs the page's scripts; the browser checks are by hand).'''
from collections import Counter
import gzip
import hashlib
import os
import re
import shutil
import unicodedata

import flask
import pytest

import app as wpaste
from boards import PERMS, can
from conftest import DROPPED_LINE, LINKED_LINE, POLL_LINE, ROOT, code_lines, new_board


# --- the list starts at once ------------------------------------------------------------------------------------
def test_the_list_carries_the_boards_clock(client):
    # The first request that takes the plugins loads them and moves every board's clock (get_messages reads the clock
    # first, then takes them): warmed here, so the test holds on its own and not only after another test has loaded them.
    client.get('/last-update')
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
    and while no whole list has been handed over (lastKnownUpdate is 0: the first poll, one after a first whole list
    that failed, or one after a login in another tab cleared it) a poll fetches the list itself, no /last-update
    first. The clock drawn is the one the list carries, set where the list is drawn; the live dot pulses there too.

    The first poll, with no card drawn yet, asks for the newest FIRST_CARDS posts (?limit) and the whole list together,
    the short one first and not waited for (test_the_two_lists_of_the_first_poll): the clock and the pulse are the whole
    list's alone, so a poll after a short list alone still fetches the whole one; every later fetch is a whole list.
    Where the server holds polls, the first whole list handed over asks for the next poll at once (pollAgain), so the
    first hold starts as the list is drawn and not at the first tick, up to 5 s after the load
    (test_the_first_hold_starts_when_the_first_whole_list_is_drawn).'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert not [line for line in scripts if 'window.onload' in line]
    assert scripts[-2:] == ['if (BOARD_LOCKED) renderLocked(); else applyPermUI();', 'checkForUpdates();']
    # The polls are started as the script runs: with no timer the page draws no post (fetchMessages' `dropped`).
    start = scripts.index('function startPolling() {')
    assert scripts[start:start + 5] == ['function startPolling() {', 'stopPolling();', TICK, '}', 'startPolling();']
    start = scripts.index('async function pollOnce() {')
    assert scripts[start:start + 9] == [
        'async function pollOnce() {', 'if (lastKnownUpdate === 0) {', 'if (actionHolds.size) return;',
        'if (renderedMessages.size === 0) fetchMessages(FIRST_CARDS);', 'await fetchMessages();', FIRST_HOLD, 'return;',
        '}', 'let response;']
    # (The held poll's request names the clock it drew, and is pinned with the held polls, below.)
    assert [line for line in scripts if 'lastKnownUpdate' in line and line != POLL_LINE] == [
        'let lastKnownUpdate = 0;', 'if (lastKnownUpdate === 0) {', FIRST_HOLD,
        'if (data.last_update === lastKnownUpdate) return;',
        CLEAR_CLOCK,                                  # the storage handler's (a login in another tab, below)
        DROPPED_LINE,
        'lastKnownUpdate = result.last_update;']
    start = scripts.index('async function fetchMessages(limit) {')
    assert "response = await fetchFresh(api(limit ? '/messages?limit=' + limit : '/messages'), LIST_TIMEOUT);" in \
        scripts[start:start + 6]
    start = scripts.index('await actionHoldsEnded();', start)
    assert scripts[start:start + 9] == [
        'await actionHoldsEnded();', 'if (dropped()) return;', 'takeBoardState(result);',
        'applyPermUI();', 'renderMessages(result.messages);', 'if (limit) return;',
        'lastKnownUpdate = result.last_update;', 'pulseLive();', '}']
    assert [line for line in scripts if 'fetchMessages(' in line and 'FIRST_CARDS' in line] == [
        'if (renderedMessages.size === 0) fetchMessages(FIRST_CARDS);']
    # A first list that answers says the server is live, as a poll of the clock does.
    start = scripts.index('result = await response.json();', scripts.index('async function fetchMessages(limit) {'))
    assert scripts[start:start + 8] == [
        'result = await response.json();', '} catch (e) {', 'if (dropped()) return;',
        "setConnState('error', 'bad response');", 'return;', '}', 'if (dropped()) return;', "setConnState('live');"]


def test_the_two_lists_of_the_first_poll(client):
    '''What either answer of the first poll's two lists does is decided where it lands, in fetchMessages (no test runs
    the page's scripts: whole statements, and the browser checks by hand). Pinned here, the whole of fetchMessages:

    - Each answer is dropped (`dropped`: nothing drawn, taken into the page's state or said by the live dot) once it
      can no longer change the page: a short list's once a whole list was handed over (a failure of the short one then
      changes nothing the whole one doesn't), any list's once a 401 has locked the page (stopPolling clears pollTimer:
      a 401 calls it, and startPolling just before it sets the timer anew, so it stays null only from a 401 until a
      login): a late 200 would otherwise draw cards and unlock the page (takeBoardState) while no poll runs, and a
      list's, the short one's too, once a newer whole list was asked for (`mine` against `listSeq`: a tab asks for its
      list again when another tab logs in, and the answer of one fetched before the browser had the cookie, drawn logged
      out, must not land after it; a short list takes the number of the whole list sent with it, `listSeq + 1`, so the
      whole list asked for after them drops both: a short list that stalled and landed after it drew twelve cards in
      place of the whole list's). The check follows
      each wait of a list answer that can still change the page (the fetch, its body, the holds), a failure of each
      too; the 401's takeDenial has none after it, as a 401 that is not dropped locks the page whatever came before it
      (a short list's after a whole list was handed over is dropped, and the next poll's own 401 stops the poll).
    - The short list sets neither the clock nor the pulse (`if (limit) return;`).

    The poll's own window, where the two lists start (the short one with no `await`, so that a short request that
    stalls holds no poll for up to LIST_TIMEOUT though the whole list is drawn; no list fetched during an action
    button's hold, as no later poll does: a card of a short list may carry a button and the hold's end polls again), is
    pinned by test_the_first_poll_fetches_the_list_at_once; here only that no `await first` is left.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert not [line for line in scripts if 'await first' in line or 'const first' in line]
    assert [line for line in scripts if 'stopPolling()' in line] == [
        'function stopPolling() {', 'stopPolling();', 'stopPolling();', 'stopPolling();']      # a 401's two, startPolling's
    assert [line for line in scripts if 'pollTimer' in line] == [
        'let pollTimer = null;', 'if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }', 'if (!pollTimer) return;',
        '} while (pollAgain && pollTimer);', TICK,
        'if (!document.hidden && pollTimer) checkForUpdates();', ONLINE,
        "window.addEventListener('offline', function() {"
        " if (pollTimer) setConnState('offline', 'browser is offline'); });",
        DROPPED_LINE, 'if (pollTimer) checkForUpdates();']
    start = scripts.index('async function fetchMessages(limit) {')
    assert scripts[start:start + 39] == [
        'async function fetchMessages(limit) {',
        MINE_LINE,
        DROPPED_LINE,
        'let response;',
        'try {',
        "response = await fetchFresh(api(limit ? '/messages?limit=' + limit : '/messages'), LIST_TIMEOUT);",
        '} catch (e) {',
        'if (dropped()) return;',
        'markFetchError(e);',
        'return;',
        '}',
        'if (dropped()) return;',
        'if (response.status === 401) {',
        'stopPolling();',
        'await takeDenial(response);',
        "setConnState('locked');",
        'renderLocked();',
        'return;',
        '}',
        'if (!response.ok) { markHttpError(response.status); return; }',
        'let result;',
        'try {',
        'result = await response.json();',
        '} catch (e) {',
        'if (dropped()) return;',
        "setConnState('error', 'bad response');",
        'return;',
        '}',
        'if (dropped()) return;',
        "setConnState('live');",
        'await actionHoldsEnded();',
        'if (dropped()) return;',
        'takeBoardState(result);',
        'applyPermUI();',
        'renderMessages(result.messages);',
        'if (limit) return;',
        'lastKnownUpdate = result.last_update;',
        'pulseLive();',
        '}',
    ]


def test_a_poll_asked_for_during_a_poll_runs_once_more(client):
    '''checkForUpdates folds its callers (a post's refresh, a hold's end, the timer, the tab shown again) into one poll
    in flight and at most one more: a call that finds a poll running asks for the one more (`pollAgain`), and the loop
    runs it when the poll in flight is done (do ... while), while the board is still polled (pollTimer, which a 401
    clears and a login sets again: the loop sends nothing more once a 401 has stopped it). Without either,
    a refresh asked for during a poll (the visitor's own post, which the poll in flight may have missed) waits for the
    timer, 5 s later. A check of whole statements, as the page's scripts are not run here.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index('async function checkForUpdates() {')
    assert scripts[start:start + 13] == [
        'async function checkForUpdates() {',
        'if (pollBusy) { pollAgain = true; return; }',
        'pollBusy = true;',
        'try {',
        'do {',
        'pollAgain = false;',
        'await pollOnce();',
        '} while (pollAgain && pollTimer);',
        '} finally {',
        'pollBusy = false;',
        '}',
        '}',
        'async function pollOnce() {']


# --- held polls -----------------------------------------------------------------------------------------------------
FIRST_HOLD = 'if (WAIT_MAX > 0 && lastKnownUpdate !== 0) pollAgain = true;'
REARM = 'if (wait && rearm) { rearm = false; pollAgain = true; }'
TICK = 'pollTimer = setInterval(function() { rearm = true; checkForUpdates(); }, POLL_INTERVAL);'
WAIT = "const wait = WAIT_MAX > 0 && !waitFailed && !justShown && !document.hidden && connState === 'live';"
JUST_SHOWN = 'if (justShown) { justShown = false; pollAgain = WAIT_MAX > 0; }'
ONLINE = ("window.addEventListener('online', "
          "function() { endWait(); waitFailed = false; if (pollTimer) checkForUpdates(); });")
MINE_LINE = 'const mine = limit ? listSeq + 1 : ++listSeq;'
STORAGE_GUARD = 'if (!BOARD || e.key !== LOGIN_KEY + BOARD) return;'
CLEAR_CLOCK = 'lastKnownUpdate = 0;'


def test_a_visible_tab_whose_last_poll_answered_asks_the_server_to_hold_its_poll(client):
    '''The page asks the server to hold its poll of the clock (?wait=, the clock it drew) only when the server says it
    holds polls (data-wait on body, in s: WAIT_MAX, in ms, is 0 without it, so a server with no slots gets plain polls
    and its offline dot still shows after POLL_TIMEOUT), from a tab that is shown (a hidden tab's held poll would hold a
    server slot and a connection for a page nobody looks at, and iOS freezes such a page mid-request), and whose last
    poll answered (connState 'live': after a failure the next poll is plain, so the dot reads live as soon as the server
    answers, not after a hold), unless a held poll was cut on the way (waitFailed) or the tab was shown a moment ago
    (justShown: its connection may have died while it slept, and a held poll finds that out only after 29 s). A held poll's deadline is the hold
    and a plain poll's together (29 s): a hung server then reads as offline only after it. A check of whole statements,
    as the page's scripts are not run here.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert 'const WAIT_MAX = (Number(document.body.dataset.wait) || 0) * 1000;' in scripts
    assert WAIT in scripts and POLL_LINE in scripts
    start = scripts.index('function setConnState(state, detail) {')
    assert scripts[start + 1] == 'connState = state;'
    assert [line for line in scripts if 'connState' in line] == [
        "let connState = 'connecting';", 'connState = state;', WAIT]


def test_a_held_poll_cut_on_the_way_turns_the_tab_to_plain_polls_until_shown_or_online(client):
    '''A held poll that fails after more than POLL_TIMEOUT (when a plain poll would have answered or failed), by a
    network error, its deadline or a 5xx, may have been cut by the path (a proxy's response timeout under the hold): the
    tab turns to plain polls (waitFailed) and polls again at once, plainly, which tells whether the server is there; the
    dot is left as it was. A poll the page ended itself (endWait, its own signal's reason) ends quietly. A failure
    within POLL_TIMEOUT is today's (markFetchError, markHttpError). The tab asks to hold again once it is shown again or
    back online (or reloaded): nothing else clears waitFailed. A check of whole statements, as the page's scripts are
    not run here.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index(POLL_LINE) - 1
    assert scripts[start - 6:start] == [
        WAIT, JUST_SHOWN, 'const ctrl = new AbortController();', 'const sent = Date.now();',
        'const held = () => wait && Date.now() - sent > POLL_TIMEOUT;', 'if (wait) waitCtrl = ctrl;']
    assert scripts[start:start + 14] == [
        'try {', POLL_LINE,
        '} catch (e) {',
        "if (ctrl.signal.reason === 'ended') return;",
        'if (held()) { waitFailed = true; pollAgain = true; return; }',
        'markFetchError(e);',
        'return;',
        '} finally {',
        'waitCtrl = null;',
        '}',
        'if (response.status >= 500 && held()) { waitFailed = true; pollAgain = true; return; }',
        'if (response.status === 401) {',
        'stopPolling();',
        'await takeDenial(response);']
    start = scripts.index("document.addEventListener('visibilitychange', function() {")
    assert scripts[start:start + 7] == [
        "document.addEventListener('visibilitychange', function() {", 'endWait();', 'waitFailed = false;',
        'justShown = !document.hidden;',
        'if (!document.hidden && pollTimer) checkForUpdates();', '});', ONLINE]
    assert [line for line in scripts if 'waitFailed =' in line] == [
        'let waitFailed = false;',
        'if (held()) { waitFailed = true; pollAgain = true; return; }',
        'if (response.status >= 500 && held()) { waitFailed = true; pollAgain = true; return; }',
        'waitFailed = false;', ONLINE]


def test_the_first_hold_starts_when_the_first_whole_list_is_drawn(client):
    '''Where the server holds polls (WAIT_MAX > 0), the first whole list handed over (lastKnownUpdate is no longer 0)
    asks for the next poll at once (pollAgain), which is held (in a shown tab): the first hold starts as the list is
    drawn, not at the first tick, up to 5 s after the load, during which a post would show only at the tick. A first
    list that failed (lastKnownUpdate still 0) asks for nothing: the next tick fetches it again. Where the server holds
    none, no extra poll goes. A check of whole statements, as the page's scripts are not run here.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index('await fetchMessages();', scripts.index('async function pollOnce() {'))
    assert scripts[start:start + 3] == ['await fetchMessages();', FIRST_HOLD, 'return;']
    assert [line for line in scripts if 'pollAgain = true' in line] == [
        'if (pollBusy) { pollAgain = true; return; }', FIRST_HOLD,
        'if (held()) { waitFailed = true; pollAgain = true; return; }',
        'if (response.status >= 500 && held()) { waitFailed = true; pollAgain = true; return; }', REARM]


def test_a_change_a_held_poll_brought_is_followed_by_a_hold_at_once_the_first_in_each_tick(client):
    '''After a held poll brings a change, the next held poll goes at once, once in each tick: the tick sets `rearm`, the
    first change a held poll brings in it takes it (and asks for the next poll, pollAgain), so a post and its follow-up
    both show at once, and a board that changes all the time costs a tab two to three lists per tick, never one per
    change. It follows the check of an action button's hold (a poll during one fetches no list, and asks for none
    again), and a poll the page sent plain (a hidden tab, after a failure) asks for nothing: it waits for the tick. A
    poll the server answered at once for want of a slot was sent as a held one (`wait` is true for a tab that is shown,
    live and not cut whenever the server says it holds polls, and nothing in the answer tells a held poll from one
    answered at once), so a change it brings takes the tick's re-arm like any, once in each tick, and one that brings
    none asks for nothing: no spin. rearm starts true: a post right after the load shows at once, and the change after
    it too. A check of whole statements, as the page's scripts are not run here.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert [line for line in scripts if 'rearm' in line] == ['let rearm = true;', REARM, TICK]
    start = scripts.index("setConnState('live');", scripts.index('async function pollOnce() {'))
    assert scripts[start:start + 6] == [
        "setConnState('live');", 'if (data.last_update === lastKnownUpdate) return;', 'if (actionHolds.size) return;',
        REARM, 'await fetchMessages();', '}']


def test_the_page_ends_its_held_poll_by_its_own_signal(client):
    '''On hide, show and online, on a login in another tab, and after a POST that got no answer, the page ends the held
    poll in flight by the reason it hands its own controller (\'ended\'), and pollOnce tells that end by the signal it
    handed in, never by an error's name: a hidden tab holds no poll, a shown one's may be dead (a frozen page, a
    connection that broke), and one held at the clock before a login is held on a list drawn logged out. The held poll's
    controller is the page's, handed to fetchFresh (whose idle deadline aborts the same one), set only while a held poll
    is in flight. A check of whole statements, as the page's scripts are not run here.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index('function endWait() {')
    assert scripts[start:start + 3] == ['function endWait() {', "if (waitCtrl) waitCtrl.abort('ended');", '}']
    assert [line for line in scripts if 'waitCtrl =' in line] == [
        'let waitCtrl = null;', 'if (wait) waitCtrl = ctrl;', 'waitCtrl = null;']
    assert scripts[scripts.index('waitCtrl = null;') - 1] == '} finally {'
    assert 'async function fetchFresh(url, ms, ctrl = new AbortController()) {' in scripts
    # Its callers: a POST that got no answer (lookAfresh, pinned in test_send_and_link), hide and show, online, and a
    # login in another tab (the storage handler, pinned with the login's).
    assert [line for line in scripts if 'endWait()' in line] == [
        'function endWait() {', 'endWait();', 'endWait();', ONLINE, 'endWait();']


def test_a_login_in_another_tab_fetches_the_list_again_and_the_older_answer_draws_nothing(client):
    '''A login moves the board's clock before the browser has the session cookie it answers with, so a tab whose held
    poll answered at once fetched its list without the cookie, drew it logged out, and its next held poll, at the same
    clock, held on it (measured 2026-12-15 before this: 1 of 20 tabs under CPU load in Chromium, 10 of 10 in each engine
    with the login's answer held back 300 ms; CLAUDE.md, Live updates, has the runs). The page fixes it where it knows:
    the tab that logs in writes a localStorage key of the board once its login answer is in (announceLogin: the cookie
    is stored by then), and another tab of that board, on the `storage` event, starts its polls (a 401 may have stopped
    them), ends its held poll, clears the clock it drew, fetches its list again and asks afresh. That fetch is a newer
    whole-list request than any still on its way,
    and an older one's answer draws nothing (`mine` against `listSeq` in `dropped`: a stale list landing after it would
    otherwise draw logged out over it); a short list takes the number of the whole list sent with it, so the first
    poll's two lists drop together, and a first short list that lands after it draws nothing either. The
    clock is cleared because the page's own rule fetches the list itself, at each tick, until one whole list has been
    handed over (the first poll's rule): were it kept, a fetch that failed would leave the list drawn logged out
    standing until the board's next change (measured 2026-12-15 in Chromium 160 and WebKit 27.2, with every list request
    that carried the cookie failed for 3 s: 3 of 3 tabs logged out for 35 s before, logged in by the next tick after).
    Only the login writes the key (a setup moves no clock, and a logout revokes the session on the server before the
    clock moves), the tab that wrote it gets no event of its own, a tab locked by a 401 opens too, and with storage
    blocked nothing is written. A check of whole statements, as the page's scripts are not run
    here.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert [line for line in scripts if 'listSeq' in line] == [
        'let listSeq = 0;', MINE_LINE, DROPPED_LINE]
    start = scripts.index("const LOGIN_KEY = 'wpaste-login:';")
    assert scripts[start:start + 12] == [
        "const LOGIN_KEY = 'wpaste-login:';", "window.addEventListener('storage', function(e) {", STORAGE_GUARD,
        'drawLoggedIn();', '});', 'function drawLoggedIn() {', 'startPolling();',
        'endWait();', CLEAR_CLOCK, 'fetchMessages();', 'checkForUpdates();', '}']
    assert [line for line in scripts if "addEventListener('storage'" in line] == [
        "window.addEventListener('storage', function(e) {"]
    start = scripts.index('function announceLogin(slug) {')
    assert scripts[start:start + 3] == [
        'function announceLogin(slug) {',
        "try { localStorage.setItem(LOGIN_KEY + slug, String(Date.now())); } catch (e) { /* storage blocked */ }", '}']
    assert [line for line in scripts if 'LOGIN_KEY' in line or 'announceLogin' in line] == [
        "const LOGIN_KEY = 'wpaste-login:';", STORAGE_GUARD, 'function announceLogin(slug) {',
        "try { localStorage.setItem(LOGIN_KEY + slug, String(Date.now())); } catch (e) { /* storage blocked */ }",
        'announceLogin(slug);']
    # The setup's own success, which logs in too but moves no clock, and the logout, write nothing.
    assert scripts.count("if (r.ok) { closeModal(); window.location = '/b/' + slug; return; }") == 1


def test_the_live_dots_tooltip_is_one_table_for_held_and_plain_polls(client):
    '''The tooltip of a live dot says the same whether this tab's poll is held or plain (a held tab with no slot free,
    or after a failure, polls every 5 s, and the page can't tell the reader which it is doing): it says the page is
    connected and watching, and names no interval. The offline and error ones say `Retrying every few seconds.` and
    name no number: the retries come at each tick (POLL_INTERVAL, 5 s), the first one after a list that failed right
    after a re-arm at once, and while requests hang, a tick that falls inside a poll waiting for its deadline
    (POLL_TIMEOUT, 4 s) asks for the next one as that poll ends, so they come 4 to 5 s apart (from the code, not
    timed). The whole table is pinned, from its opener `el.title = {` to its lookup `}[state];`, so no text is put in
    front of the lookup (a held-only one chosen by WAIT_MAX, say), and the retry texts are the ones named here. A
    check of whole statements, as the page's scripts are not run here.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index('el.title = {')
    # No other text is ever put there: every line that writes a title (the word `title`, apart from the dialogs'
    # `modal-title` class, whether as a property, an attribute or a key) is the theme switch's or this table's.
    assert [line for line in scripts if re.search(r'(?<![-\w])title\b', line)] == [
        "btn.title = theme === 'dark' ? 'Switch to the light theme' : 'Switch to the dark theme';", 'el.title = {']
    retry = "' Retrying every few seconds.',"
    assert scripts[start:start + 8] == [
        'el.title = {',
        "connecting: 'Connecting to the server\u2026',",
        "live: 'Connected \u2014 watching for new messages.',",
        'offline: "Can\'t reach the server (" + detail + \').\' + since + ' + retry,
        "error: 'The server answered with an error (' + detail + ').' + since + " + retry,
        'missing: "Connected, but this board doesn\'t exist yet.",',
        "locked: 'Not updating \u2014 this board needs a code to read.',",
        '}[state];']
    assert [line for line in scripts if line.startswith('live:')] == [
        "live: 'Connected \u2014 watching for new messages.',"]


# --- the first screenful first, the rest in chunks ---------------------------------------------------------------
def test_a_list_is_drawn_from_the_top_its_first_cards_at_once_and_the_rest_a_chunk_at_a_time(client):
    '''renderMessages removes the cards gone from the list, then draws the list from the top: the first FIRST_CARDS new
    cards at once (or as many as MARKDOWN_MS lets: several posts slow to parse are not one hold), then, after each frame
    the browser draws, a chunk of about CHUNK_MS, so the first cards show without waiting for the rest and no chunk
    holds the page for long. A card already built is only put in place (with its buttons and Delete as of this list), so
    a list that comes while another is drawn replaces it and starts again from the top: what ends up drawn is what
    drawing it whole would draw, in its order, and no card is built twice. Like any draw of the list, a chunk waits
    while an action button's hold is open; the board cleared for its locked panel ends the drawing. The chunks come from
    one loop (drawRest) that reads the list being drawn at each step, so a list that comes while another is drawn takes
    its place with no wait of its own: in a tab that is hidden no frame comes, and a wait kept by each list would hold
    every list that was replaced meanwhile.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert 'const FIRST_CARDS = 12;' in scripts and 'const CHUNK_MS = 30;' in scripts
    assert [line for line in scripts if 'MARKDOWN_MS' in line] == [
        'const MARKDOWN_MS = 500;', 'if (!drawCards(drawing, FIRST_CARDS, MARKDOWN_MS)) drawRest();',
        'view.el = buildTextElement(message.content, view.mode, view.rawHTML, message.id, MARKDOWN_MS);']
    assert [line for line in scripts if 'drawing' in line and 'drawing.' not in line] == [
        'let drawing = null;', 'let drawingLoop = false;', 'drawing = null;',
        'drawing = { list: list, at: 0, next: messagesDiv.firstChild,',
        'if (!drawCards(drawing, FIRST_CARDS, MARKDOWN_MS)) drawRest();', 'drawing = null;', 'if (drawingLoop) return;',
        'drawingLoop = true;', 'while (drawing) {', 'if (drawing) drawCards(drawing, Infinity, CHUNK_MS);',
        'drawingLoop = false;']
    # No wait is made with a list in hand: drawRest takes none, and keeps none across a wait.
    assert [line for line in scripts if 'drawRest' in line] == [
        'if (!drawCards(drawing, FIRST_CARDS, MARKDOWN_MS)) drawRest();', 'async function drawRest() {']
    start = scripts.index('function renderMessages(list) {')
    assert scripts[start:start + 14] == [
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
        "deleteDisplay: canDelete() ? '' : 'none',",
        "time: new Intl.DateTimeFormat([], { dateStyle: 'medium', timeStyle: 'short' }) };",
        'if (!drawCards(drawing, FIRST_CARDS, MARKDOWN_MS)) drawRest();',
        '}',
    ]
    start = scripts.index('function drawCards(state, cards, ms) {')
    assert scripts[start:start + 30] == [
        'function drawCards(state, cards, ms) {',
        "const messagesDiv = document.getElementById('messages');",
        'const end = performance.now() + ms;',
        'while (state.at < state.list.length) {',
        'const message = state.list[state.at];',
        'let entry = renderedMessages.get(message.id);',
        'if (!entry) {',
        'if (cards === 0 || performance.now() >= end) return false;',
        'entry = buildMessage(message, state.time);',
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
        LINKED_LINE,
        '}',
        'state.at++;',
        '}',
        'drawing = null;',
        'return true;',
        '}',
    ]
    # The wait comes before a chunk is drawn, the frame first, then any open hold (test_app pins the hold's place too).
    start = scripts.index('async function drawRest() {')
    assert scripts[start:start + 16] == [
        'async function drawRest() {',
        'if (drawingLoop) return;',
        'drawingLoop = true;',
        'try {',
        'while (drawing) {',
        'await afterNextFrame();',
        'await actionHoldsEnded();',
        'if (drawing) drawCards(drawing, Infinity, CHUNK_MS);',
        '}',
        '} finally {',
        'drawingLoop = false;',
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


# --- a post that can't be rendered -------------------------------------------------------------------------------
def test_a_card_whose_rendering_throws_shows_its_source_with_show_rendered(client):
    '''Rendering a post can throw: its parse may run past MARKDOWN_MS, or a paragraph of it have too many parts (the first
    drawing's limits; Show Rendered and Copy have none, as their lines pinned below and further down pass none), and
    markdown-it may not have loaded (an old browser, a blocked file). A throw in buildMessage left the whole list undrawn
    and every poll fetched it again, so the card shows its source, as Show Raw would, and the draw goes on. What the post
    is (`textMode`) stays, so the card has its Show Rendered. Pinned as statements, as the page's scripts are not run
    here.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index(CARD_MODE[0])
    assert scripts[start:start + len(CARD_MODE) + 1] == CARD_MODE + ["if (message.type === 'text') {"]
    start = scripts.index('view.el = buildTextElement(message.content, view.mode, view.rawHTML, message.id, MARKDOWN_MS);')
    assert scripts[start - 1:start + 6] == [
        'try {',
        'view.el = buildTextElement(message.content, view.mode, view.rawHTML, message.id, MARKDOWN_MS);',
        '} catch (e) {',
        "console.error('Showing a post as plain text, its rendering failed:', e);",
        "view.mode = 'plain';",
        "view.el = buildTextElement(message.content, 'plain');",
        '}',
    ]
    # textMode is a const (CARD_MODE), so the button is there for every post that is not plain text, whatever it shows.
    assert scripts.count("if (textMode !== 'plain') {") == 1
    assert [line for line in scripts if 'buildTextElement(' in line] == [
        'function buildTextElement(content, mode, rawHTML, id, ms) {',
        'view.el = buildTextElement(message.content, view.mode, view.rawHTML, message.id, MARKDOWN_MS);',
        "view.el = buildTextElement(message.content, 'plain');",
        'const newElement = buildTextElement(message.content, newMode, view.rawHTML, message.id);']


# --- a stranger's raw HTML, on a board anyone may post to ----------------------------------------------------------
# How a card decides what it shows first: on an open board an HTML post's source (its view starts plain), and Markdown
# with raw HTML as text (`rawHTML` false), each read once, as the card is built.
CARD_MODE = [
    'const open = openBoard();',
    "const textMode = message.type === 'text' ? detectTextMode(message.content, message, open) : 'plain';",
    "const view = { el: null, mode: open && textMode === 'html' ? 'plain' : textMode, rawHTML: !open };"]


HTML_SINK = (r'innerHTML|outerHTML|insertAdjacentHTML|createContextualFragment|setHTML|parseHTMLUnsafe|DOMParser'
             r'|document\.write|srcdoc|\'template\'')
PRIVATE_HTML = "if (!open && content.trimEnd().endsWith('>') && isHTML(content)) return holdsMarkdown(content) ? 'markdown' : 'html';"
OPEN_HTML = "if (open ? content.trim().startsWith('<') : isHTML(content)) return 'html';"
# What writes or parses markup in scripts.js, by the parser's own entry points (innerHTML, DOMParser and the like;
# Copy's text/html goes through renderHTML on a click and is pinned by its own lines; most here take no post text: see
# each line's note). A new one may be a new way for a stranger's raw HTML to be parsed, on
# a board anyone may post to, before a click: it comes here with its reason.
HTML_SINKS = [
    'return d.innerHTML;',                                  # esc(): the escaped form of a text (it writes no markup)
    "const doc = new DOMParser().parseFromString(s, 'text/html');",     # isHTML, which no open board calls
    'div.innerHTML = renderHTML(content, mode, rawHTML, id, ms);',  # buildTextElement: the one place a post's text is parsed
    "document.getElementById('messages').innerHTML = '';",  # empties a container, as the two after the next do
    # pastesText: the visitor's own clipboard, no post
    "const html = new DOMParser().parseFromString(transfer.getData('text/html'), 'text/html');",
    "body.innerHTML = '';",
    "document.getElementById('modalBody').innerHTML = '';",
    'container.innerHTML = qr.createImgTag(5, 8);',         # the QR code's own image
    'node.innerHTML = `',                                   # the page's own panels and strip: a board's name in
    'node.innerHTML = `',                                   # them goes through esc()
    'node.innerHTML = `',
    'panel.innerHTML = `',
    'ctx.innerHTML = `']
# A paste is HTML with no element the browser doesn't know, and at least one of HTML's own: a name with a hyphen is a
# custom element's, which the browser knows too, and a paste of such names alone is not HTML.
IS_HTML = [
    'function isHTML(str) {', 'const s = str.trim();', "if (!s.startsWith('<')) {", 'return false;', '}',
    "const doc = new DOMParser().parseFromString(s, 'text/html');",
    "const elements = [...doc.head.querySelectorAll('*'), ...doc.body.querySelectorAll('*')];",
    "return elements.some((el) => !el.localName.includes('-')) && !elements.some((el) => el instanceof HTMLUnknownElement);",
    '}']


def test_on_a_board_anyone_may_post_to_nothing_parses_a_posts_raw_html_until_a_click(client):
    '''The browser's HTML parser rebuilds every formatting element still open in each block, about with the cube of the
    tags: `<p>`, 4,000 `<b class=N>` left open and `<p>a` (55 KB) held Chromium 160's page 28 to 35 s, 2,000 `<b
    class=N><div>` then 2,000 `</b>` crashed the tab (2026-12-13), and the newest post draws first, so one such post on
    a board anyone may post to (the default board, a public or append one) kept every visitor's board from appearing.
    There nothing parses a post's raw HTML before a click (the user's pick, 2026-12-13, "Open boards show source"):
    - `openBoard` is the visitor's post permission (`can()` in boards.py, logged out: append and public), and canPost
      is it or a login, so the two can't disagree; the board's permission, never the login (the owner of an append
      board sees what strangers posted there too); the two lines that set `BOARD_PERM` are the page's whole view of it.
    - on such a board detectTextMode asks first whether a paste looks like Markdown (then it is, drawn with its raw
      HTML as text), and takes any other that starts with `<` for HTML without isHTML's parse (the slow part); isHTML,
      the one DOMParser a post meets, is asked first only where `open` is false, and is called nowhere else; every line of the page
      that hands text to an HTML parser is listed.
    - The card's first view of an HTML post is its source (plain), with a Show Rendered button, and every rendering
      (the first, the toggle's, Copy's text/html: the Copy button and Ctrl+C) carries the card's `rawHTML`, which is
      false there: Markdown's raw HTML is text, on the toggle too; renderHTML keeps it only for `true` (render.js,
      pinned above), and scripts.js makes no Markdown renderer of its own.
    Pinned as statements; what the page does in the browsers was checked by hand (Chromium 160 and WebKit 27.2).'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    # The page's rule is the server's: the permissions a visitor who is not logged in may post with.
    strangers = [perm for perm in PERMS if can(perm, 'post', authed=False)]
    assert strangers == ['append', 'public']
    assert f'function openBoard() {{ return {strangers}.includes(BOARD_PERM); }}' in scripts
    assert 'function canPost()   { return BOARD_AUTHED || openBoard(); }' in scripts
    assert [line for line in scripts if re.search(r'\bBOARD_PERM\s*=[^=]', line)] == [
        "let BOARD_PERM = BOARD ? 'private' : 'public';", 'BOARD_PERM = state.perm || BOARD_PERM;']
    assert [line for line in scripts if 'openBoard()' in line] == [
        f'function openBoard() {{ return {strangers}.includes(BOARD_PERM); }}',
        'function canPost()   { return BOARD_AUTHED || openBoard(); }', CARD_MODE[0]]
    start = scripts.index(CARD_MODE[0])
    assert scripts[start:start + len(CARD_MODE)] == CARD_MODE
    # The detection: found by its text, not by its place.
    start = scripts.index('function detectTextMode(content, message, open) {')
    at = scripts.index(OPEN_HTML, start)
    assert scripts[at - 2:at + 3] == [
        PRIVATE_HTML, "if (looksLikeMarkdown(content)) return 'markdown';", OPEN_HTML, "return 'plain';", '}']
    assert [line for line in scripts if re.search(r'\bisHTML\(', line)] == ['function isHTML(str) {', PRIVATE_HTML, OPEN_HTML]
    start = scripts.index('function isHTML(str) {')
    assert scripts[start:start + len(IS_HTML)] == IS_HTML
    assert [line for line in scripts if 'detectTextMode(' in line] == [
        'function detectTextMode(content, message, open) {', CARD_MODE[1]]
    assert [line for line in scripts if re.search(HTML_SINK, line)] == HTML_SINKS
    # The toggle: labelled by what the card shows first, it renders with the card's rawHTML, and it is attached.
    start = scripts.index("if (textMode !== 'plain') {")
    assert scripts[start:start + 17] == [
        "if (textMode !== 'plain') {",
        "const showRawButton = document.createElement('button');",
        "showRawButton.textContent = view.mode === 'plain' ? 'Show Rendered' : 'Show Raw';",
        "showRawButton.classList.add('show-raw-button');",
        "messageElement.setAttribute('data-show-raw', view.mode === 'plain' ? 'true' : 'false');",
        'showRawButton.onclick = function() {',
        "const isCurrentlyRaw = view.mode === 'plain';",
        "const newMode = isCurrentlyRaw ? textMode : 'plain';",
        'const newElement = buildTextElement(message.content, newMode, view.rawHTML, message.id);',
        'contentContainer.replaceChild(newElement, view.el);',
        'view.el = newElement;',
        'view.mode = newMode;',
        "messageElement.setAttribute('data-show-raw', isCurrentlyRaw ? 'false' : 'true');",
        "showRawButton.textContent = isCurrentlyRaw ? 'Show Raw' : 'Show Rendered';",
        '};',
        'buttonsContainer.appendChild(showRawButton);',
        '}']
    # Copy's text/html only while rendered, from the card's own rawHTML (the plain text is the post's, always); both
    # ways to copy hand it the card's view (messageFormats' two callers).
    start = scripts.index('function messageFormats(message, view) {')
    assert scripts[start + 1:start + 5] == [
        "if (message.type === 'text') {", "const formats = { 'text/plain': message.content };",
        "if (view.mode !== 'plain') formats['text/html'] = renderHTML(message.content, view.mode, view.rawHTML, message.id);",
        'return formats;']
    assert [line for line in scripts if 'messageFormats(' in line] == [
        'function messageFormats(message, view) {',
        "showToast(copyFormats(messageFormats(message, view)) ? copiedLabel(message) : 'Copy failed');",
        'for (const [type, data] of Object.entries(messageFormats(entry.message, entry.view))) {']
    # The only innerHTML a post's text reaches is the rendering's (buildTextElement), never the plain view.
    start = scripts.index('function buildTextElement(content, mode, rawHTML, id, ms) {')
    assert scripts[start + 1:start + 9] == BUILD_TEXT_ELEMENT[1:9]
    assert 'return pre;' in BUILD_TEXT_ELEMENT[1:9]


def test_an_svg_file_is_drawn_only_on_a_board_whose_posts_are_its_owners(client):
    '''How long an SVG takes to draw is up to who made it, and any size is stored: on a board anyone may post to, a file
    named .svg is a download like any other, with no picture, by the card's one `open` (CARD_MODE); the server sends it
    there as one too, so no post's picture draws an SVG of this board (test_app). On a private or read board it shows
    above its link, as it did. The two lines that give a post's address to a picture are the image post's (raster only:
    the server's sniffer confirms it) and this one.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index("} else if (message.type === 'file') {")
    assert scripts[start:start + 9] == [
        "} else if (message.type === 'file') {",
        r"if (!open && /\.svg$/i.test(message.filename || '')) {",
        "const svg = document.createElement('img');",
        "svg.loading = 'lazy';",
        'svg.src = message.content;',
        'svg.alt = message.filename;',
        'contentContainer.appendChild(svg);',
        '}',
        'view.el = fileLink(message);']
    assert [line for line in scripts if '.src = message.' in line] == [
        'img.src = message.content;', 'video.src = message.content;', 'svg.src = message.content;']


def test_the_pages_help_and_compose_box_say_what_renders_on_each_kind_of_board(client):
    '''On a board anyone may post to an HTML post shows its source and Show Rendered renders it; on a private or
    read board HTML renders as it did. The page is one text for both, so the help says both and the compose box
    promises only what is true on every board: Markdown renders automatically (HTML is not named there).'''
    slug, _ = new_board(client)
    for url in ('/', f'/b/{slug}'):
        # What the browser shows: the page without its HTML comments (a bullet commented out is still in its bytes).
        page = re.sub(r'<!--.*?-->', '', client.get(url).get_data(as_text=True), flags=re.S)
        assert 'placeholder="Type or paste a message…  Markdown renders automatically."' in page
        assert page.count('<textarea ') == 1 and '<textarea id="message" name="message" dir="auto" ' in page
        assert ('renders automatically (on a board anyone may post to, HTML shows its source and '
                '<em>Show Rendered</em> renders it); hit <em>Show Raw</em> on a rendered message to see the source.') in page
        assert 'Markdown and HTML render automatically' not in page


DOCUMENT_LOADERS = (r"new Blob\((?!chunks\))|createElement\(\s*['\"](?:i?frame|embed|object)['\"]"
                    r"|<(?:i?frame|embed|object)\b|data:|responseType|(?<![\w.])open\("
                    r"|(?:window|globalThis|self|top|parent)\.open\(|srcdoc|type:\s*['\"]text/html")


def test_no_posts_text_is_loaded_as_a_document_and_the_cards_raw_html_flag_is_made_once(client):
    '''HTML_SINKS lists the lines that write or parse markup, by the parser's own entry points: the two that hand a
    post's text to the parser (buildTextElement's, and isHTML's DOMParser) and the ones that take no post text (the QR
    image, the page's own panels, esc()'s serialisation, the emptied containers). A document loaded from the text goes
    round all of them and parses it just the same: a blob typed text/html in an iframe (or an embed or object), a data:
    URL, a window opened on one (`open(` bare or on window, globalThis, self, top or parent), an XMLHttpRequest's
    responseType 'document'. So no line of scripts.js makes one (`new Blob(chunks)` in fetchFresh, which joins a list's
    chunks, is no such line, and any other `new Blob(`, its parts or its type a variable too, is). The card's `rawHTML`
    is the one flag that keeps a Markdown post's raw HTML: it is made once, as the card is built (CARD_MODE), and no
    statement writes it again (`=` or any compound assignment; Copy and the toggle only read it).'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert [line for line in scripts if re.search(DOCUMENT_LOADERS, line)] == []
    assert [line for line in scripts if 'new Blob(' in line] == [
        'return new Response(new Blob(chunks), { status: response.status, headers: response.headers });']
    assert [line for line in scripts
            if re.search(r'\brawHTML\b\s*(?:\|\||&&|\?\?|\*\*|<<|>>>?|[-+*/%&|^])?=(?!=)', line)] == []
    assert [line for line in scripts if re.search(r'\brawHTML\s*:', line)] == [CARD_MODE[2]]


# --- one date formatter per list ----------------------------------------------------------------------------------
def test_one_date_formatter_per_list_gives_every_cards_time(client):
    '''A card's time comes from one Intl.DateTimeFormat made for each list answer (in renderMessages, with the options
    toLocaleString was given: the same text), not one per page, which fixes the time zone when it is made: a laptop
    that changes zone with the page open would draw its new cards in the old one. Not toLocaleString either, which
    makes such a formatter on every call (18.5 ms over 477 cards on the largest board, 0.4 ms with one formatter).'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert not [line for line in scripts if 'toLocaleString(' in line]
    assert [line for line in scripts if 'DateTimeFormat' in line or 'time.format' in line or 'CARD_TIME' in line] == [
        "time: new Intl.DateTimeFormat([], { dateStyle: 'medium', timeStyle: 'short' }) };",
        'timeTag.textContent = time.format(new Date(message.timestamp * 1000));']


# --- no forced layout ---------------------------------------------------------------------------------------------
LAYOUT_READS = ('offsetWidth', 'offsetHeight', 'offsetTop', 'offsetLeft', 'offsetParent', 'clientWidth', 'clientHeight',
                'clientTop', 'clientLeft', 'scrollWidth', 'scrollHeight', 'scrollTop', 'scrollLeft', 'scrollX',
                'scrollY', 'pageXOffset', 'pageYOffset', 'innerWidth', 'innerHeight', 'visualViewport',
                'elementFromPoint', 'elementsFromPoint', 'getBoundingClientRect', 'getClientRects', 'getComputedStyle',
                'innerText', 'scrollIntoView', 'scrollTo', 'scrollBy', '.focus(')


def test_the_live_dot_restarts_its_pulse_across_a_frame(client):
    '''pulseLive restarts the dot's animation by taking its class off and putting it back after the next frame, never
    by reading the layout (a read right after a long list goes in made the browser lay out the whole page then: 121 ms
    of the 420 ms to the first cards on the largest board). Nothing else in the page's script uses any of the calls
    and properties listed in LAYOUT_READS, which make the browser lay the page out when they are read, but on a page a
    link opened at a post (showLinked, after the frame's own layout and as the visitor scrolls: test_send_and_link.py)
    and focus(), called three times more, never inside the list's drawing: copyFormats gives the focus back after a copy,
    openModal puts it in the dialog's first control, and the login dialog back in its field when the board asks for the
    next code.'''
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index('function pulseLive() {')
    assert scripts[start:start + 6] == [
        'function pulseLive() {', "const el = document.getElementById('liveDot');", 'if (!el) return;',
        "el.classList.remove('pulse');", "afterNextFrame().then(() => el.classList.add('pulse'));", '}']
    reads = [line for line in scripts if any(name in line for name in LAYOUT_READS)]
    assert reads == ['card.focus({ preventScroll: true });', 'card.scrollIntoView();', 'at = scrollY;',
                     "page.style.minHeight = at + innerHeight + 'px';",
                     'if (at === null || Math.abs(scrollY - at) <= 1) return;',
                     'if (previous && previous.focus) previous.focus({ preventScroll: true });',
                     'if (focusable) focusable.focus();', "input.value = ''; input.focus();"]


# --- the page's static files under versioned URLs -----------------------------------------------------------------
GZ = {'Accept-Encoding': 'gzip'}
LONG = {'public', 'max-age=31536000', 'immutable'}
PAGE_FILES = ['css/style.css', 'favicon.ico', 'js/render.js', 'js/scripts.js', 'js/theme.js',
              'js/vendor/markdown-it.min.js', 'js/vendor/purify.min.js', 'js/vendor/qrcode.min.js', 'logo.png', 'logo.svg']


def static_links(client, path):
    page = client.get(path).get_data(as_text=True)
    return re.findall(r'(?:src|href)="(/static/[^"]*)"', page)


def content_version(folder, name):
    """A file's version as the page should name it, made here apart from the app's function: the first 12 hex digits
    of the SHA-256 of its bytes."""
    with open(os.path.join(folder, name), 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()[:12]


def cache_control(r):
    return {d.strip() for d in r.headers.get('Cache-Control', '').split(',') if d.strip()}


def test_the_page_names_each_of_its_static_files_by_its_content(client):
    """Every file of static/ the page links (its scripts, the stylesheet, the icons) carries ?v= and a hash of its
    content, on the default board's page and on a named board's."""
    slug, _ = new_board(client)
    folder = os.path.join(ROOT, 'static')
    for path in ('/', f'/b/{slug}'):
        links = static_links(client, path)
        assert sorted(link.split('?')[0] for link in links) == sorted('/static/' + name for name in PAGE_FILES)
        for link in links:
            name = link.split('?')[0][len('/static/'):]
            assert link == f'/static/{name}?v={content_version(folder, name)}', link
    with wpaste.app.test_request_context():
        assert flask.url_for('static', filename='nothing-here.js') == '/static/nothing-here.js'


def test_a_static_file_asked_for_by_its_version_is_kept_for_a_year(client):
    """A 200 whose bytes have the version it was asked by gets Cache-Control: public, max-age=31536000, immutable,
    and is gzipped like the other static files where it is text (a weak ETag, Vary)."""
    links = static_links(client, '/')
    assert len(links) == len(PAGE_FILES)        # the page's links were found: the loop below checks each
    for link in links:
        r = client.get(link, headers=GZ)
        assert r.status_code == 200 and cache_control(r) == LONG, link
        name = link.split('?')[0][len('/static/'):]
        if not name.endswith(('.ico', '.png')):
            assert r.headers['Content-Encoding'] == 'gzip' and r.headers['ETag'].startswith('W/"'), link
            assert 'Accept-Encoding' in r.headers['Vary'], link
        assert int(r.headers['Content-Length']) == len(r.data), link


def test_a_range_and_a_revalidation_of_a_versioned_url_are_not_kept_for_a_year(client):
    """Only a 200 is judged, by the bytes it sends: a 304 has none and a 206 only some of them, so both keep
    send_file's no-cache."""
    [link] = [link for link in static_links(client, '/') if link.startswith('/static/js/scripts.js?')]
    first = client.get(link)
    assert first.status_code == 200 and cache_control(first) == LONG
    r = client.get(link, headers={'If-None-Match': first.headers['ETag']})
    assert r.status_code == 304 and cache_control(r) == {'no-cache'}
    r = client.get(link, headers={'Range': 'bytes=0-99'})
    assert r.status_code == 206 and len(r.data) == 100 and cache_control(r) == {'no-cache'}


def test_a_static_file_asked_for_without_its_version_is_revalidated_as_before(client):
    """A request with no version, or another (a page from before a deploy), gets the file as it is now with no-cache,
    as every static file had before: it still works, and no copy outlives the next change."""
    with open(os.path.join(ROOT, 'static', 'js', 'scripts.js'), 'rb') as f:
        current = f.read()
    for link in ('/static/js/scripts.js', '/static/js/scripts.js?v=000000000000', '/static/js/scripts.js?v='):
        r = client.get(link)
        assert r.status_code == 200 and r.data == current, link
        assert cache_control(r) == {'no-cache'}, link
    r = client.get('/p/epub/static/reader.js')     # a plugin's static files stay as they are
    assert r.status_code == 200 and cache_control(r) == {'no-cache'}


def test_a_changed_file_gets_a_new_url_and_its_old_url_still_answers(client, monkeypatch, tmp_path):
    """After a deploy changes a file, the page names it by its new content, and a page loaded before the deploy that
    asks by the old version gets the new file, revalidated (no-cache)."""
    folder = tmp_path / 'static'
    shutil.copytree(os.path.join(ROOT, 'static'), folder)
    monkeypatch.setattr(wpaste.app, 'static_folder', str(folder))
    [old] = [link for link in static_links(client, '/') if link.startswith('/static/js/scripts.js?')]
    with open(folder / 'js' / 'scripts.js', 'ab') as f:
        f.write(b'\n// a later version\n')
    [new] = [link for link in static_links(client, '/') if link.startswith('/static/js/scripts.js?')]
    assert new != old and new == '/static/js/scripts.js?v=' + content_version(str(folder), 'js/scripts.js')
    r = client.get(old)
    assert r.status_code == 200 and r.data.endswith(b'// a later version\n') and cache_control(r) == {'no-cache'}
    r = client.get(new)
    assert r.status_code == 200 and cache_control(r) == LONG


ONE, TWO = b'one one one ' * 500, b'two two ' * 600       # two versions of a file, of different sizes


# .js is gzipped by compress_answer, .png is not; the hook reads either whole
@pytest.mark.parametrize('name', ['swapped.js', 'swapped.png'])
@pytest.mark.parametrize('asked', ['one', 'two'])
@pytest.mark.parametrize('when', ['before', 'after'])
def test_a_file_replaced_while_it_is_served_is_never_kept_under_another_versions_url(client, monkeypatch, tmp_path,
                                                                                      name, asked, when):
    """Whether an answer is kept for a year is decided from the bytes it sends, which are read once and sent as read:
    a file overwritten in place (a deploy's git pull) right before or right after the answer's first use of its
    bytes (the hash) is sent as it was read, and kept only under the version of those bytes. Before, the
    file was read for the answer and again, later, for the mark: a request for the second version, made while the
    file was still the first, was kept for a year with the first one's bytes, and a stream that had not been read
    yet sent the second's under the first's mark."""
    folder = tmp_path / 'static'
    folder.mkdir()
    path = folder / name
    path.write_bytes(ONE)
    monkeypatch.setattr(wpaste.app, 'static_folder', str(folder))
    version = {'one': hashlib.sha256(ONE).hexdigest()[:12], 'two': hashlib.sha256(TWO).hexdigest()[:12]}
    real_sha256, real_compress = hashlib.sha256, gzip.compress
    swapped = []

    def swap_once():
        if not swapped:
            swapped.append(True)
            path.write_bytes(TWO)           # in place, as a copy over the file does

    def swap_around(real):
        def wrapper(*args, **kwargs):
            if when == 'before':
                swap_once()
            result = real(*args, **kwargs)
            if when == 'after':
                swap_once()
            return result
        return wrapper

    def open_of_the_file(file, *args, **kwargs):          # a read of the file by app.py itself (it makes none now)
        if when == 'before' and os.path.abspath(str(file)) == str(path):
            swap_once()
        return open(file, *args, **kwargs)

    monkeypatch.setattr(wpaste, 'open', open_of_the_file, raising=False)
    monkeypatch.setattr(wpaste.hashlib, 'sha256', swap_around(real_sha256))
    monkeypatch.setattr(wpaste.gzip, 'compress', swap_around(real_compress))
    r = client.get(f'/static/{name}?v={version[asked]}', headers=GZ)
    monkeypatch.delattr(wpaste, 'open')
    monkeypatch.setattr(wpaste.hashlib, 'sha256', real_sha256)
    monkeypatch.setattr(wpaste.gzip, 'compress', real_compress)
    assert swapped and path.read_bytes() == TWO
    body = gzip.decompress(r.data) if r.headers.get('Content-Encoding') == 'gzip' else r.data
    assert r.status_code == 200 and body == ONE                 # the bytes it read, whole
    if 'Content-Encoding' not in r.headers:
        assert int(r.headers['Content-Length']) == len(ONE)
    assert cache_control(r) == (LONG if asked == 'one' else {'no-cache'})


def test_a_file_replaced_after_send_file_has_sized_the_answer_is_sent_with_its_own_length(client, monkeypatch,
                                                                                         tmp_path):
    """send_file sizes its answer (Content-Length) from the file as it stands when the answer is made; a file replaced
    in place after that and before the hook reads it is sent as read, with the length of those bytes: the answer
    carried the old file's size over the new file's bytes (a client reads them cut short, or waits for bytes that
    never come), and the browser kept that answer for a year."""
    folder = tmp_path / 'static'
    folder.mkdir()
    path = folder / 'swapped.png'
    path.write_bytes(ONE)
    monkeypatch.setattr(wpaste.app, 'static_folder', str(folder))
    real = wpaste.app.send_static_file

    def send_then_swap(filename):
        response = real(filename)       # sized from the file as it is now (ONE)
        path.write_bytes(TWO)           # in place: the bytes read afterwards are TWO's
        return response

    monkeypatch.setattr(wpaste.app, 'send_static_file', send_then_swap)
    r = client.get('/static/swapped.png?v=' + hashlib.sha256(TWO).hexdigest()[:12])
    assert r.status_code == 200 and r.data == TWO
    assert int(r.headers['Content-Length']) == len(TWO)
    assert cache_control(r) == LONG


# --- the Markdown renderer --------------------------------------------------------------------------------------------
MARKDOWN_IT = 'js/vendor/markdown-it.min.js'
MARKDOWN_IT_SHA256 = '159c396ab8f3058ee9b7a831c42e9baecf325af16c099de6a632c642ced1e77c'


def test_the_markdown_renderer_is_markdown_it_15_2_1_as_npm_ships_it():
    """static/js/vendor/markdown-it.min.js is dist/browser/markdown-it.umd.min.js of the npm tarball markdown-it 15.2.1
    byte for byte (its integrity and how to check it: docs/deps.md, markdown-it), marked is gone, and the licence file
    beside it carries every bundled package's notice, which the minified file does not. The file still reads
    `env.tableCellBudget`, which render.js sets: a later version that did not would fall back to its own limit in
    silence."""
    with open(os.path.join(ROOT, 'static', MARKDOWN_IT), 'rb') as f:
        data = f.read()
    assert hashlib.sha256(data).hexdigest() == MARKDOWN_IT_SHA256
    assert b'.env.tableCellBudget' in data
    assert not os.path.exists(os.path.join(ROOT, 'static', 'js', 'vendor', 'marked.min.js'))
    with open(os.path.join(ROOT, 'static', MARKDOWN_IT + '.LICENSE'), encoding='utf-8') as f:
        heads = re.findall(r'^==== (\S+ \S+) \(', f.read(), re.M)
    assert heads == ['markdown-it 15.2.1', 'linkify-it 6.1.2', 'mdurl 2.1.0', 'uc.micro 3.0.0', 'entities 8.1.0',
                     'punycode.js 2.3.1']


# The names of HTML's elements that a Markdown post's raw HTML may use, and those that are tags only whole (render.js, TAG).
TAG_NAMES = (
    'a|abbr|acronym|article|aside|b|bdi|bdo|big|blockquote|br|caption|center|cite|code|col|colgroup|'
    'dd|del|details|dfn|div|dl|dt|em|figcaption|figure|font|footer|h[1-6]|header|hgroup|hr|i|img|ins|'
    'kbd|li|main|mark|marquee|nav|nobr|ol|p|picture|pre|q|rp|rt|ruby|s|samp|section|small|source|span|'
    'strike|strong|sub|summary|sup|table|tbody|td|tfoot|th|thead|time|tr|tt|u|ul|var|wbr')
WHOLE_NAMES = 'audio|math|meter|progress|svg|video'
RENDER_CODE = [
    'let namePrefix;',
    'let postNames;',
    'function sanitize(html, id) {',
    'namePrefix = `user-content-${id}-`;',
    'postNames = null;',
    "return DOMPurify.sanitize(html, { FORBID_TAGS: ['style', 'form'], FORBID_ATTR: ['popover', 'command'] });",
    '}',
    'const REFERENCES = [',
    '[/^(id|name)$/, /^/],',
    '[/^(for|list|headers|aria-(activedescendant|controls|describedby|details|errormessage|flowto|labelledby|owns))$/,'
    r' /(^|\s)(?=\S)/g],',
    '[/^((xlink:)?href|usemap)$/, /^#(?=.)/],',
    '[/^(style|fill|stroke|filter|mask|clip-path|marker-(start|mid|end))$/, /url\\(\\s*["\']?#/gi],',
    '];',
    'const HOLDS_NAMES = /^(id|name|for|list|headers|aria-)/;',
    'const OUTSIDE = /^#(top|message-[a-z0-9]{8})$/i;',
    "DOMPurify.addHook('uponSanitizeAttribute', (element, attribute) => {",
    'const { attrName, attrValue } = attribute;',
    "if (!attrValue.includes('#') && !HOLDS_NAMES.test(attrName)) return;",
    'if (OUTSIDE.test(attrValue) && /^(xlink:)?href$/.test(attrName)) {',
    "postNames ??= new Set(Array.from(element.getRootNode().querySelectorAll('[id]:not(form), a[name]'),",
    "(named) => [named.getAttribute('id'), named.getAttribute('name')]).flat());",
    'const name = attrValue.slice(1);',
    'if (!postNames.has(name) && !postNames.has(namePrefix + name)) return;',
    '}',
    'for (const [names, start] of REFERENCES) {',
    'if (names.test(attrName)) attribute.attrValue = attribute.attrValue.replace(start, (found) => found + '
    'namePrefix);',
    '}',
    '});',
    'const markdownRenderers = new Map();',
    'const PADDED_CELLS_MAX = 8000;',
    'const PARAGRAPH_PARTS_MAX = 500;',
    (rf'const TAG = /<(?:!--|(?!a>)\/?(?:{TAG_NAMES})(?=[\s\/>])|({WHOLE_NAMES})\s'
     r'(?:(?!<\1\s)[^`])*?<\/\1\s*>)/iy;'),
    "const TAG_OR_LESS = new RegExp(`${TAG.source}|<`, 'gi');",
    r'const CUTS = /\n[ \t>]*(?:\n|<(?:!--|p[\s>]))/, CLOSES_MARKUP = /[\n>][ \t]*<\/\w+\s*>$/;',
    'function tagAt(text, at) {',
    'TAG.lastIndex = at;',
    'return TAG.exec(text);',
    '}',
    ('const CJK = /[\\u1100-\\u11FF\\u2E80-\\uA4CF\\uA960-\\uA97F\\uAC00-\\uD7FF\\uF900-\\uFAFF\\uFE30-\\uFE6F'
     '\\uFF01-\\uFFEE\\u{1B000}-\\u{1B2FF}\\u{20000}-\\u{3FFFF}]/u;'),
    'const CLOSING = /[\\p{Pe}\\p{Pf},;:!?、，。；：！？…]/u;',
    'const OPENING = /[\\p{Ps}\\p{Pi}]/u;',
    'function makeMarkdownRenderer(html, breaks) {',
    'const md = markdownit({ html: html, linkify: true, breaks: breaks });',
    "md.linkify.add('//', null);",
    'md.inline.State = class extends md.inline.State {',
    'scanDelims(start, canSplitWord) {',
    'const run = super.scanDelims(start, canSplitWord), end = start + run.length;',
    ('const before = this.src.codePointAt(start - 2) > 0xFFFF ? this.src.slice(start - 2, start)'
     " : this.src[start - 1] ?? ' ';"),
    "const after = end < this.posMax ? String.fromCodePoint(this.src.codePointAt(end)) : ' ';",
    'if (canSplitWord && run.length > 1 && (CJK.test(before) || CJK.test(after))) {',
    'run.can_open ||= /\\S/.test(after) && !CLOSING.test(after);',
    'run.can_close ||= /\\S/.test(before) && !OPENING.test(before);',
    '}',
    'return run;',
    '}',
    '};',
    'const inTime = (state) => {',
    "if (performance.now() > state.env.deadline) throw new Error('its Markdown takes too long to read');",
    'return false;',
    '};',
    "md.block.ruler.before('table', 'in_time', inTime);",
    "md.inline.ruler.before('text', 'in_time', inTime);",
    'if (html) {',
    'const own = (part, name) => {',
    'const { ruler } = markdownit()[part];',
    'ruler.enableOnly(name);',
    "return ruler.getRules('')[0];",
    '};',
    "const inlineTag = own('inline', 'html_inline'), blockOfTags = own('block', 'html_block');",
    "md.inline.ruler.at('html_inline', (state, silent) => {",
    'const tag = tagAt(state.src, state.pos);',
    'if (!tag?.[1]) return tag && inlineTag(state, silent);',
    "if (!silent) state.push('html_inline', '', 0).content = tag[0];",
    'state.pos += tag[0].length;',
    'return true;',
    '});',
    "md.inline.ruler2.push('words', ({ tokens }) => {",
    'let closed;',
    'for (let at = tokens.length - 1; at >= 0; at--) {',
    'const token = tokens[at];',
    "if (token.type !== 'html_inline') continue;",
    'closed ??= { br: Infinity, hr: Infinity, wbr: Infinity };',
    ("const [, slash, tag = '', bare] = /^<(\\/?)(\\w+)(>)?/.exec(token.content) || [], name = tag.toLowerCase();"),
    'if (slash) closed[name] = (closed[name] ?? 0) + 1;',
    'else if (closed[name] > 0) closed[name]--;',
    "else if (bare) token.type = 'text';",
    '}',
    '});',
    "md.block.ruler.at('html_block', (state, line, end, silent) => {",
    "if (state.src[state.bMarks[line] + state.tShift[line]] !== '<') return false;",
    'const tagOn = (line) => tagAt(state.src, state.bMarks[line] + state.tShift[line]);',
    'const drawnOver = (line) => {',
    'const tag = tagOn(line);',
    'return tag?.[1] && CUTS.test(tag[0]) && CLOSES_MARKUP.test(tag[0]);',
    '};',
    'if (!tagOn(line)) return false;',
    "if (!silent && drawnOver(line)) state.push('html_block', '', 0).map = [line, state.line = line + 1];",
    'else if (!blockOfTags(state, line, end, silent)) return false;',
    'if (silent) return true;',
    'for (let at = line; at < state.line; at++) {',
    'if (!drawnOver(at)) continue;',
    'while (state.line < end && state.bMarks[state.line] < TAG.lastIndex',
    '&& (state.isEmpty(state.line) || state.sCount[state.line] >= state.blkIndent)) state.line++;',
    '}',
    'state.tokens.at(-1).content = state.getLines(line, state.line, state.blkIndent, true)',
    ".replace(TAG_OR_LESS, (found) => found === '<' ? '&lt;' : found);",
    'return true;',
    "}, { alt: ['paragraph', 'reference', 'blockquote'] });",
    '}',
    'const isPart = (token) => token.tag && token.nesting >= 0;',
    "md.core.ruler.push('parts_max', (state) => {",
    'if (state.env.deadline === Infinity) return;',
    'for (const { children } of state.tokens) {',
    'if (children && children.filter(isPart).length > PARAGRAPH_PARTS_MAX) {',
    "throw new Error('one of its paragraphs has too many parts');",
    '}',
    '}',
    '});',
    'return md;',
    '}',
    'function renderHTML(content, mode, rawHTML, id, ms = Infinity) {',
    "if (mode === 'html') return sanitize(content, id);",
    "const html = rawHTML === true, breaks = mode !== 'markdown-file', key = `${html} ${breaks}`;",
    'if (!markdownRenderers.has(key)) markdownRenderers.set(key, makeMarkdownRenderer(html, breaks));',
    'const env = { tableCellBudget: PADDED_CELLS_MAX, deadline: performance.now() + ms };',
    'return sanitize(markdownRenderers.get(key).render(content, env), id);',
    '}']


def test_render_js_is_what_the_page_runs_to_turn_a_posts_text_into_html(client):
    """static/js/render.js holds `sanitize`, the Markdown renderers and `renderHTML`; scripts.js names none of them and
    only calls `renderHTML` (the card, and Copy's text/html). Pinned whole, as statements, since every line is a
    decision: a renderer is made at the first Markdown post that needs it, so one that failed to load costs only the
    Markdown cards their rendering; raw HTML is kept only when `rawHTML` is `true`; bare addresses with a scheme and
    e-mail addresses are linked, but not `www.` ones, bare domains or `//host`; a line break is a <br> in a paste and a
    space in a Markdown file, whose lines are often wrapped by hand; a parse that runs past the limit it was given
    throws, at the next block or inline token, and so does a post with a limit that has a paragraph of more than
    PARAGRAPH_PARTS_MAX elements (tests/markdown_shapes.js runs all three rules); a post's tables get at most
    PADDED_CELLS_MAX padded cells; where raw HTML is kept, what looks like a tag is one only where TAG matches, and shows
    as text elsewhere (below); a run of two or more `*` or `~` beside a Chinese, Japanese or Korean character opens
    and closes wherever no blank stops it, nor a closing mark before which it would open, nor an opening one after which
    it would close; DOMPurify cleans what comes out. No line of scripts.js names marked."""
    render = code_lines(client.get('/static/js/render.js').get_data(as_text=True))
    assert render == RENDER_CODE
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    names = r'\b(sanitize|markdownRenderers|makeMarkdownRenderer|PADDED_CELLS_MAX|PARAGRAPH_PARTS_MAX|DOMPurify|markdownit)\b'
    assert not [line for line in scripts if re.search(names, line)]
    assert [line for line in scripts if 'renderHTML(' in line] == [
        'div.innerHTML = renderHTML(content, mode, rawHTML, id, ms);',
        "if (view.mode !== 'plain') formats['text/html'] = renderHTML(message.content, view.mode, view.rawHTML, message.id);"]
    assert not [line for line in scripts + render if re.search(r'\bmarked\b', line)]
    page = client.get('/').get_data(as_text=True)
    assert 'vendor/marked' not in page and page.count('/static/js/vendor/markdown-it.min.js?v=') == 1


def page_tags(client, text):
    """The tags of a text by the page's own pattern, as its block rule looks for them: from each `<` that starts none it
    goes on to the next."""
    render = client.get('/static/js/render.js').get_data(as_text=True)
    pattern = re.search(r'^const TAG = /(.*)/iy;$', render, re.M).group(1)
    return [found.group(0) for found in re.finditer(pattern + '|<', text, re.I) if found.group(0) != '<']


# A name in angle brackets in a post on a board only its owner posts to, and whether it is a tag (else it is text).
RAW_TAGS = dict.fromkeys(['b', 'BR', 'h2', 'h6', 'img', 'details', 's', 'summary', 'p', 'td', 'sup', 'kbd', 'rp'], True) | dict.fromkeys(
    ['title', 'textarea', 'style', 'xmp', 'iframe', 'noembed', 'noframes', 'script', 'plaintext',     # GitHub's nine
     'int', 'branch', 'post-id', 'path', 'T,', 'my@example.com', 'h7', 'bold', 'b-c', 'b:c', 'b)', 'b<EOF', 'form', 'body',
     'link', 'dialog', 'select', 'template', 'dir', 'address', 'button', 'input', 'label', 'audio', 'math', 'meter',
     'progress', 'video', 'svg'], False)


def test_a_name_in_angle_brackets_is_a_tag_only_when_it_is_an_html_element_that_shows_what_is_in_it(client):
    """Where a Markdown post's raw HTML is kept, `reads <int> as a tag` lost the word, and "the <script> tag is removed"
    all that followed. Its opening tag, with an attribute too, and its closing one are tags by the page's own pattern,
    or none of the three is. Which lone opening tag in a paragraph is a word is below; what the page then draws is checked by
    hand (docs/deps.md, markdown-it)."""
    for name, is_tag in RAW_TAGS.items():
        for tag in (f'<{name}>', f'<{name} x="1">', f'</{name}>', f'<{name}/>'):
            assert bool(page_tags(client, tag)) is is_tag, tag
    assert page_tags(client, '<!-- note -->') == ['<!--']
    assert page_tags(client, '<a> and <a href="/">') == ['<a']       # without an attribute it is no link, but a word
    # The cleaner keeps every one of these names, so none is a tag here and gone there.
    with open(os.path.join(ROOT, 'static', 'js', 'vendor', 'purify.min.js'), encoding='utf-8') as f:
        source = f.read()
    # Its first three lists are the tags it allows (HTML's, SVG's, MathML's); the attributes' lists follow.
    tags = [names.split('.') for names in re.findall(r'`([a-z][\w:.-]+)`\.split\(`\.`\)', source)][:3]
    assert [names[0] for names in tags] == ['a', 'svg', 'math']
    kept = {name for names in tags for name in names}
    assert set(TAG_NAMES.replace('h[1-6]', 'h1|h2|h3|h4|h5|h6').split('|')) | set(WHOLE_NAMES.split('|')) <= kept


def test_a_bare_opening_tag_with_no_closing_one_left_for_it_in_its_paragraph_is_a_word(client):
    """`Wrap it in <details> (closed by `</details>`).` hid all that followed: a closing tag that code only names is no
    tag, and one closes one. The rule reads the paragraph's finished tokens, from the end, so it is asked of the tags
    markdown-it made of it, by the page's own pattern, in the loop the page has (pinned above); here the tags alone, as
    their tokens hold them."""
    render = client.get('/static/js/render.js').get_data(as_text=True)
    pattern = re.search(r"const \[, slash, tag = '', bare\] = /(.*?)/\.exec\(token\.content\)", render).group(1)
    closed_at_start = re.search(r"closed \?\?= \{(.*)\};", render).group(1)

    def words(tags):
        closed, found = Counter({name: 1000 for name in re.findall(r'(\w+): Infinity', closed_at_start)}), []
        for tag in reversed(tags):
            slash, name, bare = (re.match(pattern, tag) or re.match('()()()', '')).groups()
            if slash:
                closed[name.lower()] += 1
            elif closed[name.lower()]:
                closed[name.lower()] -= 1
            elif bare:
                found.append(tag)
        return found

    assert words(['<details>']) == ['<details>']           # its closing one named in code is no token
    assert words(['<b>', '</B>', '<b>']) == ['<b>']
    assert words(['<details>', '<details>', '</details>']) == ['<details>']
    assert words(['</kbd>', '<kbd>']) == ['<kbd>']
    assert words(['<kbd>', '</kbd >']) == []
    assert words(['<br>', '<hr>', '<wbr>', '<a href="x">', '<b/>', '<svg a></svg>', '<!-- x -->']) == []


SVG = '<svg width="9">\n<rect/>\n\n<text x="1">a</text>\n</svg>'
WHOLE = {
    'an SVG with a blank line in it, and its closing tag named after it': (f'{SVG}\n\nended without </svg>', [SVG]),
    'a word before it, and one after it': (f'<int> {SVG} <branch>', [SVG]),
    'an opening tag over two lines, in capitals': ('<VIDEO\nsrc="a.mp4"></video >', ['<VIDEO\nsrc="a.mp4"></video >']),
    'a word, with no attribute': ('the <svg> element ends with </svg>', []),
    'left open': ('needs <video preload="none"> here', []),
    'left open, its closing tag in a code span': ('<video controls> (closed by `</video>`)', []),
    'left open, its closing tag in a fence': ('<svg width="9">\n\n```\n</svg>\n```', []),
    'left open, then another': (f'<svg width="5"/> {SVG}', [SVG]),
    'another element closed': ('<svg width="9"></svgs></video>', []),
}


@pytest.mark.parametrize('name', WHOLE)
def test_an_svg_or_a_video_is_a_tag_only_whole_so_none_is_left_open_over_what_follows(client, name):
    """`The <video> tag` or `Use <svg width="9">` in a report hid all that followed it, or a part of it: such an element is
    one tag from its opening one, with an attribute, to its first closing one, or it is text. A backtick between the two
    is Markdown's code, where a closing tag is only named; another opening one starts its own (and keeps the search as
    long as the text: each `<svg ` read to the end of a post of nothing else would take its square)."""
    text, tags = WHOLE[name]
    assert page_tags(client, text) == tags


# A post that starts with a whole SVG or video, and whether that is a block of raw HTML of its own: one that Markdown would
# not cut stays where Markdown has it, and so does one that was left open, whose closing tag the prose below only names.
DRAWN = {
    'on lines of its own': ('<svg a="1">\n\n<g/>\n</svg>\n\n**b**', True),
    'its opening tag over lines, a comment in it': ('<svg\n a="1">\n  <!-- bars -->\n  <g></g></svg>  \nx', True),
    'in a quote': ('<svg a="1"><g/>\n>\n> </svg>', True),
    'after text on a line before it': ('<video a="1">\n\nno player\n</video>', True),
    'left open, then named inside a line': ('<svg a="1">\n\nadd </svg> at the end', False),
    'left open, then named at a line\'s end': ('<svg a="1">\n\n- it renders once you add </svg>\n\n**b**', False),
    'a video with its opening tag on lines and a paragraph in it': ('<video\n a="1">\n<p>No video.</p>\n</video>', True),
    'on one line': ('<svg a="1"><g/></svg> **Status**', False),
    'over lines that Markdown keeps together': ('<svg\n a="1">\n<g/>\n</svg> **Status**', False),
    'a video with its sources on lines': ('<video\n a="1">\n<source src="a">\n</video> **Demo**', False),
}


@pytest.mark.parametrize('name', DRAWN)
def test_an_svg_or_a_video_that_markdown_would_cut_is_a_block_unless_a_word_stands_before_its_closing_tag(client, name):
    """A blank line or a comment cut a chart in two, and it showed as source. An `<svg ...>` left open takes nothing along,
    though: what tells the two apart is what stands before the closing tag, a tag's end or a line's start, or a word. The
    page's own patterns (pinned above), asked of TAG's match as its block rule asks them. What the page then draws is
    checked by hand (docs/deps.md, markdown-it)."""
    render = client.get('/static/js/render.js').get_data(as_text=True)
    cuts, closes = re.search(r'^const CUTS = /(.*)/, CLOSES_MARKUP = /(.*)/;$', render, re.M).groups()
    pattern = re.search(r'^const TAG = /(.*)/iy;$', render, re.M).group(1)
    text, drawn = DRAWN[name]
    found = re.compile(pattern, re.I).match(text)
    assert found and found.group(1)
    assert bool(re.search(cuts, found.group(0)) and re.search(closes, found.group(0))) is drawn


def test_the_characters_that_need_no_space_beside_emphasis_are_the_chinese_japanese_and_korean_ones(client):
    """`**结论：**可以上线` is bold up to the colon although a letter follows the closing stars: the mark before them, or the
    letter after, is among CJK, the published amendment's characters (East Asian wide, full and half width, no emoji, and
    every Hangul letter). A curly quote, an ellipsis, a Latin or Cyrillic letter, an ASCII blank and an emoji are not,
    so CommonMark's rule stands beside them. The ideographic space, U+3000, is in the range, and is a blank all the same:
    no run opens or closes toward it. What the page draws is checked by hand (docs/deps.md, markdown-it)."""
    render = client.get('/static/js/render.js').get_data(as_text=True)
    written = re.search(r'^const CJK = /(.*)/u;$', render, re.M).group(1)
    cjk = re.compile(re.sub(r'\\u\{?([0-9A-F]+)\}?', lambda code: chr(int(code.group(1), 16)), written))
    for char in '结論か。、：，！（）「」《》【】アｱ｡한ᄀㄱㄅ𠮷々〇':
        assert cjk.fullmatch(char), char
    for char in 'a1é.,:*~“”…—·Жا🚀✅ \n':
        assert not cjk.search(char), char


def test_a_run_of_stars_beside_chinese_opens_nothing_before_a_closing_mark(client):
    """`王**、李**` and `好的~~，明天见~~` are masked names and drawn-out words, and their marks were gone. The marks before
    which our rule opens nothing are CLOSING's, as the page writes them: those that end a word, or close a bracket or a
    quote, and no opening one and no ASCII full stop (`これは**「強調」**です`, `使用**.env**文件`)."""
    render = client.get('/static/js/render.js').get_data(as_text=True)
    marks = re.search(r'^const CLOSING = /\[\\p\{Pe\}\\p\{Pf\}(.*)\]/u;$', render, re.M).group(1)

    def closing(char):
        return char in marks or unicodedata.category(char) in ('Pe', 'Pf')      # what `\p{Pe}` and `\p{Pf}` are

    assert all(map(closing, '、，。；：！？…,;:!?）」』】》〉〕)]}”’'))
    assert not any(map(closing, '「『（【《〈“‘([{.结重한aA1*~`-/ '))


def test_a_run_of_stars_beside_chinese_closes_nothing_after_an_opening_mark(client):
    """`支持 **kwargs 参数（**必填**）` paired the stars before `kwargs` with those after `（`, and lost the bold word. The
    marks after which our rule closes nothing are OPENING's, by their Unicode categories: opening brackets and quotes, and
    no closing one, stop or letter."""
    render = client.get('/static/js/render.js').get_data(as_text=True)
    written = re.search(r'^const OPENING = /\[(.*)\]/u;$', render, re.M).group(1)
    categories = set(re.findall(r'\\p\{(\w+)\}', written))

    def opening(char):
        return unicodedata.category(char) in categories

    assert all(map(opening, '（「『【《〈〔“‘([{'))
    assert not any(map(opening, '）」』】》〉〕”’)]}、。，,.!*~`-/ 结重aA1'))


def test_the_page_loads_dompurify_markdown_it_and_render_js_before_scripts_js_none_of_them_async_or_deferred(client):
    """A script with `async` or `defer`, or markdown-it.min.js, DOMPurify or render.js after scripts.js, would not be
    there when buildTextElement calls renderHTML, and every Markdown and HTML post would show as plain text, silently
    (the card's catch). render.js needs DOMPurify as it runs (its hook), and markdown-it only when renderHTML does, but
    a reader of the page expects its libraries first. So the page's script tags, in order: the head's inline one (only
    when secure cookies are preferred: it hops a plain-HTTP visitor to HTTPS) and theme.js, then the libraries,
    render.js and scripts.js at the end of the body, each a plain blocking script."""
    page = client.get('/').get_data(as_text=True)
    tags = re.findall(r'<script\b[^>]*>', page)
    assert [t for t in tags if re.search(r'\b(async|defer|type)\b', t)] == []
    sources = [re.search(r'\bsrc="/static/([^"?]+)\?v=[0-9a-f]{12}"', t).group(1) for t in tags if ' src=' in t]
    assert sources == ['js/theme.js', 'js/vendor/purify.min.js', 'js/vendor/markdown-it.min.js', 'js/render.js',
                       'js/vendor/qrcode.min.js', 'js/scripts.js']
    inline = [m.start() for m in re.finditer(r'<script\b(?![^>]*\ssrc=)[^>]*>', page)]
    # at most one, the head's, there only under secure_cookies; one in the body would run after the first frame
    assert len(inline) == len(tags) - len(sources) <= 1 and all(at < page.index('<body') for at in inline)
    assert page.rindex('<script src="/static/js/scripts.js') > page.rindex('<script src="/static/js/render.js')
    assert page.rindex('<script src="/static/js/render.js') > page.rindex('<script src="/static/js/vendor/markdown-it')
    assert page.index('<body') < page.index('<script src="/static/js/vendor/purify.min.js')


CHECK_LIMIT = [
    'const checkLimit = (raw) => {',
    "const cut = (s, ms) => { try { renderHTML(s, mode, raw, 'Ab12Cd34', ms); return false; } catch (e) { return true; } };",
    "const parts = '*a* `a` ![a](b) a@b.co\\n'.repeat(100);",
    'let reads = 0;',
    'performance.now = () => reads++;',
    "const wrong = [!cut('---\\n'.repeat(100), 50) && 'the block rule does not cut',",
    "!cut('*a '.repeat(100), 50) && 'the inline rule does not cut',",
    "cut(`${parts}a\\n\\n${parts}a`, 1e9) && 'two paragraphs of 500 parts are cut',",
    "!cut(parts + '*a*', 1e9) && 'one of 501 is not'];",
    'delete performance.now;',
    'return wrong.filter((why) => why);',
    '};']
JUDGING = [
    "const box = document.querySelector('.content-container');",
    'const run = (s, raw) => {',
    'const t = performance.now();',
    "let failed = '';",
    "const el = document.createElement('div');",
    "el.className = 'markdown-body';",
    'try {',
    "el.innerHTML = renderHTML(s, mode, raw, 'Ab12Cd34');",
    'box.appendChild(el);',
    'el.offsetHeight;',
    '} catch (e) {',
    'failed = ` (throws ${e.name})`;',
    '}',
    'const ms = performance.now() - t;',
    'el.remove();',
    'return { ms, failed };',
    '};',
    'const median = (runs) => runs.map((r) => r.ms).sort((a, b) => a - b)[1];',
    *CHECK_LIMIT,
    'const check = (renderer, raw) => {',
    'const rows = [];',
    'for (const [name, make] of Object.entries(SHAPES)) {',
    'const small = run(make(16384), raw);',
    'if (small.ms > SKIP_MS) {',
    'rows.push({ name, big: Infinity,',
    'notRun: `not run at 64 KiB: ${Math.round(small.ms)} ms at 16 KiB, over ${SKIP_MS}` });',
    'continue;',
    '}',
    'const text = make(65536);',
    'const runs = [run(text, raw), run(text, raw), run(text, raw)];',
    'rows.push({ name, big: median(runs), length: text.length,',
    "failed: small.failed || runs.map((r) => r.failed).find((f) => f) || '' });",
    '}',
    'rows.sort((a, b) => b.big - a.big);',
    'const ref = rows.find((r) => r.name === REF).big;',
    'const judged = Number.isFinite(ref);',
    'const line = (r) => r.notRun ? `${renderer}: ${r.name}: not run` : `${renderer}: ${r.name}: ${Math.round(r.big)} ms${r.failed}`;',
    'const problems = (r) => r.notRun ? [r.notRun] : [',
    "judged && r.big > RATIO * ref && `over ${RATIO} times ${REF}`, r.failed && 'throws',",
    "r.length > 65536 && 'longer than 64 KiB',",
    '].filter((why) => why);',
    'const ran = rows.filter((r) => !r.notRun), slowest = ran.slice(0, 5);',
    'return { shapes: rows.length, ref: judged ? `${renderer}: ${REF}: ${Math.round(ref)} ms` : `${renderer}: ${REF}: not run, no ratio judged`,',
    "slowest: slowest.map(line), slowestRatio: judged ? (slowest[0].big / ref).toFixed(2) : 'not judged',",
    'over: [...checkLimit(raw).map((why) => `${renderer}: the limit: ${why}`),',
    '...(judged ? [] : [`${renderer}: ${REF} was not run: no ratio was judged`]),',
    "...rows.filter((r) => problems(r).length).map((r) => `${line(r)} [${problems(r).join(', ')}]`)] };",
    '};',
    'return check(renderer, raw);',
    '}, [REF, RATIO, SKIP_MS, renderer]);']


def test_the_shapes_check_runs_the_pages_own_render_js_and_judges_each_shape_by_the_same_rules(client):
    """tests/markdown_shapes.js draws each shape through the page's own `renderHTML` (render.js loaded with addScriptTag
    after DOMPurify and markdown-it: no copy of the renderers, the bound or `sanitize`) into a `.markdown-body` in the
    page's structure, 390 px wide with style.css loaded, and forces its layout, as a layout alone can hold a tab; in the
    three engines, under every renderer (a paste's and a file's, raw HTML kept and as text), each in a page of its own
    and judged against its own REF, with no limit on the parse; `checkLimit` alone passes one. The page it draws in, and the judging, from `run` to the answer's `over`,
    are pinned, and so is its budget, RATIO times REF's time: each part of them is a way to pass what should fail."""
    with open(os.path.join(ROOT, 'tests', 'markdown_shapes.js'), encoding='utf-8') as f:
        shapes = code_lines(f.read())
    assert [line for line in shapes if 'addScriptTag(' in line] == [
        'await p.addScriptTag({ path: `${DIR}/purify.min.js` });',
        'await p.addScriptTag({ path: `${DIR}/markdown-it.min.js` });',
        'await p.addScriptTag({ path: `${DIR}/render.js` });']
    # Every renderer, each drawn through renderHTML with its own mode and rawHTML (`check`'s), never a fixed one.
    assert [line for line in shapes if 'renderHTML(' in line] == [
        "el.innerHTML = renderHTML(s, mode, raw, 'Ab12Cd34');", CHECK_LIMIT[1]]
    start = shapes.index("const RENDERERS = [['raw HTML kept', true, 'markdown'], ['raw HTML as text', false, 'markdown'],")
    assert shapes[start + 1] == "['a file, raw HTML kept', true, 'markdown-file'], ['a file, raw HTML as text', false, 'markdown-file']];"
    start = shapes.index('for (const renderer of RENDERERS) {')
    assert shapes[start - 1:start + 8] == [
        'out[engine] = {};', 'for (const renderer of RENDERERS) {',
        'const p = await (await browser.newContext({ viewport: VIEWPORT })).newPage();', 'await p.setContent(PAGE);',
        'await p.addStyleTag({ path: `${DIR}/style.css` });',
        'await p.addScriptTag({ path: `${DIR}/purify.min.js` });',
        'await p.addScriptTag({ path: `${DIR}/markdown-it.min.js` });',
        'await p.addScriptTag({ path: `${DIR}/render.js` });',
        'out[engine][renderer[0]] = await p.evaluate(([REF, RATIO, SKIP_MS, [renderer, raw, mode]]) => {']
    names = r'markdownit\(|\b(sanitize|markdownRenderers|PADDED_CELLS_MAX|PARAGRAPH_PARTS_MAX|DOMPurify|8000)\b'
    assert not [line for line in shapes if re.search(names, line)]
    assert "const REF = 'table rows', RATIO = 4, SKIP_MS = 1000;" in shapes
    assert "const ENGINES = ['webkit', 'chromium', 'firefox'];" in shapes
    # The page's own elements around a Markdown post, in standards mode, at a phone's width.
    start = shapes.index('const VIEWPORT = { width: 390, height: 844 };')
    assert shapes[start - 3:start] == [
        """const PAGE = '<!DOCTYPE html><meta name="viewport" content="width=device-width, initial-scale=1.0">' +""",
        """'<div class="container"><div class="layout"><main class="main"><div id="messages">' +""",
        """'<div class="message"><div class="content-container"></div></div></div></main></div></div>';"""]
    start = shapes.index(JUDGING[0])
    assert shapes[start:start + len(JUDGING) + 1] == JUDGING + ['await p.close();']


def test_sanitize_keeps_what_acts_as_the_page_out_of_a_post_and_every_rendering_goes_through_it(client):
    """DOMPurify runs on every rendering, HTML and Markdown alike: renderHTML returns only what `sanitize` gave, in both
    of its returns, and render.js calls DOMPurify nowhere else. No <style> (it would restyle the whole page: a pasted
    HTML document could blank it), no <form> (the browser would send it with the visitor's login), no `popover` or
    `command` (what they open is drawn above the whole page, out of its card), and each id and name with a prefix of the
    post's own, so a post's element is never found in place of the page's own or of another post's."""
    render = code_lines(client.get('/static/js/render.js').get_data(as_text=True))
    assert [line for line in render if 'DOMPurify' in line] == [
        "return DOMPurify.sanitize(html, { FORBID_TAGS: ['style', 'form'], FORBID_ATTR: ['popover', 'command'] });",
        "DOMPurify.addHook('uponSanitizeAttribute', (element, attribute) => {"]
    start = render.index('function renderHTML(content, mode, rawHTML, id, ms = Infinity) {')
    assert [line for line in render[start:] if 'return ' in line] == [
        "if (mode === 'html') return sanitize(content, id);",
        'return sanitize(markdownRenderers.get(key).render(content, env), id);']


def test_the_vendored_dompurify_keeps_out_of_a_post_what_sanitize_does_not_name():
    """What else would let a post reach the page's controls, or take the visitor's keys, is not among the attributes
    DOMPurify allows, so `sanitize` names none of it: an update that adds one fails here. It allows on every element the
    union of its HTML, SVG, MathML and XML lists, so the union is what is asked. The control: it holds what `sanitize`
    does name, what a report needs, and one name of each list."""
    with open(os.path.join(ROOT, 'static', 'js', 'vendor', 'purify.min.js'), encoding='utf-8') as f:
        source = f.read()
    lists = [set(words.split('.')) for words in re.findall(r'`([a-z][\w:.-]+)`\.split\(`\.`\)', source)]
    html, = [words for words in lists if 'usemap' in words]
    svg, = [words for words in lists if 'viewbox' in words]
    mathml, = [words for words in lists if 'columnalign' in words]
    xml, = [set(re.findall(r'`([^`]+)`', found)) for found in re.findall(r'\[(`xlink:href`[^\]]*)\]', source)]
    allowed = html | svg | mathml | xml
    assert {'action', 'method', 'for', 'popover', 'command', 'popovertarget', 'commandfor', 'id', 'name', 'href', 'style',
            'headers', 'tabindex', 'viewbox', 'columnalign', 'xlink:href'} <= allowed
    assert not allowed & {'form', 'formaction', 'formmethod', 'formtarget', 'accesskey', 'autofocus', 'contenteditable',
                          'interestfor', 'ping', 'srcdoc', 'shadowrootmode', 'target', 'http-equiv'}
    tags, = [words for words in lists if 'blockquote' in words]
    assert {'form', 'input', 'button', 'label'} <= tags and not tags & {'iframe', 'object', 'embed', 'base', 'meta', 'link'}


def test_nothing_of_the_page_has_the_prefix_a_posts_names_get(client):
    """The page looks its own elements up by id in the whole document, posts included. render.js gives each id and name
    in a post its prefix, so none can be the page's as long as no element of the page's own has it: those of
    index.html, and those scripts.js makes. The control: every id scripts.js looks up is among the ones found."""
    assert 'namePrefix = `user-content-${id}-`;' in render_lines()
    slug, _ = new_board(client)
    scripts = client.get('/static/js/scripts.js').get_data(as_text=True)
    pages = [client.get('/').get_data(as_text=True), client.get(f'/b/{slug}').get_data(as_text=True),
             wpaste.app.test_client().get(f'/b/{slug}').get_data(as_text=True)]
    ids = {name for text in [*pages, scripts] for name in re.findall(r'\bid="([^"]+)"', text)}
    looked_up = set(re.findall(r"getElementById\('([^']+)'\)", scripts))
    assert {'retentionInput', 'codeInput', 'modal', 'messages'} <= looked_up <= ids
    assert [line for line in code_lines(scripts) if re.search(r"(?<!dataset)\.(id|name) = |getElementById\((?!')", line)] == [
        'for (const file of document.getElementById(id).files) formData.append(uploadField(file, id), file);',
        "const picker = document.getElementById(id), names = document.getElementById(id + '-name');",
        'messageElement.id = `message-${message.id}`;']
    # The two lines above look up the pickers and their names, elements of the page too.
    assert {'image', 'video', 'file', 'image-name', 'video-name', 'file-name'} <= ids
    assert not [text for text in [*pages, scripts] if 'user-content-' in text]


PREFIX = 'user-content-M1-'          # what render.js puts before a name in the post `M1`


def render_lines():
    with open(os.path.join(ROOT, 'static', 'js', 'render.js'), encoding='utf-8') as f:
        return code_lines(f.read())


def reference(name, value):
    """What render.js's hook makes of an attribute of the post `M1`: its REFERENCES, read by Python's `re` (the patterns
    use nothing the two engines read differently)."""
    render = render_lines()
    rows = render[render.index('const REFERENCES = [') + 1:render.index('];')]
    assert len(rows) == 4
    for row in rows:
        names, start, flags = re.fullmatch(r'\[/(.+)/, /(.+)/([gi]*)\],', row).groups()
        if re.search(names, name):
            value = re.sub(start, lambda found: found[0] + PREFIX, value, count=0 if 'g' in flags else 1,
                           flags=re.I if 'i' in flags else 0)
    return value


@pytest.mark.parametrize('name, value, expected', [
    # the names themselves, whatever they are written with: a post can write no other post's prefix
    ('id', 'part', PREFIX + 'part'),
    ('name', 'old', PREFIX + 'old'),
    ('id', 'user-content-part', PREFIX + 'user-content-part'),
    ('id', 'user-content-M2-part', PREFIX + 'user-content-M2-part'),
    # a label, and the lists of ids
    ('for', 'deleteAllBtn', PREFIX + 'deleteAllBtn'),
    ('for', 'a b', f'{PREFIX}a {PREFIX}b'),
    ('for', 'user-content-a', PREFIX + 'user-content-a'),
    ('headers', 'c1 r1', f'{PREFIX}c1 {PREFIX}r1'),
    ('aria-labelledby', 'title desc', f'{PREFIX}title {PREFIX}desc'),
    # a place in the post
    ('href', '#part', f'#{PREFIX}part'),
    ('href', '#user-content-part', f'#{PREFIX}user-content-part'),
    ('xlink:href', '#shade', f'#{PREFIX}shade'),
    ('usemap', '#plan', f'#{PREFIX}plan'),
    # an inline SVG's paint, arrowheads and clips
    ('fill', 'url(#shade)', f'url(#{PREFIX}shade)'),
    ('fill', 'URL(#shade)', f'URL(#{PREFIX}shade)'),
    ('marker-end', "url('#arrow')", f"url('#{PREFIX}arrow')"),
    ('style', 'fill:url(#a);stroke:Url( "#b" )', f'fill:url(#{PREFIX}a);stroke:Url( "#{PREFIX}b" )'),
    # what refers to nothing in the post stays as it is
    ('href', '#', '#'),
    ('href', 'https://example.com/#part', 'https://example.com/#part'),
    ('href', '/b/notes#part', '/b/notes#part'),
    ('fill', '#fff', '#fff'),
    ('style', 'color:#abc;background:url(/image/a#b)', 'color:#abc;background:url(/image/a#b)'),
    ('title', 'url(#shade) for #part', 'url(#shade) for #part'),
    ('aria-label', 'deleteAllBtn', 'deleteAllBtn'),
    ('for', '', ''),
])
def test_a_posts_references_follow_its_names(name, value, expected):
    """A post's names get a prefix of its own, so what refers to them in the same post (a table of contents, a label, an
    SVG's arrowheads) gets it too and goes on working, and names no element of the page's own or of another post's. The
    hook looks no further at a value with no `#` in it unless the attribute is one that holds bare names."""
    assert reference(name, value) == expected
    holds, = [line for line in render_lines() if line.startswith('const HOLDS_NAMES = ')]
    if expected != value:
        assert '#' in value or re.search(re.fullmatch(r'const HOLDS_NAMES = /(.+)/;', holds)[1], name)


def test_only_a_link_to_the_top_or_to_a_card_may_mean_a_place_outside_its_post(monkeypatch):
    """`#top`, in any case, is the top of the page to a browser, and `#message-<id>` is a card: such a link stays as it is
    unless the post has an element of that name (the hook, pinned whole in RENDER_CODE). The id is a card's own, as
    generate_random_id makes it, so a report's own `#message-format` follows its names like any other link."""
    line, = [line for line in render_lines() if line.startswith('const OUTSIDE = ')]
    pattern = re.fullmatch(r'const OUTSIDE = /(.+)/i;', line)[1]
    made = wpaste.generate_random_id({})
    asked = []                  # every letter an id can hold, not the ones one draw happened to pick
    with monkeypatch.context() as patch:
        patch.setattr(wpaste.random, 'choice', lambda letters: asked.append(letters) or letters[0])
        wpaste.generate_random_id({})
    assert len(asked) == len(made) == 8 and len(set(asked)) == 1
    assert all(re.search(pattern, f'#message-{letter * len(made)}', re.I) for letter in asked[0])
    assert [v for v in ['#top', '#Top', f'#message-{made}', '#topic', '#message-format', '#message', '#', 'top',
                        '/b/notes#top', f'#{PREFIX}top'] if re.search(pattern, v, re.I)] == [
        '#top', '#Top', f'#message-{made}']


def test_the_page_carries_a_policy_of_its_own(client):
    """The page's policy takes from a post what `sanitize` might let through: no form is sent by the browser, no <base>
    moves the page's addresses, no other site frames the board. On every page index draws (the default board, a board
    logged in and out, one that doesn't exist; gzipped too), once, and on nothing else that index or the list answers:
    the control, as a header put on every answer would replace the policies posts and plugins are sent with."""
    assert wpaste.PAGE_CSP == "form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
    slug, _ = new_board(client)
    stranger = wpaste.app.test_client()
    for r in (client.get('/'), client.get(f'/b/{slug}'), stranger.get(f'/b/{slug}'), client.get('/b/no-such-board'),
              client.get('/', headers={'Accept-Encoding': 'gzip'})):
        assert r.status_code == 200 and r.content_type == 'text/html; charset=utf-8'
        assert r.headers.getlist('Content-Security-Policy') == [wpaste.PAGE_CSP]
    for r in (client.get('/', headers={'User-Agent': 'curl/8.5.0'}), client.get('/messages')):
        assert r.status_code == 200 and 'Content-Security-Policy' not in r.headers


def test_the_page_sends_its_own_forms_by_script(client):
    """The page's policy lets the browser send no form, so each form of the page's own is read by scripts.js, whose
    handler stops the browser's send first; one left to the browser would do nothing, in silence. The two forms that are
    on the page before scripts.js runs are `method="dialog"`: outside a <dialog> such a submit starts no navigation, so
    what was typed stays and the script still loads (Chromium cancels a script on its way at a send the policy refuses).
    The others are made by scripts.js. Every <form> of index.html and scripts.js, and every submit handler, in the order
    they stand."""
    page = client.get('/').get_data(as_text=True)
    script = client.get('/static/js/scripts.js').get_data(as_text=True)
    forms = re.findall(r'<form\b[^>]*>', page) + re.findall(r'<form\b[^>]*>', script)
    assert [re.search(r'\bid="(\w+)"', form).group(1) for form in forms] == [
        'boardForm', 'messageForm', 'codeForm', 'codeForm', 'settingsForm']
    assert [re.findall(r'\b(action|method|target)\s*=\s*["\']?([^"\'\s>]*)', form, re.I) for form in forms] == [
        [('method', 'dialog')], [('method', 'dialog')], [], [], []]
    assert '<dialog' not in page + script
    scripts = code_lines(script)
    handlers = [i for i, line in enumerate(scripts) if re.search(r"'submit'|\.onsubmit\b", line)]
    assert [scripts[i] for i in handlers] == [
        "document.getElementById('messageForm').addEventListener('submit', async function(e) {",
        "document.getElementById('boardForm').addEventListener('submit', async function(e) {",
        "document.getElementById('codeForm').onsubmit = async function(e) {",
        "document.getElementById('codeForm').onsubmit = async function(e) {",
        "document.getElementById('settingsForm').onsubmit = async function(e) {"]
    assert all(scripts[i + 1] == 'e.preventDefault();' for i in handlers)
    # Not requestSubmit(), which fires the submit event the form's handler takes.
    assert not re.search(r'\.submit\(|formaction', page + script)


def test_copy_selects_one_character_not_the_whole_text(client):
    """copyFormats selects a hidden textarea that holds one character: the copy event sets every format itself
    (`pendingCopy`), so the text is never copied from it, and a textarea that holds the whole text has the browser lay
    out its lines at each Copy (32,000 lines of `a`, the post alone on a board, 2026-12-12: 82 ms in Chromium 160, 109
    in Playwright's WebKit 27.2, 38 in Firefox 162, against 0). The selection stays because WebKit's
    execCommand('copy') returns false with nothing selected (real Safari was not checked). Pinned as statements; the
    browser check is by hand."""
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index('function copyFormats(formats) {')
    assert scripts[start:start + 13] == [
        'function copyFormats(formats) {', 'const previous = document.activeElement;',
        "const ta = document.createElement('textarea');", "ta.value = 'x';", "ta.setAttribute('readonly', '');",
        "ta.style.position = 'fixed';", "ta.style.opacity = '0';", 'document.body.appendChild(ta);', 'ta.select();',
        'pendingCopy = formats;', 'let ok = false;', 'try {', "ok = document.execCommand('copy');"]
    assert [line for line in scripts if 'ta.value' in line or '.select(' in line] == ["ta.value = 'x';", 'ta.select();']


def test_the_copy_event_sets_every_format_and_takes_the_copy_for_itself_and_copyformats_resets_it(client):
    """Copy's correctness rests on the copy listener's first branch and on `pendingCopy = null` after the copy: the
    textarea holds 'x', so a listener that doesn't call preventDefault leaves the browser to copy the selection, 'x',
    under a "copied" toast (Chromium, 2026-12-12), one that calls preventDefault but sets no data leaves the clipboard
    as it was under the same toast, and a `pendingCopy` that stays set gives every later Ctrl+C (nothing selected) the
    old post. Pinned as statements, the whole of copyFormats and the listener's first branch; the browser check is by
    hand."""
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index('function copyFormats(formats) {')
    assert scripts[start + 12:start + 21] == [
        "ok = document.execCommand('copy');", '} catch (e) {', 'ok = false;', '}', 'pendingCopy = null;',
        'ta.remove();', 'if (previous && previous.focus) previous.focus({ preventScroll: true });', 'return ok;', '}']
    listener = scripts.index("document.addEventListener('copy', function(e) {")
    assert scripts[listener:listener + 8] == [
        "document.addEventListener('copy', function(e) {", 'if (pendingCopy) {',
        'for (const [type, data] of Object.entries(pendingCopy)) {', 'e.clipboardData.setData(type, data);', '}',
        'e.preventDefault();', 'return;', '}']
    assert [line for line in scripts if 'pendingCopy' in line] == [
        'let pendingCopy = null;', 'pendingCopy = formats;', 'pendingCopy = null;', 'if (pendingCopy) {',
        'for (const [type, data] of Object.entries(pendingCopy)) {']


def listener(scripts, event, on='document.body'):
    start = scripts.index(f"{on}.addEventListener('{event}', function(e) {{")
    return scripts[start:scripts.index('});', start) + 1]


def test_while_a_dialog_is_open_a_paste_a_drop_or_a_copy_reaches_nothing_behind_it(client):
    """The setup dialog shows a new board's secret and takes a code: with one of its buttons focused, a paste of either
    was posted to the board behind it. While `#modal` is shown the page's paste, drop and copy-the-newest do nothing; a
    drop is still taken from the browser, which would open a dropped file in the page's place. Pinned as statements; the
    browser check is by hand."""
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index('function modalOpen() {')
    assert scripts[start:start + 3] == [
        'function modalOpen() {', "return !document.getElementById('modal').hidden;", '}']
    assert listener(scripts, 'paste') == [
        "document.body.addEventListener('paste', function(e) {",
        "const inTextBox = document.activeElement === document.getElementById('message');",
        'if (modalOpen() || (inEditableField() && !(inTextBox && pastesFiles(e.clipboardData)))) {', 'return;',
        '}', 'if (!canPost()) return;', 'e.preventDefault();',
        'postTransfer(e.clipboardData, pastesText(e.clipboardData) ? [] : e.clipboardData.files);', '});']
    assert listener(scripts, 'drop') == [
        "document.body.addEventListener('drop', function(e) {", "e.target.classList.remove('drag-over');",
        'if (isEditable(e.target) && !e.dataTransfer.files.length) {', 'return;', '}', 'e.preventDefault();',
        'e.stopPropagation();', 'if (modalOpen()) return;',
        "if (!canPost()) { showToast('This board is read-only.'); return; }", 'postTransfer(e.dataTransfer);', '});']
    copy = scripts.index("document.addEventListener('copy', function(e) {")
    assert scripts[copy + 8] == 'if (modalOpen() || inEditableField() || window.getSelection().toString().trim()) {'
    assert [line for line in scripts if 'postTransfer(' in line or 'upload(' in line] == [
        'async function upload(formData, stop = new AbortController(), again = () => upload(formData)) {',
        'const sent = await upload(formData, sending.stop, () => {',
        'function postTransfer(transfer, files = transfer.files) {', 'upload(formData);',
        'postTransfer(e.clipboardData, pastesText(e.clipboardData) ? [] : e.clipboardData.files);',
        'postTransfer(e.dataTransfer);']


def test_a_dialog_opens_with_its_first_field_focused_before_any_button(client):
    """The setup dialog's first control is the secret's Copy button: with it focused, a code typed or pasted had nowhere
    to go."""
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index('function openModal(node) {')
    assert scripts[start:start + 10] == [
        'function openModal(node) {', "const modal = document.getElementById('modal');",
        "const body = document.getElementById('modalBody');", "body.innerHTML = '';", 'body.appendChild(node);',
        'modal.hidden = false;',
        "const focusable = body.querySelector('input') || body.querySelector('button, textarea, select');",
        'if (focusable) focusable.focus();', '}', 'function closeModal() {']


# --- text that runs in both directions ------------------------------------------------------------------------------
# The statements of scripts.js that make the rule: RTL_CAPABLE and the two bounds (above the detection's
# patterns, which test_text_detection.py times), and buildTextElement as it is. Which characters, which bounds and what
# is counted: the comment above RTL_CAPABLE in scripts.js.
TEXT_DIRECTION = [
    ('const RTL_CAPABLE = /[\\u0590-\\u05FF\\u0606-\\u065F\\u066A\\u066D-\\u06DC\\u06DE-\\u06EF'
     '\\u06FA-\\u088F\\u0892-\\u08E1\\u08E3-\\u08FF\\uFB1D-\\uFDFF\\uFE70-\\uFEFE'
     '\\u200F\\u202B\\u202E\\u2067\\uD802\\uD803\\uD83A\\uD83B]/;'),
    'const MIXED_MAX_PLAIN = 1600;',
    'const MIXED_MAX_RENDERED = 500;']
BUILD_TEXT_ELEMENT = [
    'function buildTextElement(content, mode, rawHTML, id, ms) {',
    "if (mode === 'plain') {",
    "const pre = document.createElement('pre');",
    'pre.textContent = content;',
    'if (RTL_CAPABLE.test(content)) {',
    "pre.dir = 'auto';",
    "if (content.length > MIXED_MAX_PLAIN) pre.classList.add('break-anywhere');",
    '}',
    'return pre;',
    '}',
    "const div = document.createElement('div');",
    "if (mode !== 'html') {",
    "div.classList.add('markdown-body');",
    '}',
    'div.innerHTML = renderHTML(content, mode, rawHTML, id, ms);',
    "if (div.querySelector(OWN_COLOURS)) div.classList.add('own-colours');",
    "if (mode !== 'html') {",
    "for (const block of div.children) if (RTL_CAPABLE.test(block.textContent)) block.dir ||= 'auto';",
    '}',
    ('const strayText = Array.from(div.childNodes).some((node) => node.nodeType === Node.TEXT_NODE && '
     'RTL_CAPABLE.test(node.data));'),
    ("const units = (mode !== 'html' && !strayText ? Array.from(div.children) : [div])"
     '.filter((unit) => RTL_CAPABLE.test(unit.textContent));'),
    'const long = units.reduce((sum, unit) => sum + unit.textContent.length, 0) > MIXED_MAX_RENDERED;',
    "if (long) for (const unit of units) unit.classList.add('break-anywhere');",
    'return div;',
    '}']
RTL_CLASS = re.compile(r'^const RTL_CAPABLE = /(\[[^\]/]*\])/;$', re.M)
BREAK_NAMES = r'\b(RTL_CAPABLE|MIXED_MAX_PLAIN|MIXED_MAX_RENDERED)\b|break-anywhere'


# A comment, a comment never closed, a quoted string or an unquoted url(...), whichever starts first: an apostrophe in a
# comment is no string, a `/*` in a string or a url no comment.
CSS_TOKEN = re.compile(
    r"/\*.*?\*/|/\*|\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|url\(\s*[^\s\"'()]*\s*\)", re.S | re.I)


def css_blocks(css):
    """Every {...} block of a stylesheet, comments out, nested ones too: (depth, selector or at-rule, body as written,
    which holds a nested block's text as well). One parse for every test that asks what the stylesheet says where. It
    counts braces as written, so no quoted string or unquoted url(...) may hold `{` or `}` (one that did would open or
    close a block), and a comment never closed fails (it would hide every rule after it). A `;` in a string or a url is
    set aside for the parse and put back after it, so it neither ends a declaration nor cuts a selector (`[x="a;b"]`)."""
    def keep(match):
        text = match.group()
        assert text != '/*', 'a comment is never closed'
        if text.startswith('/*'):
            return ''
        assert not re.search(r'[{}]', text), f'a quoted string or a url holds a brace: {text}'
        return text.replace(';', chr(0))
    css = CSS_TOKEN.sub(keep, css)
    blocks, stack, start = [], [], 0
    for i, ch in enumerate(css):
        if ch == '{':
            stack.append((' '.join(css[start:i].split()), i + 1, len(stack)))
            start = i + 1
        elif ch == '}':
            selector, body_start, depth = stack.pop()
            blocks.append((depth, selector, css[body_start:i]))
            start = i + 1
        elif ch == ';':
            start = i + 1
    assert not stack, 'a { is never closed'
    return [(depth, selector.replace(chr(0), ';'), body.replace(chr(0), ';')) for depth, selector, body in blocks]


def test_a_post_that_may_hold_much_text_running_both_ways_breaks_anywhere(client):
    """The statements that make the rule are those of scripts.js, in order and unchanged: the class literal and the
    two bounds, then buildTextElement whole. And no other line of scripts.js names the class, a bound or `break-anywhere`, so the class is set in buildTextElement and nowhere else. What each statement does
    is in the comment above RTL_CAPABLE; the page in WebKit and Chromium is checked by hand."""
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    for pinned in (TEXT_DIRECTION, BUILD_TEXT_ELEMENT):
        start = scripts.index(pinned[0])
        assert scripts[start:start + len(pinned)] == pinned
    assert [line for line in scripts if re.search(BREAK_NAMES, line)] == [
        line for line in TEXT_DIRECTION + BUILD_TEXT_ELEMENT if re.search(BREAK_NAMES, line)]


def test_the_class_is_the_stylesheets_one_line_break_rule_at_the_top_level_by_its_own_selector(client):
    """`.break-anywhere { line-break: anywhere; }` is the only rule of style.css that holds `line-break`, and the only
    one whose selector names the class, at depth 0 and with that selector exactly (a @media or @supports around it, or
    another selector beside it, would turn it off where the post is read)."""
    css = css_blocks(client.get('/static/css/style.css').get_data(as_text=True))
    assert [(depth, selector, ' '.join(body.split())) for depth, selector, body in css
            if 'line-break' in body] == [(0, '.break-anywhere', 'line-break: anywhere;')]
    assert [(depth, selector) for depth, selector, _ in css if 'break-anywhere' in selector] == [
        (0, '.break-anywhere')]


def test_a_plain_posts_card_needs_nothing_from_render_js(client):
    """A card whose rendering throws, among them every card when render.js failed to load, is drawn again as plain
    text (buildMessage's fallback), so the plain path must run with nothing that render.js defines. The plain path is
    the class literal, the plain bound and buildTextElement down to `return pre;`: none of its lines names a top-level
    name of render.js, a name theme.js puts on `window` (`window.X = ...`) or a library's global (`markdownit`,
    `DOMPurify`, `qrcode`), and the rest of buildTextElement names one of them only in the `renderHTML` line. (Before,
    a render.js that failed to load threw a ReferenceError in the plain card and in its fallback, and the board drew
    nothing.)"""
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    render = client.get('/static/js/render.js').get_data(as_text=True)
    theme = code_lines(client.get('/static/js/theme.js').get_data(as_text=True))
    names = set(re.findall(r'^(?:const|let|var|function)\s+(\w+)', render, re.M))       # top level: not indented
    assert {'sanitize', 'renderHTML', 'PADDED_CELLS_MAX', 'markdownRenderers'} <= names
    theme_names = {name for line in theme for name in re.findall(r'^window\.(\w+)\s*=', line)}
    assert 'wpasteTheme' in theme_names
    names |= theme_names | {'markdownit', 'DOMPurify', 'qrcode'}
    start = scripts.index(TEXT_DIRECTION[0])
    plain_path = scripts[start:start + 2] + scripts[scripts.index(BUILD_TEXT_ELEMENT[0]):scripts.index('return pre;') + 1]
    assert len(plain_path) == 11
    assert [line for line in plain_path if re.search(r'\b(%s)\b' % '|'.join(names), line)] == []
    rest = scripts[scripts.index('return pre;'):scripts.index('return div;')]
    assert [line for line in rest if re.search(r'\b(%s)\b' % '|'.join(names), line)] == [
        'div.innerHTML = renderHTML(content, mode, rawHTML, id, ms);']


# Every rule of style.css whose selector holds `.content-container` or `.plugin-button` (at any depth): (depth, selector,
# declarations with the blanks folded and the comments out).
CARD_AND_BUTTON_RULES = [
    (0, '.content-container',
     'padding: 1.1rem; overflow-x: auto; overflow-wrap: break-word; contain: layout paint;'),
    (0, '.content-container:focus-visible', 'outline-offset: -2px;'),
    (0, '.content-container > p:first-child',
     'margin-top: 0; font-family: var(--mono); font-size: 0.78rem; color: var(--muted); word-break: break-all;'),
    (0, '.content-container > a',
     'display: inline-block; padding: 0.6em 1.1em; background: var(--accent); color: var(--on-fill); '
     'text-decoration: none; border-radius: var(--radius-sm); font-weight: 600; font-size: 0.9rem; '
     'overflow-wrap: anywhere; max-width: 100%;'),
    (0, '.content-container > a:hover', 'background: var(--accent-ink);'),
    (0, '.content-container > img + a', 'margin-top: 0.75rem;'),
    (0, '.content-container > pre.raw-link',
     'margin: 0; padding: 0.75rem 1rem; background: var(--surface-sunken); border: 1px solid var(--border); '
     'border-radius: var(--radius-sm); font-family: var(--mono); font-size: 0.82rem; white-space: pre-wrap; '
     'word-break: break-all; user-select: all;'),
    (0, '.plugin-buttons', 'display: contents;'),
    (0, '.buttons-container button, .buttons-container a.plugin-button',
     'font: inherit; font-weight: 600; font-size: 0.82rem; padding: 0.5em 0.9em; border: 1px solid var(--border-strong); '
     'border-radius: var(--radius-sm); background: var(--surface); color: var(--ink); cursor: pointer; '
     'transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;'),
    (0, '.buttons-container a.plugin-button', 'display: inline-block; text-decoration: none;'),
    (0, '.buttons-container .plugin-button', 'overflow-wrap: anywhere; max-width: 100%;'),
    (0, '.buttons-container button:hover, .buttons-container a.plugin-button:hover',
     'background: var(--surface-sunken);')]


def test_every_rule_that_names_the_card_box_or_a_plugin_button_is_pinned_whole(client):
    """WebKit sizes a download button's name or a plugin button's label, when its letters alternate in direction, as if
    it could not break, so the card scrolled sideways; both buttons are held to the card by `max-width: 100%`, and the
    download link stays `display: inline-block` (a width limit does nothing on an inline box). Every rule whose
    selector holds `.content-container` or `.plugin-button`, at any depth, is pinned whole (selector, depth and
    declarations), so a width or a display added, changed or taken away there, in any spelling, in a new rule or in
    one of these, fails here. A rule that styles the same elements from another selector (`.message a`) is not seen:
    the page in a browser is the check for that."""
    css = css_blocks(client.get('/static/css/style.css').get_data(as_text=True))
    assert [(depth, selector, ' '.join(body.split())) for depth, selector, body in css
            if re.search(r'\.content-container|\.plugin-button', selector)] == CARD_AND_BUTTON_RULES


def test_a_posts_box_holds_it_in_so_it_reaches_nothing_of_its_card_or_the_page(client):
    """`contain: layout paint` on the box that holds a post keeps all the post draws, what it puts at a fixed place too,
    inside that box and clipped to it: nothing of a post lies over the page or over its card's own buttons, or takes a
    click meant for them. The card's `content-visibility: auto` holds a post in the card only, which the buttons are
    part of, and is there for speed. These two rules alone set either, and no other rule takes it back."""
    css = css_blocks(client.get('/static/css/style.css').get_data(as_text=True))
    assert [(depth, selector, [' '.join(d.split()) for d in body.split(';')
                               if re.match(r'\s*(contain|content-visibility)\s*:', d)])
            for depth, selector, body in css if re.search(r'(?<![\w-])(contain|content-visibility)\s*:', body)] == [
        (0, '.message', ['content-visibility: auto']), (0, '.content-container', ['contain: layout paint'])]


def test_a_markdown_post_makes_one_box_of_each_kind_of_emphasis(client):
    """At most one `em`, one `strong` and one `s` make a box, however many stand inside one another (`display: contents`
    on the others): many nested ones made the browser's layout slow. The text keeps the weight, slant and line-through
    it had, which the page in a browser is the check for."""
    css = css_blocks(client.get('/static/css/style.css').get_data(as_text=True))
    assert [(depth, selector, ' '.join(body.split())) for depth, selector, body in css
            if '.markdown-body' in selector and 'contents' in body] == [
        (0, '.markdown-body em em, .markdown-body strong strong, .markdown-body s s', 'display: contents;')]


def test_a_markdown_posts_lists_and_quotes_are_never_a_letter_wide(client):
    """A list item or a quote inside another is at least 8em wide, however deep: a long text one letter wide is slow to lay
    out. The card scrolls sideways where they don't fit. One that is in no other has the card's width, or a raw HTML
    table's cell, which stays as narrow as it was. What sticks out of a right-to-left block does so on its left, where
    the card can't scroll to, so such a block scrolls by itself, and its lists and quotes are indented on the right."""
    css = css_blocks(client.get('/static/css/style.css').get_data(as_text=True))
    assert [(depth, selector, ' '.join(body.split())) for depth, selector, body in css
            if '.markdown-body' in selector and 'width' in body] == [
        (0, '.markdown-body :is(li, blockquote) :is(li, blockquote)', 'min-width: 8em;')]
    assert [(depth, ' '.join(body.split())) for depth, selector, body in css if selector == '.markdown-body > :dir(rtl)'] == [
        (0, 'overflow-x: auto;')]
    sides = [body for _, selector, body in css if '.markdown-body' in selector and re.search(r'(padding|border|margin)-(left|right)', body)]
    assert sides == [] and sum('inline-start' in body for _, selector, body in css if '.markdown-body' in selector) == 2


def test_code_in_a_markdown_post_reads_from_the_left_also_inside_right_to_left_text(client):
    """A Hebrew list item that holds `rm -rf ./build/` showed `/rm -rf ./build`, and `--force` in a Hebrew sentence
    `force--`: a block that reads from the right took its code with it. Code is left to right and isolated. Each line of
    a code block takes its direction from its own first letter, and its side with it, which has to be said: a list item
    hands its own side down to what it holds in WebKit and Firefox. What the browsers draw is checked by hand
    (docs/deps.md, markdown-it)."""
    css = css_blocks(client.get('/static/css/style.css').get_data(as_text=True))
    assert [(depth, selector, part.strip()) for depth, selector, body in css if '.markdown-body' in selector
            for part in body.split(';') if re.match(r'\s*(direction|unicode-bidi|text-align)\s*:', part)] == [
        (0, '.markdown-body code', 'direction: ltr'), (0, '.markdown-body code', 'unicode-bidi: isolate'),
        (0, '.markdown-body pre code', 'unicode-bidi: plaintext'), (0, '.markdown-body pre code', 'text-align: start')]


def test_the_stylesheet_parser_reads_comments_strings_and_urls_as_a_browser_does():
    """css_blocks is the one parse behind the stylesheet tests: a comment hides what is in it, a quoted string or an
    unquoted url(...) holds a `/*` or a `;` without a comment or a declaration, a brace in one of them or a comment
    never closed fails, and a nested block comes out before its parent, one deeper."""
    assert css_blocks('/* a { b } */ x { c: d }') == [(0, 'x', ' c: d ')]
    assert css_blocks('x { background: url(http://e.x/*a); } y { c: d }') == [
        (0, 'x', ' background: url(http://e.x/*a); '), (0, 'y', ' c: d ')]
    assert css_blocks('x::before { content: "a;b/*c"; } y { c: d }') == [
        (0, 'x::before', ' content: "a;b/*c"; '), (0, 'y', ' c: d ')]
    assert css_blocks('.a[x="b;c"] { d: e }') == [(0, '.a[x="b;c"]', ' d: e ')]
    assert css_blocks('@media (min-width: 900px) { x { c: d } }') == [
        (1, 'x', ' c: d '), (0, '@media (min-width: 900px)', ' x { c: d } ')]
    for bad in ('x { c: d } /* never closed y { c: d }', 'x::before { content: "}"; } y { c: d }',
                'x { background: url(a}b); } y { c: d }', 'x { c: d'):
        with pytest.raises(AssertionError):
            css_blocks(bad)


def test_rtl_capable_is_unicode_15_1s_right_to_left_characters_and_what_stands_among_them(client):
    """RTL_CAPABLE (scripts.js) against Python's unicodedata (Unicode 15.1 in Python 3.13; a newer Python may say
    otherwise, and then the ranges need their review), as the page reads it: on each character's UTF-16 code units (no
    `u` flag, so an astral character matches by its high surrogate). Every assigned character of bidi class R, AL, RLE,
    RLO or RLI matches. What else matches is an assigned character that is no letter (a mark, a punctuation sign)
    standing in a 256-code-point row (U+0500 to U+05FF, say) that holds an assigned R or AL letter (an unassigned code
    point is not checked), never a left-to-right letter or start (L, LRE, LRO, LRI), and no digit or number sign below
    U+10000 (bidi AN and EN). RLM, RLE, RLO and RLI are
    checked apart and make no row, so a range grown into the general punctuation fails. A list of code points just outside the ranges, among them the neighbours
    that a range cut or grown by one would take, must not match; a list of code points inside them (each range's ends,
    the Arabic comma, a vowel mark) must. A range cut short, grown into a left-to-right script or into a row with no
    right-to-left letter, or a changed code point fails one of these."""
    found = RTL_CLASS.findall(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert len(found) == 1, 'one class literal with no flag: a `u` flag would read an astral character whole'
    rtl = re.compile(found[0])

    def units_of(cp):
        if cp > 0xFFFF:
            return chr(0xD800 + ((cp - 0x10000) >> 10)) + chr(0xDC00 + ((cp - 0x10000) & 0x3FF))
        return chr(cp)

    right_to_left = ('R', 'AL', 'RLE', 'RLO', 'RLI')
    left_to_right = ('L', 'LRE', 'LRO', 'LRI')
    formatting = (0x200F, 0x202B, 0x202E, 0x2067)      # RLM, RLE, RLO, RLI: they say nothing about the row they stand in
    rows, matched = set(), {}
    for cp in range(0x110000):
        if 0xD800 <= cp <= 0xDFFF:
            continue                        # surrogates are no characters
        bidi = unicodedata.bidirectional(chr(cp))
        if bidi in ('R', 'AL') and cp not in formatting:
            rows.add(cp >> 8)
        matched[cp] = bool(rtl.search(units_of(cp)))
    missed, strong, stray, digits = [], [], [], []
    for cp, hit in matched.items():
        bidi = unicodedata.bidirectional(chr(cp))
        if bidi in right_to_left and not hit:
            missed.append(f'U+{cp:04X} {bidi}')
        elif hit and bidi in left_to_right:
            strong.append(f'U+{cp:04X} {bidi}')
        elif hit and bidi in ('AN', 'EN') and cp <= 0xFFFF:
            digits.append(f'U+{cp:04X} {bidi}')
        elif hit and bidi and bidi not in right_to_left and cp >> 8 not in rows:
            stray.append(f'U+{cp:04X} {bidi}')
    assert not missed, f'{len(missed)} right-to-left characters missed: {missed[:10]}'
    assert not strong, f'{len(strong)} left-to-right characters caught: {strong[:10]}'
    assert not stray, f'{len(stray)} neutrals caught in a row with no right-to-left letter: {stray[:10]}'
    assert not digits, f'{len(digits)} digits or number signs caught (they are no right-to-left letters): {digits[:10]}'
    outside = ([0x058F, 0x0900, 0xFB1C, 0xFE6F, 0xFEFF, 0x107FF, 0x11000, 0x1E7FF, 0x1F000, 0x00A0, 0xFE0F, 0x1F600]
               + list(range(0x80)) + list(range(0x2010, 0x2028)) + list(range(0x200B, 0x200F)) + [0x2028, 0x2029])
    assert [f'U+{cp:04X}' for cp in outside if matched[cp]] == []
    inside = [0x0590, 0x05D0, 0x0627, 0x060C, 0x064B, 0x066A, 0x10D30, 0x08FF, 0xFB1D, 0xFDFF, 0xFE70, 0xFEFE, 0x200F,
              0x202B, 0x202E, 0x2067, 0x10800, 0x10FFF, 0x1E800, 0x1EFFF, 0x05FF, 0x0606, 0x065F, 0x066D, 0x06DC,
              0x06DE, 0x06EF, 0x06FA, 0x088F, 0x0892, 0x08E1, 0x08E3, 0x10BFF, 0x10C00, 0x1EBFF, 0x1EC00]
    assert [f'U+{cp:04X}' for cp in inside if not matched[cp]] == []


# --- what a template puts into the page's markup ------------------------------------------------------------------
# Every `${...}` of scripts.js (in a template that holds markup or not: `node.innerHTML = `${x}`` holds no `<`), read
# from the file as it is, comments and strings too (code_lines drops the rest of a line after ` // `, inside a
# template's text as well, and a `${...}` there with it), is esc()'d, or is named below with how many times it is used
# and why it is no visitor's text. Each use is counted: a second `${label}` is a new use of a name made for one place,
# and fails here to be looked at. A board's display name is any text its creator typed (clean_display only cuts it),
# and a file post's name is any text a visitor sent.
ESCAPED = {
    'esc(BOARD_DISPLAY)': (2, "the board's name, in its settings title and its strip"),
    'esc(BOARD_RETENTION)': (1, "the timed board's retention, in the settings form"),
    'esc(display)': (1, "the new board's name, in the created-board modal"),
    'esc(display || slug)': (1, "the board's name, in its code modal"),
    'esc(otpauth)': (1, "the setup's link"),
    'esc(secret)': (1, "the setup's secret"),
}
PAGE_MADE = {
    'val': (1, "openSettingsModal's own list of the four permissions"),
    "val === BOARD_PERM ? 'checked' : ''": (1, "one of two literals"),
    'label': (1, "openSettingsModal's own list"),
    'desc': (1, "openSettingsModal's own list"),
    'radios': (1, "the settings form's radios, made of that list alone"),
    'BOARD_PERM': (1, "the board's permission: the server stores one of PERMS only (settings refuses any other)"),
    'permLabel': (1, "a label of the page's own for that permission, else the permission itself"),
    'actions': (1, "the board strip's links and buttons, literals of renderBoardContext"),
}
NOT_MARKUP = {
    'message.id': (2, "the server's own id (generate_random_id: letters and digits), compared with a string and set as "
                      "an element's id property: neither is parsed as markup"),
    'deletes': (1, "the server's count, in the words of a confirm(): plain text"),
    "deletes === 1 ? 'message' : 'messages'": (1, "two fixed words, in the same confirm()"),
    'messageIndex': (1, "the post's id (the server's, letters and digits: deleteMessage(message.id)), in a fetch URL"),
}


def template_expressions(script):
    """Every `${...}` of a script, as written between the braces, braces counted (so a nested `${...}` or a block
    in one is one expression), in order."""
    found, i = [], 0
    while (i := script.find('${', i)) >= 0:
        depth, j = 1, i + 2
        while depth and j < len(script):
            depth += {'{': 1, '}': -1}.get(script[j], 0)
            j += 1
        found.append(script[i + 2:j - 1])
        i = j
    return found


def test_every_value_a_template_puts_into_the_page_is_escaped_or_one_the_page_makes(client):
    script = client.get('/static/js/scripts.js').get_data(as_text=True)
    expressions = template_expressions(script)
    assert not [e for e in expressions if '`' in e], 'a template inside a ${...}: split it, so each is looked at'
    assert len(ESCAPED) + len(PAGE_MADE) + len(NOT_MARKUP) == len({**ESCAPED, **PAGE_MADE, **NOT_MARKUP})   # disjoint
    assert all(re.fullmatch(r'esc\([^()]*\)', e) for e in ESCAPED)
    assert not any(e.startswith('esc(') for e in {**PAGE_MADE, **NOT_MARKUP})
    allowed = {**ESCAPED, **PAGE_MADE, **NOT_MARKUP}
    assert sorted(Counter(expressions).items()) == sorted((e, n) for e, (n, _) in allowed.items())
