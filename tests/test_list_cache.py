'''The board's list, kept until it changes (BoardLists): a list is built at most once per change of its board for each
kind of viewer that may read it (logged in or not), kept while the board's clock reads the same and none of its posts
has expired, and sent with its compressed copies (the brotli made with it, the gzip when first asked for); every change
moves the clock, so it brings a new list. The curl view is printed from the same list.
The clock is read first, before the permission and everything else a list is built from; one build serves every request
that came before it began, and each is answered by what it may see once it has its list.'''
import contextvars
import errno
import gzip
import json
import os
import shlex
import threading
import time
from datetime import datetime

import brotli
import flask
import pyotp
import pytest
from gunicorn.config import Config

import app as wpaste
from conftest import messages, new_board, upload

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GZ = {'Accept-Encoding': 'gzip'}
CURL = {'User-Agent': 'curl/8.5'}

ACTION_BUTTON = '''
    def buttons(post, ctx):
        return [{'label': 'Act', 'kind': 'action'}]
    def action(post, ctx):
        ctx.post_text('stored by the action')
'''


@pytest.fixture(autouse=True)
def plugins_loaded():
    '''The app's own plugin host loads now: its first load moves every loaded board's clock, which would make the
    first list a test asks for one that is not kept. A test with plugin_dir takes its own host's registry itself.'''
    wpaste.plugins.take()
    wpaste.board_lists._pending.clear()     # the load's bumps queued every loaded board: this test starts with none


@pytest.fixture
def builds(monkeypatch):
    '''The boards whose list was built, in order: build_list calls live_rows through the module, once per build.'''
    calls, real = [], wpaste.live_rows
    monkeypatch.setattr(wpaste, 'live_rows', lambda state: calls.append(state.slug) or real(state))
    return calls


def join_started(*threads):
    '''Joins the threads that were started and asserts each finished: a test that fails early (an assert that an event
    came) has not started them all, and a join of one that never ran raises RuntimeError, which hides the failure; a
    join that times out would let the test go on as if the thread had finished.'''
    for t in threads:
        if t.ident is not None:
            t.join(10)
            assert not t.is_alive(), f'the thread {t.name} did not finish'


class SignalWhenHeld:
    '''A lock that works as `inner` does, and sets `event` when the thread named `name` finds it held, before it
    waits.'''
    def __init__(self, inner, event, name):
        self.inner, self.event, self.name = inner, event, name

    def __enter__(self):
        if not self.inner.acquire(blocking=False):
            if threading.current_thread().name == self.name:
                self.event.set()
            self.inner.acquire()
        return self

    def __exit__(self, *exc):
        self.inner.release()


def listed(state, authed=False):
    return wpaste.board_lists.get(state, authed)


def right_after_resolve(monkeypatch, lands):
    '''Runs `lands()` once, in the next request, as soon as resolve has read the permission and the login: where a
    change must land to meet a request that read the old ones, before anything the request reads after resolve.'''
    real, fired = wpaste.resolve, []

    def resolve(*args, **kwargs):
        out = real(*args, **kwargs)
        if not fired:
            fired.append(1)
            contextvars.Context().run(lands)        # a request inside a request would share its flask.g
        return out
    monkeypatch.setattr(wpaste, 'resolve', resolve)
    return fired


def kept(client, prefix, builds):
    '''Asks for the list twice: the second answer comes from the kept list (no build) and is the first one's bytes.'''
    first = client.get(f'{prefix}/messages')
    count = len(builds)
    second = client.get(f'{prefix}/messages')
    assert first.status_code == second.status_code == 200
    assert first.data == second.data and len(builds) == count
    return second.get_json()


def test_a_second_list_is_served_from_the_cache(client, builds):
    client.post('/message', data={'message': 'one'})
    first, second = client.get('/messages'), client.get('/messages')
    assert first.data == second.data and builds == [None]


def test_the_list_is_utf8_json_with_jsonifys_value(client):
    client.post('/message', data={'message': 'ünïcode 漢字'})
    r = client.get('/messages')
    assert 'ünïcode 漢字'.encode() in r.data and b'\\u' not in r.data
    assert json.loads(r.data) == listed(wpaste.default_board).answer
    assert r.headers['Content-Type'] == 'application/json'


def test_a_lone_surrogate_is_escaped_as_ensure_ascii_writes_it():
    out = wpaste.list_json({'label': 'a\ud800b\udfff'})
    assert out == b'{"label":"a\\ud800b\\udfff"}\n' and json.loads(out) == {'label': 'a\ud800b\udfff'}
    pair = {'label': '\ud83d\ude00 and \U0001f600'}         # a pair held as two code points, and the emoji itself
    assert json.loads(wpaste.list_json(pair)) == json.loads(json.dumps(pair)) == {'label': '\U0001f600 and \U0001f600'}


def test_a_plugin_label_with_a_lone_surrogate_keeps_the_list(plugin_dir, client):
    plugin_dir.write('t', "def buttons(post, ctx):\n    return [{'label': 'x\\udc80', 'kind': 'page'}]\n")
    client.post('/message', data={'message': 'hi'})
    r = client.get('/messages')
    assert r.status_code == 200
    assert json.loads(r.data)['messages'][0]['buttons'][0]['label'] == 'x\udc80'


# --- every change brings a new list -----------------------------------------------------------------------------------
# Each change is made on a named board whose list is kept (by its owner, `client`); it returns what the next answer
# must show. The page polls /last-update first (which takes the plugins, and runs a reload), then fetches the list.
# A change with a setup of its own that moves the clock (a login, a retention) calls `renew()` when the setup is done:
# the list kept then is the one the change's own move must differ from. A plugin's load is another such setup, kept by
# the messages() call after it in change_plugin_action, not by renew().
def change_paste(client, prefix, slug, secret, plugin_dir, renew):
    client.post(f'{prefix}/message', data={'message': 'the change'})
    return lambda a: [m['content'] for m in a['messages']][0] == 'the change'


def change_text_file(client, prefix, slug, secret, plugin_dir, renew):
    upload(client, 'text', b'# notes', 'notes.md', prefix)
    return lambda a: a['messages'][0]['filename'] == 'notes.md'


def change_file(client, prefix, slug, secret, plugin_dir, renew):
    upload(client, 'file', b'\x00binary', 'blob.bin', prefix)
    return lambda a: a['messages'][0]['filename'] == 'blob.bin'


def change_delete(client, prefix, slug, secret, plugin_dir, renew):
    mid = messages(client, prefix)[0]['id']
    assert client.post(f'{prefix}/delete/{mid}').status_code == 200
    return lambda a: mid not in [m['id'] for m in a['messages']]


def change_delete_all(client, prefix, slug, secret, plugin_dir, renew):
    assert client.post(f'{prefix}/delete_all').status_code == 200
    return lambda a: a['messages'] == []


def change_perm(client, prefix, slug, secret, plugin_dir, renew):
    assert client.post(f'{prefix}/settings', data={'perm': 'read'}).status_code == 200
    return lambda a: a['perm'] == 'read'


def change_retention(client, prefix, slug, secret, plugin_dir, renew):
    assert client.post(f'{prefix}/settings', data={'retention': '7d'}).status_code == 200
    return lambda a: a['retention'] == '7d'


def change_login(client, prefix, slug, secret, plugin_dir, renew):
    other = wpaste.app.test_client()
    assert other.post(f'{prefix}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200
    return lambda a: True       # the clock only: who is logged in shows in the strip, drawn from the clock's list


def change_logout(client, prefix, slug, secret, plugin_dir, renew):
    other = wpaste.app.test_client()
    assert other.post(f'{prefix}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200
    renew()                     # the list as the login left it: the answer must differ from it by the logout's move
    assert other.post(f'{prefix}/logout').status_code == 200
    return lambda a: True


def change_plugin_file(client, prefix, slug, secret, plugin_dir, renew):
    plugin_dir.write('t', "def buttons(post, ctx):\n    return [{'label': 'New', 'kind': 'page'}]\n")
    return lambda a: a['messages'][0]['buttons'] == [{'plugin': 't', 'label': 'New', 'kind': 'page', 'value': None}]


def change_plugin_action(client, prefix, slug, secret, plugin_dir, renew):
    plugin_dir.write('t', ACTION_BUTTON)
    wpaste.plugins.take()
    mid = messages(client, prefix)[0]['id']             # also keeps the list as the plugin's load left it
    assert client.post(f'{prefix}/p/t/{mid}').status_code == 204
    # The stored post shows only if the clock moved off that kept list's.
    return lambda a: a['messages'][0]['content'] == 'stored by the action'


def change_expired_text(client, prefix, slug, secret, plugin_dir, renew):
    '''A post past its board's retention, met by /text/<id>: live_row purges it, which moves the clock. The row is made
    old by hand, with no clock move, as the passing of time would (the kept list's own expiry is another test's).'''
    assert client.post(f'{prefix}/settings', data={'retention': '1h'}).status_code == 200
    mid = messages(client, prefix)[0]['id']
    renew()                     # the list as the retention's change left it: the purge's own move must differ from it
    index = wpaste.boards.state(slug).index
    row = index[mid]
    index[mid] = [str(float(row[1]) - 7200)] + list(row[2:])
    assert client.get(f'{prefix}/text/{mid}').status_code == 404
    return lambda a: mid not in [m['id'] for m in a['messages']]


CHANGES = [change_paste, change_text_file, change_file, change_delete, change_delete_all, change_perm,
           change_retention, change_login, change_logout, change_plugin_file, change_plugin_action,
           change_expired_text]


@pytest.mark.parametrize('change', CHANGES, ids=[c.__name__[len('change_'):] for c in CHANGES])
def test_each_change_brings_a_new_list(plugin_dir, client, builds, change):
    slug, secret = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'already there'})
    wpaste.plugins.take()                               # the test's plugin host loads (and moves the clocks) now
    before = kept(client, prefix, builds)

    def renew():
        before.clear()
        before.update(kept(client, prefix, builds))

    shows = change(client, prefix, slug, secret, plugin_dir, renew)
    clock = client.get(f'{prefix}/last-update').get_json()['last_update']
    answer = client.get(f'{prefix}/messages').get_json()
    assert answer['last_update'] != before['last_update'] and answer['last_update'] == clock
    assert shows(answer)


# --- every change is written before the clock moves -------------------------------------------------------------------
# A list never carries a clock newer than anything in it: each writer writes first and moves the clock after. A case
# makes its change through the routes and says what must already hold when the board's clock moves; BoardState.bump is
# wrapped, and `holds()` is asked as each bump of that board begins. Moved before its write, a visitor's fetch between
# the two would be kept under the new clock without the change, until the board's next one.
def on_disk(state):
    '''Every row of the board has its file: a post is whole (file, then row) before the clock moves, so a list built
    between the row and the file write, or a visitor who opens the post then, never meets a row with no file.'''
    return all(os.path.exists(row[2]) for row in list(state.index.values()))


def written_paste(client, prefix, slug, secret, plugin_dir):
    state = wpaste.boards.state(slug)
    rows = len(state.index)

    def change():
        assert client.post(f'{prefix}/message', data={'message': 'the change'}).status_code == 200
    return change, lambda: len(state.index) == rows + 1 and on_disk(state)


def written_text_file(client, prefix, slug, secret, plugin_dir):
    state = wpaste.boards.state(slug)
    rows = len(state.index)

    def change():
        assert upload(client, 'text', b'# notes', 'notes.md', prefix).status_code == 200
    return change, lambda: len(state.index) == rows + 1 and on_disk(state)


def written_file(client, prefix, slug, secret, plugin_dir):
    state = wpaste.boards.state(slug)
    rows = len(state.index)

    def change():
        assert upload(client, 'file', b'\x00binary', 'blob.bin', prefix).status_code == 200
    return change, lambda: len(state.index) == rows + 1 and on_disk(state)


