'''The board's list, kept until it changes (BoardLists): a list is built once per change of its board, kept under the
viewer's (perm, authed) while the board's clock reads the same and none of its posts has expired, and sent with the
compressed copies made with it; every change moves the clock, so it brings a new list.'''
import gzip
import io
import json
import os
import threading
import time

import brotli
import pyotp
import pytest

import app as wpaste
from conftest import messages, new_board, upload

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GZ = {'Accept-Encoding': 'gzip'}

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


@pytest.fixture
def builds(monkeypatch):
    '''The boards whose list was built, in order: build_list calls live_rows through the module, once per build.'''
    calls, real = [], wpaste.live_rows
    monkeypatch.setattr(wpaste, 'live_rows', lambda state: calls.append(state.slug) or real(state))
    return calls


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
    assert json.loads(r.data) == wpaste.board_lists.get(wpaste.default_board, 'public', False).answer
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
def change_paste(client, prefix, slug, secret, plugin_dir):
    client.post(f'{prefix}/message', data={'message': 'the change'})
    return lambda a: [m['content'] for m in a['messages']][0] == 'the change'


def change_text_file(client, prefix, slug, secret, plugin_dir):
    upload(client, 'text', b'# notes', 'notes.md', prefix)
    return lambda a: a['messages'][0]['filename'] == 'notes.md'


def change_file(client, prefix, slug, secret, plugin_dir):
    upload(client, 'file', b'\x00binary', 'blob.bin', prefix)
    return lambda a: a['messages'][0]['filename'] == 'blob.bin'


def change_delete(client, prefix, slug, secret, plugin_dir):
    mid = messages(client, prefix)[0]['id']
    assert client.post(f'{prefix}/delete/{mid}').status_code == 200
    return lambda a: mid not in [m['id'] for m in a['messages']]


def change_delete_all(client, prefix, slug, secret, plugin_dir):
    assert client.post(f'{prefix}/delete_all').status_code == 200
    return lambda a: a['messages'] == []


def change_perm(client, prefix, slug, secret, plugin_dir):
    assert client.post(f'{prefix}/settings', data={'perm': 'read'}).status_code == 200
    return lambda a: a['perm'] == 'read'


def change_retention(client, prefix, slug, secret, plugin_dir):
    assert client.post(f'{prefix}/settings', data={'retention': '7d'}).status_code == 200
    return lambda a: a['retention'] == '7d'


