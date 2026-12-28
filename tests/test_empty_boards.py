'''A named board that holds nothing and that nobody has used for EMPTY_BOARD_LIFE is removed by the sweep, for good: so
whatever leaves a doubt keeps it (a use at the last moment, a disk that refuses, a clock that can't be right).'''
import errno
import json
import os
import threading
import time

import pyotp
import pytest

import app as wpaste
from conftest import ROOT, messages, new_board
from test_held_polls import AT_ONCE, answered, entered, held_poll, slots  # noqa: F401  (slots is a fixture)

DAY = wpaste.DAY
USES = os.path.join(wpaste.BOARDS_DIR, wpaste.USES)


@pytest.fixture(autouse=True)
def swept():
    '''The server has been sweeping all along.'''
    wpaste.sweep()


def days_ago(days):
    return time.time_ns() - int(days * DAY * 10**9)


def written_down():
    '''What the file of uses holds: when it was written, and each board's last use.'''
    with open(USES) as f:
        return json.load(f)


def write(text):
    with open(USES, 'w') as f:
        f.write(text)


def recent(ns):
    return abs(time.time_ns() - ns) < 60 * 10**9


def leave(slug, days=40, loaded=True):
    '''Nobody has used the board for that many days, the last of them before a restart, and it is as old as that. It
    is `loaded` when somebody without a login has opened it since; False: opened before the restart alone (its folder is
    there); None: never opened.'''
    wpaste.boards._used.pop(slug, None)
    wpaste.boards._change(slug, created=int(time.time() - days * DAY))
    written, uses = written_down()
    write(json.dumps([written, {**uses, slug: days_ago(days)}]))
    if loaded is not None:
        wpaste.boards.state(slug)
    if loaded is False:
        wpaste.boards._states.pop(slug).index.close()


def is_there(slug):
    '''Whether the board is there; or, False, gone, its folder too.'''
    there = wpaste.boards.exists(slug)
    assert there or not os.path.exists(os.path.join(wpaste.BOARDS_DIR, slug))
    return there


@pytest.mark.parametrize('loaded', [True, False, None])
def test_a_board_that_is_empty_and_unused_goes_and_its_name_is_free(client, loaded):
    slug, _ = new_board(client)
    # A setup opens nothing: no index in memory and no folder, which is how the None case stays.
    assert wpaste.boards.loaded_state(slug) is None and not os.path.isdir(os.path.join(wpaste.BOARDS_DIR, slug))
    leave(slug, 30, loaded)
    wpaste.sweep()
    assert is_there(slug)
    leave(slug, 32, loaded)
    wpaste.sweep()
    assert not is_there(slug)
    assert client.get(f'/b/{slug}/messages').status_code == 404
    assert client.get(f'/b/{slug}/access').get_json()['action'] == 'setup'
    assert client.get('/messages').status_code == 200
    # Set up again it is a new board, which nobody has left alone for a month: though the file still holds the old one's
    # time, and nothing in memory speaks for it, as after a restart.
    assert written_down()[1][slug] < days_ago(31)
    assert wpaste.boards.create(slug, slug)
    wpaste.sweep()
    assert is_there(slug)


def code(secret):
    return {'X-TOTP': pyotp.TOTP(secret).now()}


# Each is what somebody does on the board: who is logged in to it, a program with its code, or a stranger.
USED_BY = {
    'a page that is open': lambda owner, _, at, __: owner.get(f'{at}/last-update'),
    'a login': lambda _, anyone, at, secret: anyone.post(f'{at}/login', data={'code': pyotp.TOTP(secret).now()}),
    'a program that looks': lambda _, anyone, at, secret: anyone.get(f'{at}/messages', headers=code(secret)),
    'the view of a terminal': lambda _, anyone, at, secret:
        anyone.get(at, headers={'User-Agent': 'curl/8', **code(secret)}),
    'a stranger who posts': lambda _, anyone, at, __: anyone.post(f'{at}/message', data={'message': 'x'}),
    'a stranger who deletes': lambda _, anyone, at, __: anyone.post(f'{at}/delete_all'),
}
NOT_USED_BY = {
    'a visit': lambda _, anyone, at, __: [anyone.get(at), anyone.get(f'{at}/messages')][1],
    'a refused code': lambda _, anyone, at, __: anyone.post(f'{at}/login', data={'code': '000000'}),
    'the list of boards of a browser that is logged in': lambda owner, _, at, __: owner.get(f'{at}/access'),
}