def written_delete(client, prefix, slug, secret, plugin_dir):
    state = wpaste.boards.state(slug)
    mid = messages(client, prefix)[0]['id']
    path = state.index[mid][2]

    def change():
        assert client.post(f'{prefix}/delete/{mid}').status_code == 200
    return change, lambda: mid not in state.index and not os.path.exists(path)


def written_delete_all(client, prefix, slug, secret, plugin_dir):
    state = wpaste.boards.state(slug)
    paths = [row[2] for row in state.index.values()]

    def change():
        assert client.post(f'{prefix}/delete_all').status_code == 200
    return change, lambda: len(state.index) == 0 and not any(os.path.exists(path) for path in paths)


def written_settings(client, prefix, slug, secret, plugin_dir):
    def change():
        assert client.post(f'{prefix}/settings', data={'perm': 'read', 'retention': '7d'}).status_code == 200

    def holds():
        m = wpaste.boards.meta(slug)
        return (m['perm'], m['retention']) == ('read', '7d')
    return change, holds


def written_login(client, prefix, slug, secret, plugin_dir):
    # The board already holds as many sessions as it keeps, so the login evicts the oldest.
    while len(wpaste.boards._tokens(slug)) < wpaste.boards.max_sessions:
        other = wpaste.app.test_client()
        assert other.post(f'{prefix}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200
    before = wpaste.boards._tokens(slug)
    visitor = wpaste.app.test_client()

    def change():
        assert visitor.post(f'{prefix}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200

    def holds():
        now = wpaste.boards._tokens(slug)
        return len(now) == len(before) and now[:-1] == before[1:]
    return change, holds


def written_logout(client, prefix, slug, secret, plugin_dir):
    visitor = wpaste.app.test_client()
    assert visitor.post(f'{prefix}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200
    token = wpaste.boards._tokens(slug)[-1]

    def change():
        assert visitor.post(f'{prefix}/logout').status_code == 200
    return change, lambda: token not in wpaste.boards._tokens(slug)


def written_plugin_load(client, prefix, slug, secret, plugin_dir):
    plugin_dir.write('t', "def buttons(post, ctx):\n    return [{'label': 'New', 'kind': 'page'}]\n")
    before = wpaste.plugins.current()
    return wpaste.plugins.take, lambda: wpaste.plugins.current() is not before


def written_plugin_action(client, prefix, slug, secret, plugin_dir):
    plugin_dir.write('t', ACTION_BUTTON)
    wpaste.plugins.take()
    mid = messages(client, prefix)[0]['id']
    state = wpaste.boards.state(slug)
    rows = len(state.index)

    def change():
        assert client.post(f'{prefix}/p/t/{mid}').status_code == 204
    return change, lambda: len(state.index) == rows + 1 and on_disk(state)


def written_purge(client, prefix, slug, secret, plugin_dir):
    # A post past its board's retention, met by /text/<id>: made old by hand, with no clock move.
    assert client.post(f'{prefix}/settings', data={'retention': '1h'}).status_code == 200
    state = wpaste.boards.state(slug)
    mid = messages(client, prefix)[0]['id']
    path = state.index[mid][2]
    row = state.index[mid]
    state.index[mid] = [str(float(row[1]) - 7200)] + list(row[2:])

    def change():
        assert client.get(f'{prefix}/text/{mid}').status_code == 404
    return change, lambda: mid not in state.index and not os.path.exists(path)


WRITTEN_FIRST = [written_paste, written_text_file, written_file, written_delete, written_delete_all, written_settings,
                 written_login, written_logout, written_plugin_load, written_plugin_action, written_purge]


@pytest.mark.parametrize('case', WRITTEN_FIRST, ids=[c.__name__[len('written_'):] for c in WRITTEN_FIRST])
def test_every_change_is_written_before_the_clock_moves(plugin_dir, client, monkeypatch, case):
    slug, secret = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'already there'})
    wpaste.plugins.take()
    change, holds = case(client, prefix, slug, secret, plugin_dir)
    state, seen, real = wpaste.boards.state(slug), [], wpaste.BoardState.bump

    def bump(self):
        if self is state:
            seen.append(holds())
        return real(self)
    monkeypatch.setattr(wpaste.BoardState, 'bump', bump)
    change()
    assert seen and all(seen)


def test_a_page_load_loads_the_plugins_before_it_answers(plugin_dir, client, builds):
    '''A server that has just started has loaded no plugins, and the page's first two /messages go out together: the
    one that lost the reload's try-lock built its list with no plugins, and the first whole list showed no plugin
    buttons until the next poll. The page load loads them, so the load's clock move comes before those fetches are
    asked for, and the first list is whole, at the board's clock, and kept. (Only the request that wins the reload
    lock loads and waits for the import; one that finds a load under way goes on at once with the plugins it has.
    This test has one request: the winner.)'''
    plugin_dir.write('t', "def buttons(post, ctx):\n    return [{'label': 'Open', 'kind': 'page'}]\n")
    client.post('/message', data={'message': 'hi'})
    assert wpaste.plugins.current().plugins == {}              # the test's host has not loaded yet, as at a start
    assert client.get('/').status_code == 200
    assert list(wpaste.plugins.current().plugins) == ['t']
    first = client.get('/messages').get_json()
    assert first['messages'][0]['buttons'] == [{'plugin': 't', 'label': 'Open', 'kind': 'page', 'value': None}]
    assert first['last_update'] == wpaste.default_board.last_update
    assert client.get('/messages').get_json() == first and len(builds) == 1


def test_a_plugin_change_reaches_a_list_asked_for_on_its_own(plugin_dir, client, builds):
    '''With no poll of /last-update between (a page's first list, the wpaste command), /messages notices a plugin
    change itself, as README promises: its check reloads and moves the clock, so the kept list is not served.'''
    client.post('/message', data={'message': 'hi'})
    wpaste.plugins.take()
    kept(client, '', builds)
    plugin_dir.write('t', "def buttons(post, ctx):\n    return [{'label': 'New', 'kind': 'page'}]\n")
    assert messages(client)[0]['buttons'] == [{'plugin': 't', 'label': 'New', 'kind': 'page', 'value': None}]
    kept(client, '', builds)


# --- what changes the list without moving the clock -------------------------------------------------------------------
def test_a_post_that_expires_leaves_the_list_though_no_clock_moved(client, monkeypatch):
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 3600)
    client.post('/message', data={'message': 'soon gone'})
    [m] = messages(client)
    path = wpaste.mainIndex[m['id']][2]
    assert client.get('/messages').get_json()['messages'] == [m]       # kept
    now = time.time()
    monkeypatch.setattr(wpaste.time, 'time', lambda: now + 3601)
    assert messages(client) == []
    assert not os.path.exists(path)


def test_a_list_expires_with_its_oldest_post(client, monkeypatch):
    '''Two posts, the older one 3,000 s old of 3,600: 700 s on, past its expiry, the list is built again, though the
    newer post still has 2,900 s left (the list's expiry is the oldest listed post's, not the newest's).'''
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 3600)
    client.post('/message', data={'message': 'old'})
    [old_id] = list(wpaste.mainIndex)
    client.post('/message', data={'message': 'new'})
    row = wpaste.mainIndex[old_id]
    wpaste.mainIndex[old_id] = [str(float(row[1]) - 3000)] + list(row[2:])      # before any list is built
    now = time.time()
    assert [m['content'] for m in messages(client)] == ['new', 'old']
    monkeypatch.setattr(wpaste.time, 'time', lambda: now + 700)
    assert [m['content'] for m in messages(client)] == ['new']


def test_a_file_removed_by_hand_leaves_the_list_at_the_next_sweep(client):
    '''No supported path removes a post's file while the server runs (the admin commands run with it stopped): the
    kept list still lists it until the sweep, which purges the row and moves the clock, as an open page sees it.'''
    client.post('/message', data={'message': 'removed by hand'})
    [m] = messages(client)
    os.remove(wpaste.mainIndex[m['id']][2])
    assert messages(client) == [m]
    wpaste.sweep()
    assert messages(client) == []


# --- whose list ------------------------------------------------------------------------------------------------------
def test_viewers_get_their_own_list(plugin_dir, client, builds):
    plugin_dir.write('t', ACTION_BUTTON)
    slug, _ = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'hi'})
    wpaste.plugins.take()
    anon = wpaste.app.test_client()
    builds.clear()
    owner_answer, anon_answer = client.get(f'{prefix}/messages').get_json(), anon.get(f'{prefix}/messages').get_json()
    assert len(builds) == 2
    assert owner_answer['authed'] is True and anon_answer['authed'] is False
    assert {**owner_answer, 'authed': False} == anon_answer
    assert owner_answer['messages'][0]['buttons'][0]['kind'] == 'action'
    assert client.get(f'{prefix}/messages').get_json() == owner_answer
    assert anon.get(f'{prefix}/messages').get_json() == anon_answer
    assert len(builds) == 2
    assert {a: e.answer['authed'] for a, e in wpaste.boards.state(slug).lists.items()} == {True: True, False: False}
    client.post(f'{prefix}/settings', data={'perm': 'read'})
    for order in ((client, anon), (anon, client)):
        if order[0] is anon:
            client.post(f'{prefix}/message', data={'message': 'a change'})
        answers = {c: c.get(f'{prefix}/messages').get_json() for c in order}
        assert answers[anon]['messages'][0]['buttons'] == []
        assert answers[client]['messages'][0]['buttons'] == [
            {'plugin': 't', 'label': 'Act', 'kind': 'action', 'value': None}]


def test_a_settings_change_after_the_permission_was_read_is_in_the_list(client, monkeypatch):
    '''A settings change lands after resolve read 'read' (the perm is written, then the clock moves, as board_settings
    does): the list is built after it, from the permission as it is, so the answer says 'append' under the change's
    clock. (An answer that says 'read' under that clock would leave the page the old permission's controls until the
    board's next change.)'''
    slug, _ = new_board(client, 'read')
    prefix = f'/b/{slug}'
    state = wpaste.boards.state(slug)
    client.post(f'{prefix}/message', data={'message': 'hi'})
    anon = wpaste.app.test_client()
    before = anon.get(f'{prefix}/messages').get_json()

    def the_owner_makes_it_append():
        assert wpaste.boards.set_perm(slug, 'append')
        state.bump()
    fired = right_after_resolve(monkeypatch, the_owner_makes_it_append)
    racing = anon.get(f'{prefix}/messages').get_json()
    assert fired and racing['perm'] == 'append' and racing['last_update'] == state.last_update != before['last_update']


@pytest.mark.parametrize('rebuilt_first', [False, True])
def test_a_logout_after_the_login_was_read_is_in_the_answer(client, monkeypatch, rebuilt_first):
    '''The session is logged out after resolve read it as live (the token is revoked, then the clock moves, as
    board_logout does): the answer says logged out, under the logout's clock, though the request asked for the list of
    those who are logged in. Also when the background rebuild has made that list before the request looks
    (rebuilt_first): it is another session's to have.'''
    slug, _ = new_board(client, 'append')
    prefix = f'/b/{slug}'
    state = wpaste.boards.state(slug)
    client.post(f'{prefix}/message', data={'message': 'hi'})
    before = client.get(f'{prefix}/messages').get_json()

    def the_session_is_logged_out():
        wpaste.boards.revoke_token(slug, wpaste.boards._tokens(slug)[-1])
        state.bump()
        if rebuilt_first:
            wpaste.board_lists.run_pending()
            assert state.lists[True].clock == state.last_update
    fired = right_after_resolve(monkeypatch, the_session_is_logged_out)
    racing = client.get(f'{prefix}/messages').get_json()
    assert before['authed'] is True and fired and racing['authed'] is False
    assert racing['last_update'] == state.last_update != before['last_update']