def change_login(client, prefix, slug, secret, plugin_dir):
    other = wpaste.app.test_client()
    assert other.post(f'{prefix}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200
    return lambda a: True       # the clock only: who is logged in shows in the strip, drawn from the clock's list


def change_logout(client, prefix, slug, secret, plugin_dir):
    other = wpaste.app.test_client()
    assert other.post(f'{prefix}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200
    kept(client, prefix, [])    # kept again after the login
    assert other.post(f'{prefix}/logout').status_code == 200
    return lambda a: True


def change_plugin_file(client, prefix, slug, secret, plugin_dir):
    plugin_dir.write('t', "def buttons(post, ctx):\n    return [{'label': 'New', 'kind': 'page'}]\n")
    return lambda a: a['messages'][0]['buttons'] == [{'plugin': 't', 'label': 'New', 'kind': 'page', 'value': None}]


def change_plugin_action(client, prefix, slug, secret, plugin_dir):
    plugin_dir.write('t', ACTION_BUTTON)
    wpaste.plugins.take()
    mid = messages(client, prefix)[0]['id']
    kept(client, prefix, [])
    assert client.post(f'{prefix}/p/t/{mid}').status_code == 204
    return lambda a: a['messages'][0]['content'] == 'stored by the action'


def change_expired_text(client, prefix, slug, secret, plugin_dir):
    '''A post past its board's retention, met by /text/<id>: live_row purges it, which moves the clock. The row is made
    old by hand, with no clock move, as the passing of time would (the kept list's own expiry is another test's).'''
    assert client.post(f'{prefix}/settings', data={'retention': '1h'}).status_code == 200
    mid = messages(client, prefix)[0]['id']
    kept(client, prefix, [])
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
    shows = change(client, prefix, slug, secret, plugin_dir)
    clock = client.get(f'{prefix}/last-update').get_json()['last_update']
    answer = client.get(f'{prefix}/messages').get_json()
    assert answer['last_update'] != before['last_update'] and answer['last_update'] == clock
    assert shows(answer)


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
    assert set(wpaste.boards.state(slug).lists) == {('append', True), ('append', False)}
    client.post(f'{prefix}/settings', data={'perm': 'read'})
    for order in ((client, anon), (anon, client)):
        if order[0] is anon:
            client.post(f'{prefix}/message', data={'message': 'a change'})
        answers = {c: c.get(f'{prefix}/messages').get_json() for c in order}
        assert answers[anon]['messages'][0]['buttons'] == []
        assert answers[client]['messages'][0]['buttons'] == [
            {'plugin': 't', 'label': 'Act', 'kind': 'action', 'value': None}]


def test_a_list_kept_under_another_perm_is_never_served(client):
    slug, _ = new_board(client, 'append')
    client.post(f'/b/{slug}/message', data={'message': 'hi'})
    state = wpaste.boards.state(slug)
    state.lists = {('read', False): wpaste.build_list(state, 'read', False)}
    assert wpaste.board_lists.get(state, 'append', False).answer['perm'] == 'append'


# --- the clock and the build -----------------------------------------------------------------------------------------
def test_the_lists_clock_is_read_before_the_plugins_are_taken(client, monkeypatch):
    '''A reload's bump follows its swap: a clock read before the plugins are taken names a list at least as new as it.
    Read after, another thread's reload between take() and the read would stamp a list built with the old plugins
    with the new clock, which every visitor would then be served until the next change.'''
    client.post('/message', data={'message': 'hi'})
    real = wpaste.plugins.take

    def a_reload_lands(*args):
        registry = real(*args)
        wpaste.bump_loaded_boards()
        return registry

    state = wpaste.default_board
    before = state.last_update
    monkeypatch.setattr(wpaste.plugins, 'take', a_reload_lands)
    entry = wpaste.build_list(state, 'public', False)
    assert entry.clock == entry.answer['last_update'] == before
    assert state.last_update != before
    assert not wpaste.list_is_current(entry, state)


def test_a_change_while_the_list_is_built_is_not_kept(client, builds, monkeypatch):
    client.post('/message', data={'message': 'before'})
    counting = wpaste.live_rows          # the builds fixture's wrapper
    landed = []

    def a_post_lands_meanwhile(state):
        rows = counting(state)
        if not landed:
            landed.append(wpaste.store_paste(state, 'landed meanwhile'))
        return rows

    monkeypatch.setattr(wpaste, 'live_rows', a_post_lands_meanwhile)
    first = client.get('/messages').get_json()
    assert [m['content'] for m in first['messages']] == ['before']
    second = client.get('/messages').get_json()
    assert len(builds) == 2
    assert [m['content'] for m in second['messages']] == ['landed meanwhile', 'before']
    assert second['last_update'] != first['last_update']


def test_requests_that_miss_together_wait_for_one_build(client, monkeypatch):
    '''A request that misses while the board's list is being built waits for that build, then finds its list kept
    (a second that came late hits; one that came early waited on the lock: either way one build).'''
    client.post('/message', data={'message': 'hi'})
    real, calls = wpaste.live_rows, []
    entered, release = threading.Event(), threading.Event()

    def held(state):
        calls.append(state.slug)
        entered.set()
        assert release.wait(10)
        return real(state)

    monkeypatch.setattr(wpaste, 'live_rows', held)
    answers = {}

    def get(name):
        answers[name] = wpaste.app.test_client().get('/messages').data

    first = threading.Thread(target=get, args=('first',))
    first.start()
    assert entered.wait(10)
    second = threading.Thread(target=get, args=('second',))
    second.start()
    time.sleep(0.2)
    release.set()
    first.join(10)
    second.join(10)
    assert answers['first'] == answers['second'] and json.loads(answers['first'])['messages'][0]['content'] == 'hi'
    assert calls == [None]


def test_buttons_never_see_a_request(plugin_dir, client, capsys):
    '''A list is built once per change, in a request's thread or in the background alike, with an app context and no
    request: a buttons hook that reads the request gets no buttons (logged once per load), whoever built the list.'''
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


# --- how it is sent --------------------------------------------------------------------------------------------------
def test_the_kept_list_is_sent_compressed_once(client):
    for i in range(6):
        client.post('/message', data={'message': f'post {i}: ' + 'some text ' * 10})
    entry = wpaste.board_lists.get(wpaste.default_board, 'public', False)
    assert entry.gz is not None and len(entry.body) >= wpaste.COMPRESS_MIN
    r = client.get('/messages', headers=GZ)
    assert r.data == entry.gz and r.headers['Content-Encoding'] == 'gzip'
    assert 'Accept-Encoding' in r.headers['Vary'] and 'ETag' not in r.headers
    for headers in ({}, {'Accept-Encoding': 'gzip;q=0'}):
        r = client.get('/messages', headers=headers)
        assert r.data == entry.body and 'Content-Encoding' not in r.headers
        assert 'Accept-Encoding' in r.headers['Vary']
    wpaste.default_board.index.clear()
    wpaste.default_board.bump()
    entry = wpaste.board_lists.get(wpaste.default_board, 'public', False)
    assert len(entry.body) < wpaste.COMPRESS_MIN and entry.gz is None
    r = client.get('/messages', headers=GZ)
    assert r.data == entry.body and 'Content-Encoding' not in r.headers


def fill(client, prefix='', n=6):
    for i in range(n):
        assert client.post(f'{prefix}/message', data={'message': f'post {i}: ' + 'some text ' * 10}).status_code == 200


def test_a_kept_list_is_served_br_at_once_to_a_request_that_accepts_it(client):
    '''The brotli copy is made with the list, in the same build: the first fetch after a change can get it.'''
    fill(client)
    r = client.get('/messages', headers={'Accept-Encoding': 'br, gzip'})
    entry = wpaste.board_lists.get(wpaste.default_board, 'public', False)
    assert r.headers['Content-Encoding'] == 'br' and r.data == entry.br
    assert brotli.decompress(r.data) == entry.body
    assert 'Accept-Encoding' in r.headers['Vary'] and int(r.headers['Content-Length']) == len(r.data)


@pytest.mark.parametrize('header, coding', [
    ('gzip', 'gzip'), ('br;q=0, gzip', 'gzip'), ('br', 'br'), ('gzip, br', 'br'), ('gzip;q=1, br;q=0.1', 'br'),
    ('BR', 'br'), ('*', 'br'), ('gzip;q=0, br', 'br'), (None, None), ('', None), ('identity', None),
    ('br;q=0, gzip;q=0', None), ('zstd', None),
])
def test_each_request_gets_a_coding_it_accepts(client, header, coding):
    '''Any coding the request accepts may be sent (RFC 9110 12.5.3): brotli when it accepts br at all, else gzip when
    it accepts gzip, else the plain JSON; q-values are not weighed against each other (Werkzeug's reading, pinned).'''
    fill(client)
    entry = wpaste.board_lists.get(wpaste.default_board, 'public', False)
    r = client.get('/messages', headers={} if header is None else {'Accept-Encoding': header})
    assert r.headers.get('Content-Encoding') == coding
    assert r.data == {'br': entry.br, 'gzip': entry.gz, None: entry.body}[coding]


def test_no_brotli_under_compress_min(client):
    entry = wpaste.board_lists.get(wpaste.default_board, 'public', False)      # an empty board
    assert len(entry.body) < wpaste.COMPRESS_MIN and entry.br is None and entry.gz is None
    r = client.get('/messages', headers={'Accept-Encoding': 'br, gzip'})
    assert 'Content-Encoding' not in r.headers and r.data == entry.body


def test_the_example_unit_weighs_wpaste_above_batch_jobs():
    with open(os.path.join(ROOT, 'wpaste.service.example')) as f:
        unit = f.read()
    service = unit.split('[Service]\n', 1)[1].split('\n[', 1)[0]
    assert 'CPUWeight=1000' in service.splitlines()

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


def test_a_board_nobody_listed_is_not_rebuilt(client, builds):
    slug, _ = new_board(client, 'append')
    client.post(f'/b/{slug}/message', data={'message': 'unread'})
    client.post('/message', data={'message': 'unread too'})
    wpaste.board_lists.run_pending()
    assert builds == []


def test_several_changes_are_one_rebuild(client, builds):
    client.post('/message', data={'message': 'one'})
    kept(client, '', builds)
    for text in ('two', 'three', 'four'):
        client.post('/message', data={'message': text})
    builds.clear()
    wpaste.board_lists.run_pending()
    assert builds == [None]


def test_the_worker_rebuilds_the_variants_in_use_under_the_current_perm(plugin_dir, client, builds):
    plugin_dir.write('t', ACTION_BUTTON)
    slug, _ = new_board(client, 'append')
    prefix = f'/b/{slug}'
    client.post(f'{prefix}/message', data={'message': 'hi'})
    wpaste.plugins.take()
    anon = wpaste.app.test_client()
    kept(client, prefix, builds)
    kept(anon, prefix, builds)
    client.post(f'{prefix}/settings', data={'perm': 'read'})
    wpaste.board_lists.run_pending()
    builds.clear()
    answer = anon.get(f'{prefix}/messages').get_json()
    assert builds == []
    assert answer['perm'] == 'read' and answer['messages'][0]['buttons'] == []
    assert set(wpaste.boards.state(slug).lists) == {('read', False), ('read', True)}
    client.post(f'{prefix}/settings', data={'perm': 'private'})       # the anonymous viewer may no longer read
    wpaste.board_lists.run_pending()
    assert builds == [slug] and set(wpaste.boards.state(slug).lists) == {('private', True)}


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


def test_the_worker_builds_as_a_request_does(plugin_dir, client, builds, capsys):
    plugin_dir.write('reads', '''
        import flask
        def buttons(post, ctx):
            return [{'label': flask.request.headers.get('X-T', 'none'), 'kind': 'page'}]
    ''')
    client.post('/message', data={'message': 'hi'})
    wpaste.plugins.take()
    kept(client, '', builds)
    client.post('/message', data={'message': 'again'})
    wpaste.board_lists.run_pending()
    builds.clear()
    listed = client.get('/messages', headers={'X-T': 'from the request'}).get_json()['messages']
    assert builds == [] and [m['buttons'] for m in listed] == [[], []]
    assert capsys.readouterr().out.count('plugin reads: buttons failed') == 1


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
    assert builds == [slug]
    assert 'List rebuild of board (default) failed: disk gone' in capsys.readouterr().out


def test_the_lists_thread_starts_with_the_sweep(monkeypatch):
    started = []

    class Recorder:
        def __init__(self, target=None, name=None, daemon=None):
            self.name, self.daemon = name, daemon

        def start(self):
            started.append((self.name, self.daemon))

    monkeypatch.setattr(wpaste.threading, 'Thread', Recorder)
    monkeypatch.setattr(wpaste, '_background_started', threading.Lock())
    wpaste.start_background()
    wpaste.start_background()
    assert started == [('wpaste-sweep', True), ('wpaste-lists', True)]


# --- ?limit=N: the newest posts of the kept list ---------------------------------------------------------------------
BAD_LIMIT = {'success': False, 'error': 'limit must be a whole number, 1 or more'}


@pytest.mark.parametrize('value, n', [('2', 2), (' 2 ', 2), ('5', 5), ('50', 50), ('007', 7),
                                      ('1' + '0' * 30, 10 ** 30)])
def test_parse_limit_takes_a_whole_number(value, n):
    assert wpaste.parse_limit(value) == n


@pytest.mark.parametrize('value', ['', ' ', '0', '00', '-1', '+3', '1.5', '1e3', 'abc', '2 3', '١٢',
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
    assert short['messages'] == whole['messages'][:2] and short['truncated'] is True
    assert {k: v for k, v in short.items() if k not in ('messages', 'truncated')} == \
        {k: v for k, v in whole.items() if k != 'messages'}
    for n in (5, 50):
        answer = client.get(f'/messages?limit={n}').get_json()
        assert answer['messages'] == whole['messages'] and answer['truncated'] is False


def test_without_a_limit_the_answer_is_as_before(client):
    client.post('/message', data={'message': 'hi'})
    answer = client.get('/messages').get_json()
    assert sorted(answer) == ['authed', 'board', 'display', 'last_update', 'messages', 'perm', 'retention']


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


def test_an_empty_board_with_a_limit(client):
    answer = client.get('/messages?limit=12').get_json()
    assert answer['messages'] == [] and answer['truncated'] is False