@pytest.mark.parametrize('what', [*USED_BY, *NOT_USED_BY])
def test_who_is_logged_in_or_does_more_than_look_keeps_a_board(client, what):
    slug, secret = new_board(client, 'public')
    leave(slug)
    answer = {**USED_BY, **NOT_USED_BY}[what](client, wpaste.app.test_client(), f'/b/{slug}', secret)
    assert answer.status_code == (401 if what == 'a refused code' else 200)
    state = wpaste.boards.state(slug)
    for post in list(state.index):
        wpaste._purge(state, post)              # it has expired since
    wpaste.sweep()
    assert is_there(slug) == (what in USED_BY)
    if what in USED_BY:
        wpaste.boards._used.clear()             # a restart
        wpaste.sweep()
        assert is_there(slug)


def test_a_use_counts_though_an_earlier_one_was_noted_long_ago(client):
    slug, _ = new_board(client)
    leave(slug)
    wpaste.boards._used[slug] = days_ago(40)        # the first use since a start 40 days ago
    assert client.get(f'/b/{slug}/last-update').status_code == 200
    wpaste.sweep()
    assert is_there(slug)


def test_a_use_is_noted_before_the_board_is_loaded(client, monkeypatch):
    '''A sweep comes while the board's index is read: the use is there by then.'''
    slug, _ = new_board(client)
    leave(slug)
    real = wpaste.boards.state

    def loads(name):
        state = real(name)
        monkeypatch.setattr(wpaste.boards, 'state', real)
        wpaste.sweep()
        return state
    monkeypatch.setattr(wpaste.boards, 'state', loads)
    client.get(f'/b/{slug}/messages')
    assert is_there(slug)


def test_a_refused_request_keeps_no_board(client):
    slug, _ = new_board(client, 'read')
    leave(slug)
    assert wpaste.app.test_client().post(f'/b/{slug}/message', data={'message': 'x'}).status_code == 401
    wpaste.sweep()
    assert not is_there(slug)


def test_a_post_counts_from_the_start_of_its_upload(client, monkeypatch):
    slug, _ = new_board(client, 'append')
    leave(slug)
    monkeypatch.setattr(wpaste, 'PostForm', lambda spool, form=wpaste.PostForm: wpaste.sweep() or form(spool))
    stranger = wpaste.app.test_client()
    assert stranger.post(f'/b/{slug}/message', data={'message': 'a long one'}).status_code == 200
    assert [m['content'] for m in messages(client, f'/b/{slug}')] == ['a long one']


@pytest.mark.parametrize('loaded', [True, False])
def test_a_board_that_holds_a_file_stays(client, loaded):
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'kept'})
    leave(slug, 4000, loaded)
    wpaste.sweep()
    assert is_there(slug) and [m['content'] for m in messages(client, f'/b/{slug}')] == ['kept']


def test_a_file_in_any_folder_of_a_day_keeps_the_board(client):
    slugs = [new_board(client)[0] for _ in range(3)]
    for full, slug in enumerate(slugs):
        leave(slug)
        for i in range(3):
            day = os.path.join(wpaste.BOARDS_DIR, slug, f'2026-01-0{i + 1}')
            os.makedirs(day)
            if i == full:
                open(os.path.join(day, 'x.txt'), 'w').close()
    wpaste.sweep()
    assert all(map(is_there, slugs))


def test_a_folder_that_cannot_be_listed_keeps_the_board(client, monkeypatch):
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'kept'})
    leave(slug)
    with monkeypatch.context() as m:
        refuses(m, wpaste.os, 'scandir', os.path.join(wpaste.BOARDS_DIR, slug))
        wpaste.sweep()
    assert is_there(slug) and [m['content'] for m in messages(client, f'/b/{slug}')] == ['kept']


def test_a_board_whose_last_post_expires_goes_when_nobody_uses_it(client, monkeypatch):
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'old'})
    leave(slug)
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 1e-9)
    wpaste.sweep()
    assert not is_there(slug)