def test_a_request_that_read_the_old_perm_takes_the_new_perms_list(client, builds, monkeypatch):
    '''A request read the perm before a settings change, whose background rebuild has kept both viewers' lists: nothing
    of what the request read goes into a list, so it takes the visitors' one as the rebuild made it.'''
    slug, _ = new_board(client, 'read')
    state = wpaste.boards.state(slug)
    client.post(f'/b/{slug}/message', data={'message': 'hi'})
    wpaste.plugins.take()

    def the_change_and_its_round():
        client.post(f'/b/{slug}/settings', data={'perm': 'append'})
        wpaste.board_lists.run_pending()
        made.update(state.lists)
        builds.clear()
    made = {}
    fired = right_after_resolve(monkeypatch, the_change_and_its_round)
    answer = wpaste.app.test_client().get(f'/b/{slug}/messages')
    assert fired and answer.data == made[False].body and answer.get_json()['perm'] == 'append'
    assert {a: e.answer['perm'] for a, e in made.items()} == {True: 'append', False: 'append'}
    assert builds == [] and state.lists == made


# --- the clock and the build -----------------------------------------------------------------------------------------
def test_the_lists_clock_is_read_before_the_plugins_are_read(client, monkeypatch):
    '''A reload's bump follows its swap: a clock read before the registry is read names a list at least as new as it.
    Read after, another thread's reload between the two would stamp a list built with the old plugins with the new
    clock, which every visitor would then be served until the next change. A request's build and the rebuild's are the
    same.'''
    client.post('/message', data={'message': 'hi'})
    real, landed = wpaste.plugins.current, []

    def a_reload_lands(*args):
        registry = real(*args)
        if len(landed) < 2:
            landed.append(1)
            wpaste.bump_loaded_boards()
        return registry

    state = wpaste.default_board
    before = state.last_update
    monkeypatch.setattr(wpaste.plugins, 'current', a_reload_lands)
    answer = client.get('/messages').get_json()
    assert answer['last_update'] == before and state.last_update != before
    assert not wpaste.list_is_current(state.lists[False], state)            # out of date as it was made
    before = state.last_update
    wpaste.board_lists._pending.clear()
    wpaste.board_lists._refresh(state)                      # the rebuild's round: the second reload lands in it
    assert len(landed) == 2 and state.lists[False].clock == before != state.last_update


def test_a_list_built_across_a_change_goes_to_nobody_who_comes_later(client, builds, monkeypatch):
    '''A change lands while a list is built: it is out of date as it is made (its clock is the one before the change),
    so the page that gets it fetches again, and the next request (or the rebuild: the change has queued the board)
    builds the list anew.'''
    client.post('/message', data={'message': 'before'})
    counting = wpaste.live_rows          # the builds fixture's wrapper
    landed = []

    def a_post_lands_meanwhile(state):
        rows = counting(state)
        if not landed:
            landed.append(None)               # the guard first: a paste that built a list would come back here
            landed[0] = wpaste.store_paste(state, 'landed meanwhile')
        return rows

    monkeypatch.setattr(wpaste, 'live_rows', a_post_lands_meanwhile)
    first = client.get('/messages').get_json()
    assert [m['content'] for m in first['messages']] == ['before']
    assert first['last_update'] != wpaste.default_board.last_update
    second = client.get('/messages').get_json()
    assert len(builds) == 2
    assert [m['content'] for m in second['messages']] == ['landed meanwhile', 'before']
    assert second['last_update'] != first['last_update']
    assert wpaste.list_is_current(wpaste.default_board.lists[False], wpaste.default_board)


def test_requests_that_miss_together_wait_for_one_build(client, monkeypatch):
    '''A request that misses while its list is being built waits for that build, then finds its list kept: one build.
    The second request is seen to wait for the first's build lock (SignalWhenHeld) before the build may finish, so
    without the wait it would build too; the test waits on events, not on time.'''
    client.post('/message', data={'message': 'hi'})
    state = wpaste.default_board
    real_rows = wpaste.live_rows
    calls, first_in, release, second_waiting = [], threading.Event(), threading.Event(), threading.Event()

    def held(st):
        calls.append(st.slug)
        first_in.set()
        assert release.wait(10)
        return real_rows(st)

    monkeypatch.setattr(wpaste, 'live_rows', held)
    monkeypatch.setitem(state.build_locks, False, SignalWhenHeld(state.build_locks[False], second_waiting, 'second'))
    answers = {}

    def get(name):
        answers[name] = wpaste.app.test_client().get('/messages').data

    first = threading.Thread(target=get, args=('first',), name='first')
    second = threading.Thread(target=get, args=('second',), name='second')
    first.start()
    try:
        assert first_in.wait(10)
        second.start()
        assert second_waiting.wait(10)
    finally:
        release.set()
        join_started(first, second)
    assert answers['first'] == answers['second'] and json.loads(answers['first'])['messages'][0]['content'] == 'hi'
    assert calls == [None]


class CountsWaiting:
    '''A lock that works as a Lock does, and counts in `waiting` each thread that finds it held, before it waits.'''
    def __init__(self):
        self.inner, self.waiting = threading.Lock(), threading.Semaphore(0)

    def __enter__(self):
        if not self.inner.acquire(blocking=False):
            self.waiting.release()
            self.inner.acquire()

    def __exit__(self, *exc):
        self.inner.release()


@pytest.mark.parametrize('outdated_by', ['a post', 'an expiry'])
def test_requests_that_wait_while_the_board_changes_share_the_next_build(client, monkeypatch, outdated_by):
    '''A build is under way, and eight requests come, one after the other, each after another post. The build in flight
    was begun before any of them and serves none; the next one was begun after the last came, so it serves them all,
    though it too is out of date as it is made: by a post that lands in it, or by its oldest post, which expires.'''
    now, shift = time.time, [0]
    monkeypatch.setattr(wpaste.time, 'time', lambda: now() + shift[0])
    if outdated_by == 'an expiry':
        monkeypatch.setattr(wpaste, 'RETENTION_TIME', 3600)
    client.post('/message', data={'message': 'before'})
    state, real_rows = wpaste.default_board, wpaste.live_rows
    lock, first_in, release, calls = CountsWaiting(), threading.Event(), threading.Event(), []
    monkeypatch.setitem(state.build_locks, False, lock)

    def changing(st):
        rows = real_rows(st)
        calls.append(1)
        if len(calls) == 1:
            first_in.set()
            assert release.wait(10)
        elif outdated_by == 'a post':
            wpaste.store_paste(st, 'lands in a build')
        else:
            shift[0] += 3601
        return rows
    monkeypatch.setattr(wpaste, 'live_rows', changing)
    answers = {}

    def get(i):
        answers[i] = client.application.test_client().get('/messages').get_json()
    first = threading.Thread(target=get, args=('first',))
    waiting = [threading.Thread(target=get, args=(i,)) for i in range(8)]
    first.start()
    try:
        assert first_in.wait(10)
        for i, thread in enumerate(waiting):
            wpaste.store_paste(state, f'post {i}')
            thread.start()
            assert lock.waiting.acquire(timeout=10)
    finally:
        release.set()
        join_started(first, *waiting)
    assert len(calls) == 2 and not wpaste.list_is_current(state.lists[False], state)
    assert [m['content'] for m in answers['first']['messages']] == ['before']
    everything = [f'post {i}' for i in reversed(range(8))] + ['before']
    for i in range(8):
        assert [m['content'] for m in answers[i]['messages']] == everything
        assert answers[i]['last_update'] == state.lists[False].clock


def test_a_request_takes_no_list_that_was_begun_before_it_came(client, monkeypatch):
    '''The build in flight has read the posts when another lands and the request comes: that list lacks the post, so the
    request, whose visitor may have sent it, waits and gets the next one.'''
    client.post('/message', data={'message': 'one'})
    state, lock, answers = wpaste.default_board, CountsWaiting(), {}
    monkeypatch.setitem(state.build_locks, False, lock)
    request = threading.Thread(target=lambda: answers.update(entry=listed(state)))
    with lock:                                          # a build of this list is under way
        in_flight = wpaste.build_list(state, False)
        wpaste.store_paste(state, 'two')
        request.start()
        assert lock.waiting.acquire(timeout=10)
        state.lists[False] = in_flight
    join_started(request)
    assert [m['content'] for m in answers['entry'].answer['messages']] == ['two', 'one']
    assert state.lists[False] is answers['entry']


def test_a_change_after_a_builds_reads_is_in_a_later_requests_list(client, monkeypatch):
    '''A build has read the clock and the permission when the permission changes, and a request comes: it takes no list
    that was begun before it came, so it waits and gets the next one, with the new permission. (A build is stamped as
    begun before its first read.)'''
    slug, _ = new_board(client, 'append')
    client.post(f'/b/{slug}/message', data={'message': 'one'})
    state, lock, answers = wpaste.boards.state(slug), CountsWaiting(), {}
    monkeypatch.setitem(state.build_locks, False, lock)
    reading, go, real, first = threading.Event(), threading.Event(), wpaste.boards.meta, []

    def held(name):
        meta = real(name)
        if not first and not flask.has_request_context():       # the build's read, not resolve's
            first.append(1)
            reading.set()
            assert go.wait(10)
        return meta
    monkeypatch.setattr(wpaste.boards, 'meta', held)

    def get(name):
        answers[name] = wpaste.app.test_client().get(f'/b/{slug}/messages').get_json()
    one, two = threading.Thread(target=get, args=('one',)), threading.Thread(target=get, args=('two',))
    one.start()
    try:
        assert reading.wait(10)
        assert wpaste.boards.set_perm(slug, 'read')
        state.bump()
        two.start()
        assert lock.waiting.acquire(timeout=10)
    finally:
        go.set()
        join_started(one, two)
    assert answers['two']['perm'] == 'read'


def test_a_list_that_lacks_a_post_is_for_those_who_waited_and_nobody_later(client, builds, monkeypatch):
    '''A post's file can't be read (a restore as root, a bad sector): the requests that wait for one build share its
    list, as any other, and it is current for nobody, so a later one builds anew, and has the post once it can be
    read.'''
    client.post('/message', data={'message': 'there all the time'})
    state, lock, answers, real = wpaste.default_board, CountsWaiting(), [], wpaste.read_text
    monkeypatch.setitem(state.build_locks, False, lock)

    def fails(path):
        raise OSError(errno.EIO, 'Input/output error')
    monkeypatch.setattr(wpaste, 'read_text', fails)
    waiting = [threading.Thread(target=lambda: answers.append(len(listed(state).answer['messages']))) for _ in range(3)]
    with lock:
        for thread in waiting:
            thread.start()
            assert lock.waiting.acquire(timeout=10)
    join_started(*waiting)
    assert answers == [0, 0, 0] and len(builds) == 1
    assert listed(state).answer['messages'] == [] and len(builds) == 2
    monkeypatch.setattr(wpaste, 'read_text', real)
    assert len(listed(state).answer['messages']) == 1 and len(builds) == 3


# --- the curl view ---------------------------------------------------------------------------------------------------
def test_the_curl_view_is_printed_from_the_kept_list(client, builds, monkeypatch):
    '''Its text is made once for each list, as the gzip is: a second view of the same list builds nothing and makes no
    text again, and each request gets the server's address as it asked for it, in the links and in the hint.'''
    client.post('/message', data={'message': 'first line\n\tsecond \x1b[31m\n\n'})
    upload(client, 'file', b'x', 'a\x07.bin')
    wpaste.plugins.take()
    file, text = messages(client)

    def view(address):
        ts = {m['id']: datetime.fromtimestamp(m['timestamp']).strftime('%Y-%m-%d %H:%M:%S') for m in (file, text)}
        rule = '-' * 60
        return ('wpaste — public board\n=====================\n'
                f"[{ts[file['id']]}] {file['id']} file  {address}/file/{file['id']}  (a_.bin)\n{rule}\n"
                f"[{ts[text['id']]}] {text['id']} text\nfirst line\n\tsecond _[31m\n{rule}\n"
                f'\npost: curl -d "message=hello" {address}/message\n')
    assert client.get('/', headers=CURL, base_url='http://one.example:8080').get_data(as_text=True) == view(
        'http://one.example:8080')
    built = len(builds)

    def read_again(*args, **kwargs):
        raise AssertionError('the view was made again')
    monkeypatch.setattr(wpaste, 'read_text', read_again)
    monkeypatch.setattr(wpaste, 'terminal_text', read_again)
    r = client.get('/', headers=CURL, base_url='https://two.example')
    assert r.get_data(as_text=True) == view('https://two.example') and len(builds) == built


def test_a_named_boards_curl_view_names_its_permission_the_code_and_its_own_address(client):
    '''The line it prints for sending a post is copied as it is: without the board in it the post of a private board's
    owner would go to the public one.'''
    slug, secret = new_board(client)
    upload(client, 'file', b'x', 'a.bin', prefix=f'/b/{slug}')
    mid = messages(client, f'/b/{slug}')[0]['id']
    view = wpaste.app.test_client().get(f'/b/{slug}', headers={**CURL, 'X-TOTP': pyotp.TOTP(secret).now()},
                                        base_url='http://h.example').get_data(as_text=True)
    assert view.startswith(f"wpaste — board '{slug}' (private)\n")
    assert f' {mid} file  http://h.example/b/{slug}/file/{mid}  (a.bin)\n' in view
    assert view.endswith(f"\npost: curl -d \"message=hello\"  -H 'X-TOTP: <code>' http://h.example/b/{slug}/message\n")


def test_a_long_curl_view_is_not_joined_in_memory(client, monkeypatch):
    '''It is copied for each request otherwise, all of it. In pieces it is the same view, of a length that is known.'''
    fill(client)
    upload(client, 'file', b'x', 'a.bin')
    whole = client.get('/', headers=CURL).data
    for bound in ('ANSWER_IN_MEMORY', 'SOCKET_TAKES'):
        monkeypatch.setattr(wpaste, bound, 100)
    with wpaste.app.test_request_context('/', headers=CURL):
        assert isinstance(pieces := wpaste.render_plaintext(None), list) and b''.join(pieces) == whole
    for method in ('GET', 'HEAD'):
        r = client.open('/', method=method, headers=CURL)
        assert r.data == (whole if method == 'GET' else b'') and r.headers['Content-Length'] == str(len(whole))


def test_the_curl_view_prints_no_address_longer_than_one_can_be(client):
    client.post('/message', data={'message': 'a post'})
    for length, status in (253, 200), (254, 400):
        host = ('a' * 49 + '.') * 5 + 'a' * (length - 250)
        r = client.get('/', headers=CURL, base_url=f'https://{host}:65535')
        assert r.status_code == status and (host.encode() in r.data) == (status == 200)


def test_the_curl_view_says_empty_only_of_a_board_with_no_posts(client, monkeypatch):
    assert '\n(empty)\n\npost: ' in client.get('/', headers=CURL).get_data(as_text=True)
    client.post('/message', data={'message': 'there all the time'})

    def fails(path):
        raise OSError(errno.EIO, 'Input/output error')
    monkeypatch.setattr(wpaste, 'read_text', fails)
    r = client.get('/', headers=CURL)
    assert r.status_code == 200 and '=\n\npost: ' in r.get_data(as_text=True)


# --- what lands while a request waits for its list --------------------------------------------------------------------
def lands_at(monkeypatch, point, change):
    '''Makes `change` once, at one point of the next list request: 'before the wait' (resolve has read who asks),
    'during the build' (it has read the board) or 'before the answer' (the request has its list).'''
    where, name = {'before the wait': (wpaste, 'resolve'), 'during the build': (wpaste, 'live_rows'),
                   'before the answer': (wpaste.board_lists, 'get')}[point]
    real, landed = getattr(where, name), []

    def then_the_change(*args, **kwargs):
        out = real(*args, **kwargs)
        if not landed:
            landed.append(1)
            contextvars.Context().run(change)       # a request inside a request would share its flask.g
        return out
    monkeypatch.setattr(where, name, then_the_change)
    return landed


POINTS = ['before the wait', 'during the build', 'before the answer']


@pytest.mark.parametrize('point', POINTS)
@pytest.mark.parametrize('level, status', [('append', 200), ('private', 401)])
def test_a_logout_while_a_request_waits_is_in_its_answer(plugin_dir, client, monkeypatch, point, level, status):
    '''Whoever is logged out by the time the answer is made gets what a visitor gets.'''
    plugin_dir.write('t', ACTION_BUTTON)
    slug, secret = new_board(client, level)
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'hi'})
    wpaste.plugins.take()
    other = client.application.test_client()
    assert other.post(f'{prefix}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200
    same_session = client.application.test_client()
    same_session.set_cookie('session', other.get_cookie('session').value)
    landed = lands_at(monkeypatch, point, lambda: other.post(f'{prefix}/logout'))
    r = same_session.get(f'{prefix}/messages')
    assert landed and r.status_code == status
    if status == 200:
        assert r.get_json()['authed'] is False and r.get_json()['last_update'] == wpaste.boards.state(slug).last_update


@pytest.mark.parametrize('point', POINTS)
@pytest.mark.parametrize('path, headers', [('/messages', {}), ('/messages?limit=1', {}), ('', CURL)],
                         ids=['list', 'short', 'curl'])
def test_a_board_closed_while_a_request_waits_shows_a_visitor_nothing(client, monkeypatch, point, path, headers):
    slug, _ = new_board(client, 'read')
    client.post(f'/b/{slug}/message', data={'message': 'the post'})
    wpaste.plugins.take()
    landed = lands_at(monkeypatch, point, lambda: client.post(f'/b/{slug}/settings', data={'perm': 'private'}))
    r = client.application.test_client().get(f'/b/{slug}{path}', headers=headers)
    assert landed and r.status_code == 401 and r.get_json()['auth_required'] is True and b'the post' not in r.data
    wpaste.board_lists.run_pending()
    state = wpaste.boards.state(slug)
    assert state.lists[False] is None and wpaste.list_is_current(state.lists[True], state)


def test_a_board_closed_and_opened_again_while_a_request_waits_gives_its_list(client, monkeypatch):
    '''The build finds the board closed to visitors and makes no list; by the time the request asks again who may read,
    the board is open: it gets the list, built then.'''
    slug, _ = new_board(client, 'read')
    client.post(f'/b/{slug}/message', data={'message': 'hi'})
    wpaste.plugins.take()
    real, made = wpaste.build_list, []

    def then_opened(*args):
        made.append(real(*args))
        if len(made) == 1:
            contextvars.Context().run(client.post, f'/b/{slug}/settings', data={'perm': 'read'})
        return made[-1]
    monkeypatch.setattr(wpaste, 'build_list', then_opened)
    lands_at(monkeypatch, 'before the wait', lambda: client.post(f'/b/{slug}/settings', data={'perm': 'private'}))
    assert [m['content'] for m in messages(client.application.test_client(), f'/b/{slug}')] == ['hi']
    assert len(made) == 2 and made[0] is None


@pytest.mark.parametrize('point', POINTS)
def test_a_post_deleted_while_a_request_waits_is_gone_or_the_clock_is_the_one_before(client, monkeypatch, point):
    '''So a page that drew it fetches the list again.'''
    client.post('/message', data={'message': 'stays'})
    client.post('/message', data={'message': 'goes'})
    mid, state = messages(client)[0]['id'], wpaste.default_board
    state.bump()                            # the next request builds
    before = state.last_update
    landed = lands_at(monkeypatch, point, lambda: client.post(f'/delete/{mid}'))
    answer = client.get('/messages').get_json()
    assert landed and state.last_update != before
    assert answer['last_update'] == (state.last_update if point == 'before the wait' else before)
    listed_there = [m['content'] for m in answer['messages']]
    assert listed_there == (['goes', 'stays'] if point == 'before the answer' else ['stays'])


@pytest.mark.parametrize('point', POINTS)
@pytest.mark.parametrize('again', [None, 'private', 'public'])
@pytest.mark.parametrize('by', ['session', 'code', 'nobody'])
def test_a_board_deleted_while_a_request_waits_is_not_answered_for(client, monkeypatch, point, again, by):
    '''Deleted, or deleted and set up again under its name: neither the old board's list nor the new one's, whoever
    asked: a login to the board before is none to the new one.'''
    slug, secret = new_board(client, 'public')
    client.post(f'/b/{slug}/message', data={'message': 'of the board before'})
    wpaste.plugins.take()

    def replaced():
        state = wpaste.boards.state(slug)
        wpaste.boards.delete(slug)
        state.bump()
        if again:
            wpaste.boards.create(slug, slug, again)
            wpaste.store_paste(wpaste.boards.state(slug), 'of the new board')
    landed = lands_at(monkeypatch, point, replaced)
    who = client if by == 'session' else client.application.test_client()
    r = who.get(f'/b/{slug}/messages', headers={'X-TOTP': pyotp.TOTP(secret).now()} if by == 'code' else {})
    assert landed and r.status_code == (401 if again == 'private' and by != 'code' else 404)
    assert b'of the' not in r.data


def test_a_code_is_tried_once_however_often_a_request_asks_who_it_is(client, monkeypatch):
    '''A list request asks again once it has its list: a wrong code counts once, and a right one that runs out while the
    request waits is not wrong by then.'''
    slug, secret = new_board(client, 'read')
    client.post(f'/b/{slug}/message', data={'message': 'hi'})
    anon, tried, real = client.application.test_client(), [], wpaste.boards.try_code

    def once(*args):
        tried.append(real(*args))
        return tried[-1]
    monkeypatch.setattr(wpaste.boards, 'try_code', once)
    right = pyotp.TOTP(secret).now()
    for code, authed in ((right, True), ('000000' if right != '000000' else '000001', False)):
        tried.clear()
        r = anon.get(f'/b/{slug}/messages', headers={'X-TOTP': code})
        assert r.status_code == 200 and r.get_json()['authed'] is authed and tried == [(authed, True)]


def test_a_request_waits_only_for_a_build_of_its_own_list(client, monkeypatch):
    '''A build of one viewer's list, held open, does not hold a request for another viewer's list of the same board
    (with one lock per board, the owner's fetch after their own post waited for the background rebuild of the
    anonymous list too).'''
    slug, _ = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'hi'})
    anon = wpaste.app.test_client()
    entered, release = threading.Event(), threading.Event()
    real = wpaste.build_list

    def held(state, authed):
        if not authed:
            entered.set()
            assert release.wait(10)
        return real(state, authed)

    monkeypatch.setattr(wpaste, 'build_list', held)
    answers = {}
    anon_get = threading.Thread(target=lambda: answers.update(anon=anon.get(f'{prefix}/messages').get_json()))
    owner_get = threading.Thread(target=lambda: answers.update(owner=client.get(f'{prefix}/messages').get_json()))
    anon_get.start()
    try:
        assert entered.wait(10)
        owner_get.start()
        owner_get.join(5)
        assert not owner_get.is_alive(), 'the owner waited for the anonymous list\'s build'
        assert answers['owner']['authed'] is True and 'anon' not in answers
    finally:
        release.set()
        join_started(anon_get, owner_get)
    assert answers['anon']['authed'] is False
    assert {a: e.answer['authed'] for a, e in wpaste.boards.state(slug).lists.items()} == {True: True, False: False}