def test_a_board_that_the_file_does_not_name_counts_from_now(client):
    '''As every board of a server that has just been updated does.'''
    slug, _ = new_board(client)
    leave(slug)
    written, uses = written_down()
    del uses[slug]
    write(json.dumps([written, uses]))
    wpaste.sweep()
    assert is_there(slug) and recent(written_down()[1][slug])


def test_a_life_of_0_removes_no_board_and_writes_nothing(client, monkeypatch):
    slug, _ = new_board(client)
    leave(slug, 4000)
    monkeypatch.setattr(wpaste, 'EMPTY_BOARD_LIFE', 0)
    before = written_down()
    wpaste.sweep()
    assert is_there(slug) and written_down() == before
    assert 'is removed' not in client.get('/').get_data(as_text=True)


def expired(client, monkeypatch):
    '''A board whose one post has expired, for a sweep to purge: gives its state.'''
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'old'})
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 1e-9)
    return wpaste.boards.state(slug)


def test_posts_expire_where_no_board_is_removed(client, monkeypatch):
    state = expired(client, monkeypatch)
    monkeypatch.setattr(wpaste, 'EMPTY_BOARD_LIFE', 0)
    wpaste.sweep()
    assert not list(state.index)


def test_posts_expire_while_the_uses_cannot_be_written(client, monkeypatch):
    state = expired(client, monkeypatch)
    with monkeypatch.context() as m:
        refuses(m, __import__('builtins'), 'open', f'{USES}.new')
        wpaste.sweep()
    assert not list(state.index)


def test_a_board_whose_row_is_damaged_stays_and_stops_nothing(client, monkeypatch, capsys):
    '''Two rows run together, say: what stands where the time of its making was may be another board's secret, which the
    log must not show.'''
    (slug, _), (other, _) = new_board(client), new_board(client)
    leave(slug)
    leave(other)
    client.post('/message', data={'message': 'old'})
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 1e-9)
    wpaste.boards._change(slug, created='x')
    try:
        capsys.readouterr()
        wpaste.sweep()
        assert not list(wpaste.default_board.index)
        assert is_there(slug) and not is_there(other)
        assert capsys.readouterr().out == 'Removed 1 board that was empty and unused for 31 days\n'
    finally:
        wpaste.boards.delete(slug)


def test_the_log_never_quotes_what_went_wrong(client, monkeypatch, capsys):
    slug, _ = new_board(client)
    leave(slug)
    monkeypatch.setattr(wpaste.boards, 'used', lambda meta: int('a secret'))
    capsys.readouterr()
    wpaste.sweep()
    assert is_there(slug)
    assert capsys.readouterr().out == f"No empty board is removed while {USES} can't be written: ValueError\n"


@pytest.mark.parametrize('what', ['a use', 'a file'])
def test_what_comes_between_the_look_and_the_deletion_keeps_the_board(client, monkeypatch, what):
    '''The sweep has found the board empty and unused; before the deletion has its locks somebody comes.'''
    slug, _ = new_board(client)
    leave(slug)
    state, delete = wpaste.boards.state(slug), wpaste.boards.delete
    came = []

    def comes_first(name, *args):
        if name == slug:
            if what == 'a use':
                came.append(client.get(f'/b/{slug}/messages').status_code)
            else:
                os.makedirs(os.path.join(state.base_dir, '2026-01-01'))
                open(os.path.join(state.base_dir, '2026-01-01', 'x.txt'), 'w').close()
                came.append(200)
        return delete(name, *args)
    monkeypatch.setattr(wpaste.boards, 'delete', comes_first)
    wpaste.sweep()
    assert came == [200] and is_there(slug)
    assert wpaste.boards.loaded_state(slug) is state and not state.deleted
    assert client.post(f'/b/{slug}/message', data={'message': 'still works'}).status_code == 200


def test_a_deletion_asks_again_once_it_has_the_locks(client, monkeypatch):
    '''A post has the board's lock as the deletion comes: the deletion waits, and then finds the board in use.'''
    slug, _ = new_board(client, 'append')
    leave(slug)
    state, asked, deletion = wpaste.boards.state(slug), threading.Event(), []
    real = wpaste.boards.holds_files

    def looks(name):
        if name == slug:
            asked.set()
        return real(name)

    with state.rows:                            # as store_post holds it while it writes a row
        unused_since = days_ago(31)
        thread = threading.Thread(target=lambda: deletion.append(wpaste.boards.delete(slug, unused_since)))
        monkeypatch.setattr(wpaste.boards, 'holds_files', looks)
        thread.start()
        assert not asked.wait(0.5)              # it looks at nothing before it has the lock
        os.makedirs(os.path.join(state.base_dir, '2026-01-01'))
        open(os.path.join(state.base_dir, '2026-01-01', 'x.txt'), 'w').close()
    thread.join(10)
    assert deletion == [False] and is_there(slug) and not state.deleted