def test_a_list_kept_while_another_viewers_is_built_is_still_there_when_that_one_is_kept(client, monkeypatch):
    '''Each viewer's list has its own place, set by itself: the anonymous list, built and kept while the owner's build
    is under way, is still there when the owner's is kept (no store reads the other's place or writes it).'''
    slug, _ = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'hi'})
    state = wpaste.boards.state(slug)
    owner_building, owner_go = threading.Event(), threading.Event()
    real_rows = wpaste.live_rows

    def held_for_the_owner(st):
        if threading.current_thread().name == 'owner':
            owner_building.set()
            assert owner_go.wait(30)
        return real_rows(st)

    monkeypatch.setattr(wpaste, 'live_rows', held_for_the_owner)
    answers = {}
    owner_get = threading.Thread(target=lambda: answers.update(owner=client.get(f'{prefix}/messages')), name='owner')
    anon = wpaste.app.test_client()
    anon_get = threading.Thread(target=lambda: answers.update(anon=anon.get(f'{prefix}/messages')), name='anon')
    owner_get.start()
    try:
        assert owner_building.wait(10)
        anon_get.start()
        anon_get.join(5)
        assert not anon_get.is_alive(), 'the anonymous request waited for the owner\'s build'
        assert answers['anon'].status_code == 200
        anon_list = state.lists[False]
        assert anon_list is not None and state.lists[True] is None
    finally:
        owner_go.set()
        join_started(owner_get, anon_get)
    assert answers['owner'].status_code == 200
    assert state.lists[False] is anon_list and state.lists[True].answer['authed'] is True


def test_buttons_never_see_a_request(plugin_dir, client, capsys):
    '''A list is built at most once per change, in a request's thread or in the background alike, with an app context
    and no request: a buttons hook that reads the request gets no buttons (logged once per load), whoever built the
    list.'''
    plugin_dir.write('reads', '''
        import flask
        def buttons(post, ctx):
            return [{'label': flask.request.headers.get('X-T', 'none'), 'kind': 'page'}]
    ''')
    plugin_dir.write('app', '''
        import flask
        def buttons(post, ctx):
            return [{'label': flask.current_app.name, 'kind': 'page'}]
    ''')
    client.post('/message', data={'message': 'hi'})
    for _ in range(2):
        [m] = client.get('/messages', headers={'X-T': 'from the request'}).get_json()['messages']
    assert m['buttons'] == [{'plugin': 'app', 'label': wpaste.app.name, 'kind': 'page', 'value': None}]
    assert capsys.readouterr().out.count('plugin reads: buttons failed') == 1


@pytest.mark.parametrize('place, inside', [
    ('board/day/row12345.txt', True), ('board/day/../day/row12345.txt', True), ('board/day/row12345.in.txt', True),
    ('elsewhere/row12345.txt', False), ('board/day/row12345.out.txt', False), ('board/out/row12345.txt', False),
    ('board-2/row12345.txt', False), ('board/day/f.txt', False),
    ('board/day/<up>/elsewhere/row12345.txt', False)])
@pytest.mark.parametrize('absolute', [False, True])
@pytest.mark.parametrize('linked', [False, True])
def test_a_file_posts_bytes_and_post_reach_no_file_outside_its_boards_folder(plugin_dir, client, monkeypatch, tmp_path,
                                                                             place, inside, absolute, linked):
    '''Neither a file post's bytes nor, to a plugin, its Post: by a link in the folder, by dots, or in a folder whose
    name starts the same; nor another post's, which the file's name tells. The board's own folder may be a link, to
    another disk.'''
    plugin_dir.write('t', "def buttons(post, ctx):\n    return [{'label': 'Open', 'kind': 'page'}]\n"
                          "def page(post, ctx):\n    return 'page'\n")
    board = tmp_path / 'board'
    if linked:
        (tmp_path / 'disks' / 'one').mkdir(parents=True)
        board.symlink_to(tmp_path / 'disks' / 'one')
    for folder in (board / 'day', tmp_path / 'board-2', tmp_path / 'elsewhere'):
        folder.mkdir(parents=True)
        (folder / 'row12345.txt').write_text('a file')
        (folder / 'f.txt').write_text('another post\'s')
    (board / 'day' / 'row12345.in.txt').symlink_to(board / 'day' / 'row12345.txt')
    (board / 'day' / 'row12345.out.txt').symlink_to(tmp_path / 'elsewhere' / 'row12345.txt')
    (board / 'out').symlink_to(tmp_path / 'elsewhere')
    root = str(tmp_path) if absolute else os.path.relpath(tmp_path)
    path = os.path.join(root, place.replace('<up>', os.path.relpath(tmp_path, os.path.realpath(board / 'day'))))
    assert os.path.exists(path)
    monkeypatch.setattr(wpaste.default_board, 'base_dir', os.path.join(root, 'board'))
    wpaste.mainIndex['row12345'] = [str(time.time()), path, 'file', 'f.txt']
    wpaste.default_board.bump()
    sent = [client.get(url).status_code for url in ('/file/row12345', '/p/t/row12345')]
    assert sent == ([200, 200] if inside else [404, 404])
    assert [len(m['buttons']) for m in messages(client)] == [int(inside)]


# --- how it is sent --------------------------------------------------------------------------------------------------
def test_a_request_gets_the_kept_lists_gzip_or_its_plain_body(client):
    for i in range(6):
        client.post('/message', data={'message': f'post {i}: ' + 'some text ' * 10})
    entry = listed(wpaste.default_board)
    assert len(entry.body) >= wpaste.COMPRESS_MIN
    r = client.get('/messages', headers=GZ)
    assert r.data == entry.gz() and r.headers['Content-Encoding'] == 'gzip'
    assert gzip.decompress(r.data) == entry.body
    assert 'Accept-Encoding' in r.headers['Vary'] and 'ETag' not in r.headers
    for headers in ({}, {'Accept-Encoding': 'gzip;q=0'}):
        r = client.get('/messages', headers=headers)
        assert r.data == entry.body and 'Content-Encoding' not in r.headers
        assert 'Accept-Encoding' in r.headers['Vary']
    wpaste.default_board.index.clear()
    wpaste.default_board.bump()
    entry = listed(wpaste.default_board)
    assert len(entry.body) < wpaste.COMPRESS_MIN
    r = client.get('/messages', headers=GZ)
    assert r.data == entry.body and 'Content-Encoding' not in r.headers


def fill(client, prefix='', n=6):
    for i in range(n):
        assert client.post(f'{prefix}/message', data={'message': f'post {i}: ' + 'some text ' * 10}).status_code == 200


def test_a_kept_list_is_served_br_at_once_to_a_request_that_accepts_it(client):
    '''The brotli copy is made with the list, in the same build: the first fetch after a change can get it.'''
    fill(client)
    r = client.get('/messages', headers={'Accept-Encoding': 'br, gzip'})
    entry = listed(wpaste.default_board)
    assert r.headers['Content-Encoding'] == 'br' and r.data == entry.br
    assert brotli.decompress(r.data) == entry.body
    assert 'Accept-Encoding' in r.headers['Vary'] and int(r.headers['Content-Length']) == len(r.data)


@pytest.mark.parametrize('header, coding', [
    ('gzip', 'gzip'), ('br;q=0, gzip', 'gzip'), ('br', 'br'), ('gzip, br', 'br'), ('gzip;q=1, br;q=0.1', 'br'),
    ('BR', 'br'), ('*', 'br'), ('gzip;q=0, br', 'br'), (None, None), ('', None), ('identity', None),
    ('br;q=0, gzip;q=0', None), ('zstd', None),
])
def test_each_request_gets_a_coding_it_accepts(client, header, coding):
    '''A coding listed with a weight above 0 is acceptable (RFC 9110 12.5.3), and any acceptable one may be sent: brotli
    when the request accepts br at all, else gzip when it accepts gzip, else the plain JSON. The RFC prefers the
    highest weight among the acceptable codings of the same purpose; it is not weighed here (browsers send none), so
    'gzip;q=1, br;q=0.1' gets br. What counts as accepted is Werkzeug's reading, pinned.'''
    fill(client)
    entry = listed(wpaste.default_board)
    r = client.get('/messages', headers={} if header is None else {'Accept-Encoding': header})
    assert r.headers.get('Content-Encoding') == coding
    assert r.data == {'br': entry.br, 'gzip': entry.gz(), None: entry.body}[coding]


def test_no_brotli_under_compress_min(client):
    entry = listed(wpaste.default_board)      # an empty board
    assert len(entry.body) < wpaste.COMPRESS_MIN and entry.br is None
    r = client.get('/messages', headers={'Accept-Encoding': 'br, gzip'})
    assert 'Content-Encoding' not in r.headers and r.data == entry.body


def test_a_kept_list_is_compressed_once_for_all_its_hits(client, monkeypatch):
    '''The brotli is made with the list, in its build, and the gzip when a request first asks for it: any number of hits
    make neither again, and a new list each once more.'''
    fill(client)
    client.get('/messages')
    calls = []
    real_gzip, real_br = wpaste.gzip_body, wpaste.brotli.compress
    monkeypatch.setattr(wpaste, 'gzip_body', lambda data: calls.append('gzip') or real_gzip(data))
    monkeypatch.setattr(wpaste.brotli, 'compress', lambda *a, **k: calls.append('br') or real_br(*a, **k))
    for made in (['gzip'], ['br', 'gzip']):
        for headers in ({'Accept-Encoding': 'br, gzip'}, {}, {'Accept-Encoding': 'br'}):
            assert client.get('/messages', headers=headers).status_code == 200
        assert calls == made[:-1]
        for _ in range(2):
            assert client.get('/messages', headers=GZ).headers['Content-Encoding'] == 'gzip'
        assert calls == made
        calls.clear()
        client.post('/message', data={'message': 'a change'})


@pytest.mark.parametrize('made, by', [('gz', 'gzip_body'), ('plain', 'terminal_text')])
def test_requests_that_ask_for_the_gzip_or_the_curl_view_at_once_share_it(client, monkeypatch, made, by):
    fill(client)
    entry, real, making, go, got = listed(wpaste.default_board), getattr(wpaste, by), threading.Event(), threading.Event(), []

    def held(*args, **kwargs):
        making.set()
        assert go.wait(10)
        return real(*args, **kwargs)
    monkeypatch.setattr(wpaste, by, held)
    asking = [threading.Thread(target=lambda: got.append(getattr(entry, made)())) for _ in range(3)]
    asking[0].start()
    try:
        assert making.wait(10)
        for thread in asking[1:]:
            thread.start()
            thread.join(0.05)           # it waits for the first one's
            assert thread.is_alive()
    finally:
        go.set()
        join_started(*asking)
    assert got[0] is got[1] is got[2]
    assert made == 'plain' or gzip.decompress(got[0]) == entry.body


def test_the_example_unit_sets_cpuweight_1000():
    with open(os.path.join(ROOT, 'wpaste.service.example')) as f:
        unit = f.read()
    service = unit.split('[Service]\n', 1)[1].split('\n[', 1)[0]
    assert 'CPUWeight=1000' in service.splitlines()


def service_settings(unit):
    '''The [Service] section of a unit file as systemd reads it (systemd.syntax(7)): lines starting with `#` or `;` are
    comments, a line ending in a backslash is joined to the next one with a space, and a setting splits at its first
    `=`, the blanks around the name and the value dropped. A list of (name, value), in order.'''
    joined, lines = '', []
    for raw in unit.splitlines():
        text = raw.strip()
        if text[:1] in ('#', ';'):
            continue
        if text.endswith('\\'):
            joined += text[:-1] + ' '
            continue
        lines.append(joined + text)
        joined = ''
    section, settings = None, []
    for line in lines:
        if line.startswith('[') and line.endswith(']'):
            section = line[1:-1]
        elif section == 'Service' and '=' in line:
            name, _, value = line.partition('=')
            settings.append((name.strip(), value.strip()))
    return settings