def test_a_deletion_asks_only_once_it_has_the_registry(client, monkeypatch):
    slug, _ = new_board(client)
    leave(slug)
    asked, deletion = threading.Event(), []
    real = wpaste.boards.holds_files
    monkeypatch.setattr(wpaste.boards, 'holds_files', lambda name: asked.set() or real(name))
    with wpaste.boards._lock:                       # as a login holds it
        unused_since = days_ago(31)
        thread = threading.Thread(target=lambda: deletion.append(wpaste.boards.delete(slug, unused_since)))
        thread.start()
        assert not asked.wait(0.5)
        wpaste.boards.note_use(slug)
    thread.join(10)
    assert deletion == [False] and is_there(slug)


class LetGo:
    '''A lock that calls `then` each time it is let go altogether.'''
    def __init__(self, lock, then):
        self.lock, self.then, self.held = lock, then, 0

    def acquire(self):
        self.lock.acquire()
        self.held += 1

    def release(self):
        self.held -= 1
        self.lock.release()
        if not self.held:
            self.then()

    def __enter__(self):
        self.acquire()

    def __exit__(self, *_):
        self.release()


def test_no_login_gets_in_between_the_ask_and_the_removal(client, monkeypatch):
    '''Somebody logs in each time the deletion lets the registry go: that is once, when the board is gone.'''
    slug, _ = new_board(client)
    leave(slug)
    tokens, logging_in = [], []

    def log_in():
        if not logging_in:                          # not as the login itself lets go
            logging_in.append(True)
            tokens.append(wpaste.boards.issue_token(slug))
            logging_in.clear()
    monkeypatch.setattr(wpaste.boards, '_lock', LetGo(wpaste.boards._lock, log_in))
    assert wpaste.boards.delete(slug, days_ago(31))
    assert tokens == [None]


def refuses(monkeypatch, module, name, path):
    '''Let one call of the system fail for one path, as on a disk that has turned read-only.'''
    real = getattr(module, name)

    def call(first, *args, **kwargs):
        if str(first) == path:
            raise OSError(errno.EROFS, 'Read-only file system')
        return real(first, *args, **kwargs)
    monkeypatch.setattr(module, name, call)


@pytest.mark.parametrize('loaded', [True, False])
def test_a_disk_that_refuses_the_removal_leaves_the_board_whole(client, monkeypatch, capsys, loaded):
    slug, _ = new_board(client)
    leave(slug, loaded=loaded)
    capsys.readouterr()
    with monkeypatch.context() as m:
        refuses(m, wpaste.os, 'rename', os.path.join(wpaste.BOARDS_DIR, slug))
        wpaste.sweep()
    assert 'Removed' not in capsys.readouterr().out
    assert is_there(slug)
    assert client.post(f'/b/{slug}/message', data={'message': 'as before'}).status_code == 200
    assert [m['content'] for m in messages(client, f'/b/{slug}')] == ['as before']
    state = wpaste.boards.state(slug)
    state.index.commitAppendToFile()
    with open(os.path.join(state.base_dir, 'index.tsv')) as f:
        assert len(f.read().splitlines()) == 2          # its header and the post: the index is written again


def test_an_owners_deletion_that_the_disk_refuses_keeps_the_board_its_row_and_its_posts(client, monkeypatch):
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'mine'})
    row = wpaste.boards.meta(slug)
    with monkeypatch.context() as m:
        refuses(m, wpaste.os, 'rename', os.path.join(wpaste.BOARDS_DIR, slug))
        assert client.post(f'/b/{slug}/delete_board').status_code == 500
    assert is_there(slug) and wpaste.boards.meta(slug) == row
    assert [m['content'] for m in messages(client, f'/b/{slug}')] == ['mine']
    assert client.post(f'/b/{slug}/delete_board').status_code == 200 and not is_there(slug)