def unit_problems(unit):
    '''What is wrong with a unit that runs wpaste under gunicorn, read from the [Service] lines of that one file (its
    drop-ins and the host's environment are not read, and WorkingDirectory is not checked: gunicorn finds
    gunicorn.conf.py in the folder it starts in, which must be the one that holds this file): a thread count set where
    it would win over gunicorn.conf.py's (gunicorn takes a setting from the configuration file, then
    GUNICORN_CMD_ARGS, then its command line, each winning over the one before: 27.0.1's `app/base.py`), not one
    worker (the state is per process; the unit says so itself, though gunicorn.conf.py gives 1), and what makes
    gunicorn read something other than gunicorn.conf.py and this command line: `-c` or `--config` on it (gunicorn then
    reads that file), a `$` in it (systemd expands `$NAME` from Environment= before gunicorn sees it), and any
    EnvironmentFile line (a file that may set GUNICORN_CMD_ARGS, or what a `$` expands to, and is not read here). The
    command line is read by gunicorn's own parser, which takes `--thread 8` for `--threads 8` and lets a later `-w 2`
    win over an earlier `--workers 1`; GUNICORN_CMD_ARGS only by name, in any setting. An empty `ExecStart=` is
    systemd's reset of the lines before it.'''
    settings = service_settings(unit)
    problems = [f'{name}={value}' for name, value in settings if 'GUNICORN_CMD_ARGS' in name + value
                or name == 'EnvironmentFile']
    starts = []
    for name, value in settings:
        if name == 'ExecStart':
            starts = starts + [value] if value else []
    if len(starts) != 1:
        return problems + [f'{len(starts)} ExecStart lines']
    if '$' in starts[0]:        # what it expands to is not known here: the command line is not read at all
        return problems + ['ExecStart holds a $, which systemd expands from Environment=']
    words = shlex.split(starts[0])
    at = [i for i, word in enumerate(words) if os.path.basename(word) == 'gunicorn']
    if not at:
        return problems + ['ExecStart does not run gunicorn']
    args = Config().parser().parse_args(words[at[0] + 1:])
    if args.config is not None:
        problems.append(f'ExecStart names a configuration file, {args.config}: gunicorn reads it, not gunicorn.conf.py')
    if args.threads is not None:
        problems.append(f'ExecStart sets threads to {args.threads}')
    if args.workers != 1:
        problems.append(f'ExecStart does not set workers to 1 (its command line reads {args.workers})')
    return problems


def test_the_example_unit_leaves_the_threads_to_gunicorn_conf():
    '''The thread count comes from gunicorn.conf.py (128: 24 of them hold polls), and the unit runs one worker: no
    setting of the unit's [Service] sets threads on ExecStart or by GUNICORN_CMD_ARGS (under 32 either turns held
    polls off), ExecStart's gunicorn arguments, read as gunicorn reads them, give one worker, and nothing in it makes
    gunicorn read another configuration file than gunicorn.conf.py (no `-c`, no `$` for systemd to expand, no
    EnvironmentFile).'''
    with open(os.path.join(ROOT, 'wpaste.service.example')) as f:
        unit = f.read()
    assert unit_problems(unit) == []
    assert ('ExecStart', '/opt/wpaste/venv/bin/python3 -m gunicorn app:app --workers 1 -t 0 -b 127.0.0.1:18000') \
        in service_settings(unit)


EXEC = '/opt/wpaste/venv/bin/python3 -m gunicorn app:app'


@pytest.mark.parametrize('unit, problems', [
    # What systemd and gunicorn read as fine: a `;` comment, a comment that names what it forbids, spaces around the
    # `=`, a setting wrapped over lines, the short form of the option, a name that is not a setting of the unit, a `$`
    # or an EnvironmentFile outside the [Service] section, and an empty ExecStart= (systemd's reset) before the one
    # that counts.
    (f'[Service]\n; --threads 8\n# GUNICORN_CMD_ARGS\nExecStart = {EXEC} --workers 1\n', []),
    (f'[Service]\nExecStart={EXEC} \\\n    --workers 1 \\\n    -t 0\n', []),
    (f'[Service]\nExecStart={EXEC} -w 1\n[Install]\nWantedBy=GUNICORN_CMD_ARGS\n', []),
    (f'[Service]\nExecStart={EXEC} --workers 1\n[Install]\nEnvironmentFile=/etc/wpaste.env\nAlso=$x.service\n', []),
    (f'[Service]\nExecStart=/usr/bin/true\nExecStart=\nExecStart={EXEC} --workers 1\n', []),
    # What is wrong: a prefix of --threads (argparse takes it), a later -w that wins over --workers 1, the thread count
    # wrapped onto the next line, the variable set by any setting, no or two ExecStart lines (a reset leaves none, or
    # the lines after it), a configuration file named on the command line (either form, and as a prefix of the option),
    # a `$` that systemd expands, an EnvironmentFile (the file is not read here, and may set the variable), and not
    # gunicorn.
    (f'[Service]\nExecStart={EXEC} --workers 1 --thread 8\n', ['ExecStart sets threads to 8']),
    (f'[Service]\nExecStart={EXEC} --workers 1 --thr=8\n', ['ExecStart sets threads to 8']),
    (f'[Service]\nExecStart={EXEC} --workers 1 -w 2\n',
     ['ExecStart does not set workers to 1 (its command line reads 2)']),
    (f'[Service]\nExecStart={EXEC} --workers 1 \\\n  --threads 4\n', ['ExecStart sets threads to 4']),
    (f'[Service]\nExecStart={EXEC} --workers 1\nEnvironment="GUNICORN_CMD_ARGS=--threads 4"\n',
     ['Environment="GUNICORN_CMD_ARGS=--threads 4"']),
    (f'[Service]\nExecStart={EXEC}\n', ['ExecStart does not set workers to 1 (its command line reads None)']),
    (f'[Service]\nExecStart={EXEC} --workers 1\nExecStart={EXEC} --workers 1\n', ['2 ExecStart lines']),
    (f'[Service]\nExecStart={EXEC} --workers 1\nExecStart=\n', ['0 ExecStart lines']),
    (f'[Service]\nExecStart={EXEC} --workers 1\nExecStart=\nExecStart={EXEC} --workers 1\nExecStart={EXEC} -w 1\n',
     ['2 ExecStart lines']),
    (f'[Service]\nExecStart={EXEC} --workers 1 -c /etc/other.conf.py\n',
     ['ExecStart names a configuration file, /etc/other.conf.py: gunicorn reads it, not gunicorn.conf.py']),
    (f'[Service]\nExecStart={EXEC} --workers 1 --config=/etc/other.conf.py\n',
     ['ExecStart names a configuration file, /etc/other.conf.py: gunicorn reads it, not gunicorn.conf.py']),
    (f'[Service]\nExecStart={EXEC} --workers 1 --conf /etc/other.conf.py\n',
     ['ExecStart names a configuration file, /etc/other.conf.py: gunicorn reads it, not gunicorn.conf.py']),
    (f'[Service]\nEnvironment=WPASTE_ARGS="--threads 4"\nExecStart={EXEC} --workers 1 $WPASTE_ARGS\n',
     ['ExecStart holds a $, which systemd expands from Environment=']),
    (f'[Service]\nExecStart={EXEC} --workers 1 -b ${{BIND}}\n',
     ['ExecStart holds a $, which systemd expands from Environment=']),
    (f'[Service]\nEnvironmentFile=-/etc/default/wpaste\nExecStart={EXEC} --workers 1\n',
     ['EnvironmentFile=-/etc/default/wpaste']),
    ('[Service]\nExecStart=/usr/bin/sleep 5\n', ['ExecStart does not run gunicorn']),
], ids=['semicolon-comment', 'wrapped', 'short-form', 'other-sections', 'reset-then-one', 'thread-prefix', 'thr-equals',
        'later-w', 'wrapped-threads', 'environment', 'no-workers', 'two-execstarts', 'reset-leaves-none',
        'reset-leaves-two', 'config-short', 'config-equals', 'config-prefix', 'dollar-name', 'dollar-braces',
        'environment-file', 'not-gunicorn'])
def test_the_example_units_check_reads_a_unit_as_systemd_and_gunicorn_do(unit, problems):
    assert unit_problems(unit) == problems


# --- the background rebuild ------------------------------------------------------------------------------------------
def test_the_worker_rebuilds_a_changed_board_before_anyone_asks(client, builds):
    client.post('/message', data={'message': 'one'})
    kept(client, '', builds)
    client.post('/message', data={'message': 'two'})
    builds.clear()
    wpaste.board_lists.run_pending()
    assert builds == [None]
    assert [m['content'] for m in messages(client)] == ['two', 'one']
    assert builds == [None]


def test_a_board_nobody_listed_is_rebuilt_too(client, builds):
    '''Every change queues its board, and the round builds the list of every kind of viewer that may read it, whether
    or not anyone has asked (nothing remembers who asked): the first fetch after it, a page's first load after a
    restart too, finds its list kept. The default board has no login, so one list; a named board that visitors may
    read has two; a private one has the logged-in list alone.'''
    slug, _ = new_board(client, 'append')
    closed, _ = new_board(wpaste.app.test_client())
    client.post(f'/b/{slug}/message', data={'message': 'unread'})
    client.post('/message', data={'message': 'unread too'})
    wpaste.boards.state(closed).bump()
    wpaste.board_lists.run_pending()
    assert builds == [slug, slug, None, closed]
    assert [a for a, e in wpaste.boards.state(slug).lists.items() if e] == [True, False]
    assert [a for a, e in wpaste.boards.state(closed).lists.items() if e] == [True]
    assert list(wpaste.default_board.lists) == [False]
    builds.clear()
    assert [m['content'] for m in messages(client, f'/b/{slug}')] == ['unread']
    assert [m['content'] for m in messages(wpaste.app.test_client(), f'/b/{slug}')] == ['unread']
    assert [m['content'] for m in messages(client)] == ['unread too']
    assert builds == []


def test_several_changes_are_one_rebuild(client, builds):
    client.post('/message', data={'message': 'one'})
    kept(client, '', builds)
    for text in ('two', 'three', 'four'):
        client.post('/message', data={'message': text})
    builds.clear()
    wpaste.board_lists.run_pending()
    assert builds == [None]


def test_the_worker_rebuilds_every_viewer_that_may_read_under_the_current_perm(plugin_dir, client, builds):
    plugin_dir.write('t', ACTION_BUTTON)
    slug, _ = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'hi'})
    wpaste.plugins.take()
    anon = wpaste.app.test_client()
    client.post(f'{prefix}/settings', data={'perm': 'read'})
    wpaste.board_lists.run_pending()
    builds.clear()
    answer = anon.get(f'{prefix}/messages').get_json()
    assert builds == []
    assert answer['perm'] == 'read' and answer['messages'][0]['buttons'] == []
    state = wpaste.boards.state(slug)
    assert {a: e.answer['perm'] for a, e in state.lists.items()} == {True: 'read', False: 'read'}
    client.post(f'{prefix}/settings', data={'perm': 'private'})       # the anonymous viewer may no longer read
    wpaste.board_lists.run_pending()
    assert builds == [slug] and state.lists[False] is None and state.lists[True].answer['perm'] == 'private'
    client.post(f'{prefix}/settings', data={'perm': 'read'})          # and may again: nobody has to ask first
    builds.clear()
    wpaste.board_lists.run_pending()
    assert builds == [slug, slug]
    assert anon.get(f'{prefix}/messages').get_json()['perm'] == 'read' and builds == [slug, slug]


def test_a_deleted_board_is_not_rebuilt(client, builds, capsys):
    slug, secret = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'old board'})
    kept(client, prefix, builds)
    client.post(f'{prefix}/message', data={'message': 'queued'})          # its rebuild is queued
    assert client.post(f'{prefix}/delete_board').status_code == 200
    builds.clear()
    wpaste.board_lists.run_pending()
    assert builds == [] and 'failed' not in capsys.readouterr().out
    assert not os.path.exists(os.path.join(wpaste.BOARDS_DIR, slug))
    other = wpaste.app.test_client()
    r = other.post(f'{prefix}/setup', data={'secret': secret, 'code': pyotp.TOTP(secret).now()})
    assert r.status_code == 200
    assert messages(other, prefix) == []


def test_a_board_deleted_and_set_up_again_before_the_round_is_not_rebuilt(client, builds, capsys):
    '''The queue holds the old board's state; its name is registered again (another state) before the round runs: a
    build of the old state would answer for the new board, so the round leaves it (the registry has the name, so only
    the check that the loaded state is the queued one tells them apart).'''
    slug, secret = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'old board'})
    kept(client, prefix, builds)
    client.post(f'{prefix}/message', data={'message': 'queued'})
    assert client.post(f'{prefix}/delete_board').status_code == 200
    other = wpaste.app.test_client()
    assert other.post(f'{prefix}/setup', data={'secret': secret, 'code': pyotp.TOTP(secret).now()}).status_code == 200
    assert messages(other, prefix) == []
    builds.clear()
    wpaste.board_lists.run_pending()
    assert builds == [] and 'failed' not in capsys.readouterr().out
    assert [e.answer['messages'] for e in wpaste.boards.state(slug).lists.values() if e] == [[]]    # the new board's


def test_the_worker_and_a_request_build_the_same_buttons(plugin_dir, client, builds, capsys):
    '''A hook that reads the request gets no buttons from the list a request built and none from the worker's rebuild
    of it: the same logged failure (once per load), and no other answer for the same post.'''
    plugin_dir.write('reads', '''
        import flask
        def buttons(post, ctx):
            return [{'label': flask.request.headers.get('X-T', 'none'), 'kind': 'page'}]
    ''')
    client.post('/message', data={'message': 'hi'})
    wpaste.plugins.take()
    built_by_a_request = client.get('/messages', headers={'X-T': 'from the request'}).get_json()['messages']
    assert [m['buttons'] for m in built_by_a_request] == [[]]
    client.post('/message', data={'message': 'again'})
    wpaste.board_lists.run_pending()
    builds.clear()
    listed = client.get('/messages', headers={'X-T': 'from the request'}).get_json()['messages']
    assert builds == [] and [m['buttons'] for m in listed] == [[], []]
    assert capsys.readouterr().out.count('plugin reads: buttons failed') == 1


def test_the_worker_never_reloads_the_plugins(plugin_dir, client, builds):
    '''A plugin changed on disk is reloaded by a request that finds the change (README), never by the background
    rebuild: a plugin whose `buttons` hook writes into its own folder would otherwise reload at every rebuild, and its
    reload (which moves the clocks and queues the boards) would queue the next, without end.'''
    plugin_dir.write('t', "def buttons(post, ctx):\n    return [{'label': 'Old', 'kind': 'page'}]\n")
    client.post('/message', data={'message': 'hi'})
    wpaste.plugins.take()
    wpaste.board_lists.run_pending()        # the load moved every loaded board's clock: their rounds end here
    kept(client, '', builds)
    plugin_dir.write('t', "def buttons(post, ctx):\n    return [{'label': 'New', 'kind': 'page'}]\n")
    client.post('/message', data={'message': 'a change'})           # queues the rebuild
    loaded = wpaste.plugins.current()
    builds.clear()
    wpaste.board_lists.run_pending()
    assert builds == [None] and wpaste.plugins.current() is loaded
    entry = wpaste.default_board.lists[False]
    assert wpaste.list_is_current(entry, wpaste.default_board)
    assert {b['label'] for m in entry.answer['messages'] for b in m['buttons']} == {'Old'}
    listed = client.get('/messages').get_json()['messages']          # a request finds the change and reloads
    assert wpaste.plugins.current() is not loaded
    assert {b['label'] for m in listed for b in m['buttons']} == {'New'}


def test_a_change_during_the_rebuild_after_a_perm_change_is_rebuilt_too(client, builds, monkeypatch):
    '''A post lands while the rebuild after a perm change builds: that change queues the board too (every change
    does), so the round goes on to a list that is current, with no request.'''
    slug, _ = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'hi'})
    kept(client, prefix, builds)
    client.post(f'{prefix}/settings', data={'perm': 'read'})
    state = wpaste.boards.state(slug)
    counting, landed = wpaste.live_rows, []

    def a_post_lands_meanwhile(st):
        rows = counting(st)
        if not landed:
            landed.append(None)               # the guard first: a paste that built a list would come back here
            landed[0] = wpaste.store_paste(st, 'landed meanwhile')
        return rows

    monkeypatch.setattr(wpaste, 'live_rows', a_post_lands_meanwhile)
    wpaste.board_lists.run_pending()
    entry = state.lists[True]
    assert wpaste.list_is_current(entry, state)
    assert [m['content'] for m in entry.answer['messages']] == ['landed meanwhile', 'hi']


def test_the_logged_in_list_is_rebuilt_first(client, monkeypatch):
    '''After a change the worker rebuilds the logged-in list before the anonymous one: the owner is the likelier
    poster, and their fetch right after their own post then waits for one build.'''
    slug, _ = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'hi'})
    client.get(f'{prefix}/messages')
    wpaste.app.test_client().get(f'{prefix}/messages')
    order, real = [], wpaste.build_list
    monkeypatch.setattr(wpaste, 'build_list',
                        lambda state, authed: order.append(authed) or real(state, authed))
    client.post(f'{prefix}/message', data={'message': 'a change'})
    wpaste.board_lists.run_pending()
    assert order == [True, False]


def test_a_viewer_is_still_rebuilt_after_a_change_lands_during_its_build(client, monkeypatch):
    '''A change that lands while the owner's list is rebuilt leaves that list out of date, and queues the
    board again: the next round rebuilds the owner's list and finds the anonymous one current, and the owner's fetch
    after the worker has run builds nothing.'''
    slug, _ = new_board(client, 'read')
    state = wpaste.boards.state(slug)
    lists = wpaste.board_lists
    assert client.post(f'/b/{slug}/message', data={'message': 'seed'}).status_code == 200
    real_build = wpaste.build_list
    landed, built = [], []

    def a_change_lands_while_the_owner_is_built(st, authed):
        built.append(authed)
        entry = real_build(st, authed)
        if authed and not landed:
            landed.append(1)
            st.bump()                   # change 2, while the owner's list (change 1's clock) is built
        return entry

    monkeypatch.setattr(wpaste, 'build_list', a_change_lands_while_the_owner_is_built)
    state.bump()                        # change 1 queues the board
    lists.run_pending()                 # round 1, and round 2, which change 2 queued
    assert built == [True, False, True]
    assert all(wpaste.list_is_current(e, state) for e in state.lists.values())
    del built[:]
    listed(state, True)                 # the owner's fetch after the worker has run
    listed(state, False)
    assert built == []


def test_a_change_during_a_boards_first_build_is_rebuilt_with_no_later_change(client, builds, monkeypatch):
    '''The first list of a board is built across a change: it is out of date as it is made, and that change itself has
    queued the board (every change does), so the worker builds the list and the next fetch finds it kept. (When a
    change queued only a board that held lists, this one queued nothing, and the next fetch built.)'''
    client.post('/message', data={'message': 'before'})
    counting, landed = wpaste.live_rows, []

    def a_post_lands_meanwhile(state):
        rows = counting(state)
        if not landed:
            landed.append(None)               # the guard first: a paste that built a list would come back here
            landed[0] = wpaste.store_paste(state, 'landed meanwhile')
        return rows

    wpaste.board_lists.run_pending()                 # the post's own round: the racing request below then builds
    wpaste.default_board.lists[False] = None
    monkeypatch.setattr(wpaste, 'live_rows', a_post_lands_meanwhile)
    client.get('/messages')
    assert not wpaste.list_is_current(wpaste.default_board.lists[False], wpaste.default_board)
    builds.clear()
    wpaste.board_lists.run_pending()
    assert builds == [None]
    assert wpaste.list_is_current(wpaste.default_board.lists[False], wpaste.default_board)
    assert [m['content'] for m in client.get('/messages').get_json()['messages']] == ['landed meanwhile', 'before']
    assert builds == [None]


def test_the_round_reads_the_clock_before_the_perm(client, monkeypatch):
    '''A build reads the clock, then the perm. A settings change lands right after the round read the perm ('read'):
    its list carries the clock from before the change, and the round the change queued builds the lists under 'append'.
    (The perm read first, the list would say 'read' under the new clock and be served to every visitor until the board's
    next change.)'''
    slug, _ = new_board(client, 'read')
    state = wpaste.boards.state(slug)
    client.post(f'/b/{slug}/message', data={'message': 'seed'})
    real_meta, landed = wpaste.boards.meta, []

    def meta(name):
        m = real_meta(name)
        if not landed:
            landed.append(1)
            assert wpaste.boards.set_perm(slug, 'append')
            state.bump()
        return m
    monkeypatch.setattr(wpaste.boards, 'meta', meta)
    wpaste.board_lists.run_pending()
    assert landed and {a: e.answer['perm'] for a, e in state.lists.items()} == {True: 'append', False: 'append'}
    assert all(wpaste.list_is_current(e, state) for e in state.lists.values())


def test_a_list_built_by_a_request_while_the_round_runs_is_current_after_it(client, monkeypatch):
    '''A visitor's list is built by a request across a change, whose round starts inside that build: the round builds
    the owner's list, waits for the request's build of the visitor's (begun before the change), then builds the
    visitor's itself, asked or not, so the next fetch builds nothing. (When the round built only the viewers that
    had a key, it left this one out.)'''
    slug, _ = new_board(client, 'read')
    state = wpaste.boards.state(slug)
    client.post(f'/b/{slug}/message', data={'message': 'seed'})
    wpaste.board_lists.run_pending()
    state.lists[False] = None
    anon = wpaste.app.test_client()
    real_build, built, rounds, round_waiting = wpaste.build_list, [], [], threading.Event()
    monkeypatch.setitem(state.build_locks, False, SignalWhenHeld(state.build_locks[False], round_waiting, 'round'))

    def a_change_and_its_round_land(st, authed):
        built.append(authed)
        entry = real_build(st, authed)
        if built == [False]:
            st.bump()
            rounds.append(threading.Thread(target=wpaste.board_lists.run_pending, name='round'))
            rounds[0].start()
            assert round_waiting.wait(10)       # the owner's list built, it waits for this build of the visitor's
        return entry

    monkeypatch.setattr(wpaste, 'build_list', a_change_and_its_round_land)
    try:
        racing_answer = anon.get(f'/b/{slug}/messages')
    finally:
        join_started(*rounds)
    assert racing_answer.status_code == 200
    racing = racing_answer.get_json()
    assert racing['last_update'] != state.last_update and built == [False, True, False]
    assert all(wpaste.list_is_current(e, state) for e in state.lists.values())
    assert anon.get(f'/b/{slug}/messages').get_json()['last_update'] == state.last_update and len(built) == 3


def test_a_viewer_that_may_no_longer_read_keeps_no_list(client, builds):
    slug, _ = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'hi'})
    anon = wpaste.app.test_client()
    kept(anon, prefix, builds)
    client.post(f'{prefix}/settings', data={'perm': 'private'})
    builds.clear()
    wpaste.board_lists.run_pending()
    state = wpaste.boards.state(slug)
    assert builds == [slug] and state.lists[False] is None and state.lists[True].answer['perm'] == 'private'
    assert anon.get(f'{prefix}/messages').status_code == 401


def test_a_failed_rebuild_is_logged_and_the_round_goes_on(client, builds, monkeypatch, capsys):
    slug, _ = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post('/message', data={'message': 'public'})
    client.post(f'{prefix}/message', data={'message': 'named'})
    kept(client, '', builds)
    kept(client, prefix, builds)
    client.post('/message', data={'message': 'public again'})
    client.post(f'{prefix}/message', data={'message': 'named again'})
    counting = wpaste.live_rows

    def fails_on_the_public_board(state):
        if state.slug is None:
            raise OSError('disk gone')
        return counting(state)

    monkeypatch.setattr(wpaste, 'live_rows', fails_on_the_public_board)
    builds.clear()
    wpaste.board_lists.run_pending()
    assert builds == [slug, slug]                   # the named board's two lists, after the default board's failure
    assert 'List rebuild of board (default) failed: disk gone' in capsys.readouterr().out