@pytest.mark.parametrize('module, call', [('builtins', 'open'), ('os', 'replace')])
def test_uses_that_cannot_be_written_remove_no_board_and_the_log_says_so(client, monkeypatch, capsys, module, call):
    slug, _ = new_board(client)
    leave(slug)
    capsys.readouterr()
    with monkeypatch.context() as m:
        refuses(m, __import__(module), call, f'{USES}.new')
        for _ in range(2):
            wpaste.sweep()
            assert is_there(slug)
            assert capsys.readouterr().out == (
                f"No empty board is removed while {USES} can't be written: Read-only file system\n")
        # The old file is taken away: after a restart it would speak for a time whose uses it doesn't hold.
        assert not os.path.exists(USES)
        assert client.get(f'/b/{slug}/last-update').status_code == 200
    wpaste.boards._used.clear()                     # a restart
    wpaste.sweep()
    assert is_there(slug)                           # a missing file counts every board from now
    leave(slug)
    wpaste.sweep()
    assert not is_there(slug)


def test_a_folder_in_the_place_of_the_file_removes_no_board(client, capsys):
    slug, _ = new_board(client)
    leave(slug)
    os.remove(USES)
    os.mkdir(USES)
    capsys.readouterr()
    try:
        for _ in range(2):
            wpaste.sweep()
            assert is_there(slug)
        assert capsys.readouterr().out.count("can't be written") == 2
    finally:
        os.rmdir(USES)


@pytest.mark.parametrize('text', ['', 'half', '{', 'null', '[1]', '[1, 2]', '{"a": 1}', '["x", {}]', '[NOW, ["SLUG"]]',
                                  '[NOW, {"SLUG": "x"}]', '[NOW, {"SLUG": Infinity}]', '[' * 100000],
                         ids=lambda text: text[:30] or 'empty')
def test_a_file_that_is_no_good_counts_every_board_from_now(client, text):
    slug, _ = new_board(client)
    leave(slug)
    if text == 'half':                  # cut in the middle
        with open(USES) as f:
            text = f.read()
        text = text[:len(text) // 2]
    write(text.replace('NOW', str(time.time_ns())).replace('SLUG', slug))
    wpaste.sweep()
    assert is_there(slug) and recent(written_down()[1][slug])


@pytest.mark.parametrize('days', [None, 2, -2, 400, -4000])
def test_a_server_that_did_not_sweep_for_a_day_counts_every_board_from_now(client, days):
    '''The first start with this version, a server that was off, an old backup, a clock that was wrong.'''
    slugs = [new_board(client)[0] for _ in range(3)]
    for slug in slugs[:2]:
        leave(slug)
    leave(slugs[2], -4000)                              # used while the clock was years ahead
    if days is None:
        os.remove(USES)
    else:
        write(json.dumps([days_ago(days), written_down()[1]]))
    wpaste.sweep()
    assert all(map(is_there, slugs))
    written, uses = written_down()
    assert recent(written) and recent(uses[slugs[0]]) and recent(uses[slugs[1]])
    leave(slugs[0])
    wpaste.sweep()
    assert [is_there(slug) for slug in slugs] == [False, True, True]


@pytest.mark.parametrize('days', [0.9, -0.9])
def test_a_file_written_less_than_a_day_from_now_is_gone_by(client, days):
    slug, _ = new_board(client)
    leave(slug)
    write(json.dumps([days_ago(days), written_down()[1]]))
    wpaste.sweep()
    assert not is_there(slug)


def set_clock(monkeypatch):
    '''Gives a function that puts the system's clock forward, or back, by days.'''
    real, real_ns, off = time.time, time.time_ns, [0]
    monkeypatch.setattr(time, 'time', lambda: real() + off[0])
    monkeypatch.setattr(time, 'time_ns', lambda: real_ns() + off[0] * 10**9)
    return lambda days: off.__setitem__(0, off[0] + days * DAY)


@pytest.mark.parametrize('when', ['list_boards', 'live_rows'])     # before the file is written, and after
@pytest.mark.parametrize('jump', [40, -40, 40 * 365, -40 * 365])
def test_a_clock_that_is_put_right_while_a_sweep_runs_removes_no_board(client, monkeypatch, when, jump):
    slug, _ = new_board(client)
    leave(slug, 400)                                # old, so that its making keeps nothing
    written, uses = written_down()
    write(json.dumps([written, {**uses, slug: days_ago(5)}]))
    clock = set_clock(monkeypatch)
    owner = wpaste.boards if when == 'list_boards' else wpaste
    real = getattr(owner, when)

    def put_right(*args):
        monkeypatch.setattr(owner, when, real)
        clock(jump)
        return real(*args)
    monkeypatch.setattr(owner, when, put_right)
    wpaste.sweep()
    wpaste.sweep()
    assert is_there(slug)


def test_a_service_that_may_write_the_files_but_does_not_own_them_keeps_what_is_used(client, monkeypatch):
    '''Its account was changed, and everybody let write (chmod -R a+rwX): the system still refuses it to set the time or
    the mode of a file that it does not own.'''
    def refused(path, *args, **kwargs):
        raise PermissionError(errno.EPERM, 'Operation not permitted', path)

    slug, _ = new_board(client)
    leave(slug)
    for call in ('utime', 'chmod', 'chown'):
        monkeypatch.setattr(wpaste.os, call, refused)
    assert client.get(f'/b/{slug}/last-update').status_code == 200
    wpaste.sweep()
    wpaste.boards._used.clear()                     # a restart
    wpaste.sweep()
    assert is_there(slug)


def test_a_request_that_began_before_a_board_went_notes_no_use_of_it(client):
    slug, _ = new_board(client)
    assert wpaste.boards.delete(slug)
    wpaste.boards.note_use(slug)
    wpaste.sweep()
    assert slug not in wpaste.boards._used and slug not in written_down()[1] and not is_there(slug)


def test_the_log_says_how_many_went_and_names_none(client, capsys):
    slugs = [new_board(client)[0] for _ in range(3)]
    wpaste.sweep()
    capsys.readouterr()
    for gone in (slugs[:1], slugs[1:], []):
        for slug in gone:
            leave(slug)
        wpaste.sweep()
        assert capsys.readouterr().out == {
            1: 'Removed 1 board that was empty and unused for 31 days\n',
            2: 'Removed 2 boards that were empty and unused for 31 days\n', 0: ''}[len(gone)]


def test_a_poll_held_on_a_board_that_goes_ends(client, slots, monkeypatch):    # noqa: F811
    slots(2)
    slug, _ = new_board(client, 'read')
    leave(slug)
    state = wpaste.boards.state(slug)
    wpaste.plugins.take()                   # their first load moves every board's clock: before it is read
    went_in, clock = entered(state, monkeypatch), state.last_update
    thread, answer = held_poll(f'/b/{slug}/last-update?wait={clock}')
    assert went_in.wait(5)
    wpaste.sweep()
    answered(thread, answer, AT_ONCE)
    assert answer['json']['last_update'] != clock and not is_there(slug)


@pytest.mark.parametrize('seconds, words', [(31 * DAY, '31 days'), (DAY, '1 day'), (36 * 3600, '36 hours'),
                                            (3600, '1 hour'), (5400, '90 minutes'), (61, '61 seconds')])
def test_a_duration_is_said_in_the_largest_unit_that_divides_it(client, monkeypatch, seconds, words):
    assert wpaste.say_duration(seconds) == words
    monkeypatch.setattr(wpaste, 'EMPTY_BOARD_LIFE', seconds)
    assert f'is empty and unused for {words} is removed' in client.get('/').get_data(as_text=True)


def test_the_example_config_has_the_default():
    with open(os.path.join(ROOT, 'wpaste.config.example.json')) as f:
        said = json.load(f)['EMPTY_BOARD_LIFE']
    assert said == wpaste.DEFAULT_CONFIG['EMPTY_BOARD_LIFE'] == '31d'
    assert wpaste.EMPTY_BOARD_LIFE == 31 * DAY


def test_a_page_load_drops_the_logins_that_have_ended_from_the_cookie(client):
    slugs = [new_board(client)[0] for _ in range(4)]
    wpaste.boards.delete(slugs[0])
    wpaste.boards.regen_secret(slugs[1])                # ends every login
    assert client.get(f'/b/{slugs[2]}').status_code == 200
    with client.session_transaction() as session:
        assert set(session['b']) == set(slugs[2:])
    for slug in slugs[2:]:
        assert client.get(f'/b/{slug}/messages').get_json()['authed'] is True