def test_the_lists_thread_starts_with_the_sweep(monkeypatch):
    started = []

    class Recorder:
        def __init__(self, target=None, name=None, daemon=None):
            self.target, self.name, self.daemon = target, name, daemon

        def start(self):
            started.append((self.name, self.daemon, self.target))

    monkeypatch.setattr(wpaste.threading, 'Thread', Recorder)
    monkeypatch.setattr(wpaste, '_background_started', threading.Lock())
    wpaste.start_background()
    wpaste.start_background()
    assert started == [('wpaste-sweep', True, wpaste._sweep_loop), ('wpaste-lists', True, wpaste.board_lists.run)]


class SignalsWhenItWaits(threading.Condition):
    '''A Condition that sets `event` as a thread begins to wait on it (the thread holds the condition's lock then, so
    a change that notifies comes after the wait has begun, never before).'''
    def __init__(self, event):
        super().__init__()
        self.event = event

    def wait(self, timeout=None):
        self.event.set()
        return super().wait(timeout)


@pytest.mark.parametrize('queued_first', [False, True])
def test_a_change_wakes_the_lists_thread_which_rebuilds_the_board(client, builds, queued_first):
    '''The thread itself, not run_pending: a change wakes it (changed() notifies) and it rebuilds the board's list with
    no request. The thread belongs to this test's own BoardLists (a fresh one per test, nothing else queues on it) and
    ends the test waiting on its queue, asleep: it can touch no later test. Queued first, the change is there when the
    thread starts: the thread must find it queued, not wait for a wake-up that was already sent. Not queued first, the
    change is made once the thread is seen to wait, so only the notify can wake it.'''
    client.post('/message', data={'message': 'one'})
    kept(client, '', builds)
    state = wpaste.default_board
    waiting = threading.Event()
    wpaste.board_lists._wake = SignalsWhenItWaits(waiting)
    if queued_first:
        wpaste.store_paste(state, 'two')
    threading.Thread(target=wpaste.board_lists.run, name='wpaste-lists-test', daemon=True).start()
    if not queued_first:
        assert waiting.wait(10)
        wpaste.store_paste(state, 'two')
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        entry = state.lists[False]
        if entry is not None and wpaste.list_is_current(entry, state):
            break
        time.sleep(0.01)
    else:
        raise AssertionError('the thread did not rebuild the kept list after a change')
    assert [m['content'] for m in entry.answer['messages']] == ['two', 'one'] and builds == [None, None]


# --- ?limit=N: the newest posts of the kept list ---------------------------------------------------------------------
BAD_LIMIT = {'success': False, 'error': 'limit must be a whole number, 1 or more'}


@pytest.mark.parametrize('value, n', [('1', 1), ('2', 2), (' 2 ', 2), ('5', 5), ('50', 50), ('007', 7),
                                      ('1' + '0' * 30, 10 ** 30)])
def test_parse_limit_takes_a_whole_number(value, n):
    assert wpaste.parse_limit(value) == n


@pytest.mark.parametrize('value', ['', ' ', '0', '00', '-1', '+3', '1.5', '1e3', 'abc', '2 3', '١٢', '1_000',
                                   '9' * 5000])
def test_a_bad_limit_is_a_400(client, value):
    r = client.get('/messages', query_string={'limit': value})
    assert r.status_code == 400
    assert r.get_json() == BAD_LIMIT


def test_a_limit_gives_the_newest_posts_of_the_whole_list(client):
    for i in range(5):
        client.post('/message', data={'message': f'post {i}'})
    whole = client.get('/messages').get_json()
    short = client.get('/messages?limit=2').get_json()
    assert [m['content'] for m in short['messages']] == ['post 4', 'post 3']        # the newest, as the page lists
    assert short['messages'] == whole['messages'][:2] and short['truncated'] is True
    assert {k: v for k, v in short.items() if k not in ('messages', 'truncated')} == \
        {k: v for k, v in whole.items() if k != 'messages'}
    for n in (5, 50):
        answer = client.get(f'/messages?limit={n}').get_json()
        assert answer['messages'] == whole['messages'] and answer['truncated'] is False


def test_without_a_limit_the_answer_has_no_truncated_and_the_boards_fields(client):
    client.post('/message', data={'message': 'hi'})
    answer = client.get('/messages').get_json()
    assert sorted(answer) == ['authed', 'board', 'display', 'last_update', 'messages', 'perm', 'retention']
    assert {k: v for k, v in answer.items() if k not in ('messages', 'last_update')} == {
        'board': None, 'perm': 'public', 'authed': False, 'display': None, 'retention': None}
    assert answer['last_update'] == wpaste.default_board.last_update
    assert [m['content'] for m in answer['messages']] == ['hi']


def test_a_limit_is_cut_from_the_kept_list(client, builds):
    for i in range(5):
        client.post('/message', data={'message': f'post {i}'})
    short = client.get('/messages?limit=2').get_json()
    whole = client.get('/messages').get_json()
    assert client.get('/messages?limit=3').get_json()['messages'] == whole['messages'][:3]
    assert short['last_update'] == whole['last_update'] and len(builds) == 1


def test_a_refused_visitor_gets_the_refusal_before_the_limit(client):
    slug, _ = new_board(client)                     # private
    anon = wpaste.app.test_client()
    assert anon.get(f'/b/{slug}/messages?limit=abc').status_code == 401
    assert anon.get('/b/no-such-board/messages?limit=abc').status_code == 404
    assert client.get(f'/b/{slug}/messages?limit=abc').status_code == 400


def test_a_limited_answer_is_gzipped_never_brotli(client):
    fill(client, n=20)
    r = client.get('/messages?limit=12', headers={'Accept-Encoding': 'br, gzip'})
    assert r.headers['Content-Encoding'] == 'gzip' and 'Accept-Encoding' in r.headers['Vary']
    assert len(json.loads(gzip.decompress(r.data))['messages']) == 12
    assert 'Content-Encoding' not in client.get('/messages?limit=12', headers={'Accept-Encoding': 'br'}).headers


def test_a_limited_answer_is_utf8_json(client):
    client.post('/message', data={'message': '漢字'})
    r = client.get('/messages?limit=1')
    assert '漢字'.encode() in r.data and r.headers['Content-Type'] == 'application/json'


def test_a_limited_answer_keeps_a_lone_surrogate(plugin_dir, client):
    '''The short list goes out as UTF-8 JSON like the whole one (list_json): a plugin's label with a lone surrogate is
    escaped, not an error.'''
    plugin_dir.write('t', "def buttons(post, ctx):\n    return [{'label': 'x\\udc80', 'kind': 'page'}]\n")
    client.post('/message', data={'message': 'hi'})
    r = client.get('/messages?limit=1')
    assert r.status_code == 200
    assert json.loads(r.data)['messages'][0]['buttons'][0]['label'] == 'x\udc80'


@pytest.mark.parametrize('limit, truncated', [(1, True), (4, True), (5, False), (6, False)])
def test_truncated_is_true_only_when_posts_were_left_out(client, limit, truncated):
    for i in range(5):
        client.post('/message', data={'message': f'post {i}'})
    answer = client.get(f'/messages?limit={limit}').get_json()
    assert answer['truncated'] is truncated and len(answer['messages']) == min(limit, 5)


def test_an_empty_board_with_a_limit(client):
    answer = client.get('/messages?limit=12').get_json()
    assert answer['messages'] == [] and answer['truncated'] is False


# --- a request and the round side by side -----------------------------------------------------------------------------
def counted_builds(monkeypatch):
    built, real = [], wpaste.build_list
    monkeypatch.setattr(wpaste, 'build_list',
                        lambda st, authed: built.append(authed) or real(st, authed))
    return built


def test_a_new_perm_fetch_before_the_round_costs_the_owner_nothing(client, monkeypatch):
    '''The owner makes the board 'append'; a visitor's fetch builds its list before the rebuild's round runs. The round
    still builds the owner's list (it builds every viewer's, whoever asked), and after a later post and its round the
    owner's fetch builds nothing.'''
    slug, _ = new_board(client, 'read')
    state = wpaste.boards.state(slug)
    lists = wpaste.board_lists
    client.post(f'/b/{slug}/message', data={'message': 'seed'})
    lists.run_pending()
    client.post(f'/b/{slug}/settings', data={'perm': 'append'})
    assert wpaste.app.test_client().get(f'/b/{slug}/messages').get_json()['perm'] == 'append'
    lists.run_pending()
    assert all(wpaste.list_is_current(e, state) for e in state.lists.values())      # both: the round built the owner's
    wpaste.store_paste(state, 'a later post')
    lists.run_pending()
    built = counted_builds(monkeypatch)
    assert client.get(f'/b/{slug}/messages').get_json()['perm'] == 'append' and built == []


def test_an_old_perm_fetch_that_ends_after_the_round_costs_nobody_anything(client, monkeypatch):
    '''A visitor's fetch has read the clock and 'read' and is building when the owner makes the board 'append': the
    round builds the owner's list, waits for the visitor's build (out of date as it is made), then builds the visitor's
    list under 'append' itself. After a later post and its round neither the owner's fetch nor a
    visitor's builds.'''
    slug, _ = new_board(client, 'read')
    state = wpaste.boards.state(slug)
    lists = wpaste.board_lists
    client.post(f'/b/{slug}/message', data={'message': 'seed'})
    building, go, round_waiting = threading.Event(), threading.Event(), threading.Event()
    real_rows = wpaste.live_rows

    def held(st):
        if threading.current_thread().name == 'anon-old-perm':
            building.set()
            assert go.wait(10)
        return real_rows(st)
    monkeypatch.setattr(wpaste, 'live_rows', held)
    monkeypatch.setitem(state.build_locks, False, SignalWhenHeld(state.build_locks[False], round_waiting, 'round'))
    answers = {}
    t = threading.Thread(target=lambda: answers.update(old=wpaste.app.test_client().get(f'/b/{slug}/messages')),
                         name='anon-old-perm')
    the_round = threading.Thread(target=lists.run_pending, name='round')
    t.start()
    try:
        assert building.wait(10)
        assert client.post(f'/b/{slug}/settings', data={'perm': 'append'}).status_code == 200
        the_round.start()
        assert round_waiting.wait(10)       # the owner's list built, it waits for the visitor's build in flight
        assert state.lists[True].answer['perm'] == 'append' and state.lists[False] is None
    finally:
        go.set()
        join_started(t, the_round)
    assert answers['old'].status_code == 200
    old = answers['old'].get_json()
    assert old['perm'] == 'read' and old['last_update'] != state.last_update
    assert {a: e and e.answer['perm'] for a, e in state.lists.items()} == {True: 'append', False: 'append'}
    assert all(wpaste.list_is_current(e, state) for e in state.lists.values())
    wpaste.store_paste(state, 'a later post')
    lists.run_pending()
    built = counted_builds(monkeypatch)
    assert client.get(f'/b/{slug}/messages').status_code == 200
    assert wpaste.app.test_client().get(f'/b/{slug}/messages').status_code == 200
    assert built == []


def test_a_request_takes_the_list_of_a_change_that_landed_after_it_came(client, builds, monkeypatch):
    '''A change and its round land between a request's resolve and its look at the lists: the kept list is newer than
    the request, and nothing of what the request read goes into it, so the request takes it and builds none.'''
    client.post('/message', data={'message': 'one'})
    state = wpaste.default_board
    wpaste.board_lists.run_pending()

    def a_change_and_its_round():
        wpaste.store_paste(state, 'two')
        wpaste.board_lists.run_pending()
        builds.clear()
    fired = right_after_resolve(monkeypatch, a_change_and_its_round)
    racing = client.get('/messages').get_json()
    assert fired and builds == [] and racing['last_update'] == state.last_update
    assert [m['content'] for m in racing['messages']] == ['two', 'one']


def test_the_lists_have_one_place_for_each_kind_of_viewer(client):
    slug, _ = new_board(client)
    state = wpaste.boards.state(slug)
    assert list(state.lists) == [True, False] and list(wpaste.default_board.lists) == [False]
    assert sorted(state.build_locks) == [False, True] and list(wpaste.default_board.build_locks) == [False]
