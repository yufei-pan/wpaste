'''Held polls: a poll of /last-update that names the clock it drew (?wait=<clock>) is held until the board's clock
differs from it, the server stops, or WAIT_MAX passes, while one of the server's slots is free; past the slots, or with
no wait, it answers at once as before. The answer is the same in every case: the board's clock as it is then.'''
import json
import os
import re
import runpy
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.request

import pytest

import app as wpaste
from conftest import ROOT, new_board

AT_ONCE = 1.0      # s: "at once" for an answer; the hold is 25 s (0.3 s in the tests that shorten it), so near it is a hold


def js_digits(clock):
    '''The digits JavaScript prints for the clock read as a JSON number: the double's shortest round-trip digits
    (Python's repr gives the same ones), padded with zeros to the integer's length, as Number.prototype.toString does
    below 1e21.'''
    mantissa, _, exp = repr(float(clock)).partition('e+')
    digits = mantissa.replace('.', '')
    return (digits + '0' * int(exp))[:int(exp) + 1]


_started = []      # the threads held_poll started in this test: the slots fixture joins them


def held_poll(path, client=None, **kw):
    '''GET `path` in a daemon thread of its own, with its own test client (or the one given, which then no other
    thread uses meanwhile); the dict it returns gets status, json and seconds when the answer comes.'''
    answer = {}
    client = client or wpaste.app.test_client()

    def run():
        start = time.monotonic()
        r = client.get(path, **kw)
        answer.update(status=r.status_code, json=r.get_json(), seconds=time.monotonic() - start)

    thread = threading.Thread(target=run, daemon=True)
    _started.append(thread)
    thread.start()
    return thread, answer


def entered(state, monkeypatch):
    '''An event set when a poll on `state` goes into its wait, under the board's condition: a change made after it is
    set reaches the wait (the change waits for the condition's lock, which the wait gives up only while it waits).'''
    event = threading.Event()
    original = state.changed.wait_for

    def spy(*args, **kw):
        event.set()
        return original(*args, **kw)

    monkeypatch.setattr(state.changed, 'wait_for', spy)
    return event


def answered(thread, answer, timeout=5):
    thread.join(timeout)
    assert not thread.is_alive(), 'the poll is still held'
    return answer


@pytest.fixture
def slots(monkeypatch):
    '''slots(n) installs HeldPolls(n) as the server's; at teardown every held poll is ended and its thread joined, so a
    failing test leaves no thread waiting.'''
    _started.clear()

    def install(n):
        polls = wpaste.HeldPolls(n)
        monkeypatch.setattr(wpaste, 'held_polls', polls)
        return polls

    yield install
    wpaste.held_polls.end()
    for thread in _started:
        thread.join(5)
    _started.clear()


def test_without_wait_the_poll_answers_at_once_as_before(client, slots):
    slots(2)
    start = time.monotonic()
    r = client.get('/last-update')
    assert time.monotonic() - start < AT_ONCE
    assert r.status_code == 200
    assert list(r.get_json()) == ['last_update']
    assert r.get_json()['last_update'] == wpaste.default_board.last_update


def test_a_held_poll_answers_when_the_board_changes(client, slots, monkeypatch):
    '''And the plugins are taken once, at the request's entry, before the wait: a plugin change reaches an open board
    within one hold.'''
    slots(2)
    state = wpaste.default_board
    calls = []
    take = wpaste.plugins.take
    monkeypatch.setattr(wpaste.plugins, 'take', lambda: (calls.append('take'), take())[1])
    original_wait = state.changed.wait_for
    went_in = threading.Event()

    def spy(*args, **kw):
        calls.append('wait')
        went_in.set()
        return original_wait(*args, **kw)

    monkeypatch.setattr(state.changed, 'wait_for', spy)
    clock = state.last_update
    thread, answer = held_poll(f'/last-update?wait={clock}')
    assert went_in.wait(5)
    assert client.post('/message', data={'message': 'x'}).status_code == 200
    answered(thread, answer)
    assert answer['status'] == 200
    assert answer['json']['last_update'] != clock
    assert answer['json']['last_update'] == state.last_update
    assert answer['seconds'] < 5          # the page's poll interval before held polls: later brings nothing
    assert calls[:2] == ['take', 'wait'] and calls.count('take') == 1


def test_a_held_poll_answers_with_the_same_clock_after_wait_max(slots, monkeypatch):
    slots(2)
    monkeypatch.setattr(wpaste, 'WAIT_MAX', 0.3)
    clock = wpaste.default_board.last_update
    thread, answer = held_poll(f'/last-update?wait={clock}')
    answered(thread, answer)
    assert answer['status'] == 200
    assert answer['json'] == {'last_update': clock}
    assert answer['seconds'] >= 0.3


def test_the_clock_as_the_page_sends_it_back_is_held(client, slots, monkeypatch):
    '''The clock is nanoseconds, past 2**53: the page holds it as a double and sends back JavaScript's digits for it,
    which are not the server's integer. They are compared as doubles, so the page's poll is held.'''
    slots(2)
    state = wpaste.default_board
    clock = 1797372149750636345           # a clock of 2026-12-15, not a multiple of the doubles' spacing there (256)
    monkeypatch.setattr(state, 'last_update', clock)
    assert float(clock) != clock
    assert js_digits(clock) == '1797372149750636300' != str(clock)
    went_in = entered(state, monkeypatch)
    thread, answer = held_poll(f'/last-update?wait={js_digits(clock)}')
    assert went_in.wait(5)
    time.sleep(0.3)
    assert thread.is_alive()
    assert client.post('/message', data={'message': 'x'}).status_code == 200
    answered(thread, answer)
    assert answer['status'] == 200 and answer['json']['last_update'] != clock


def test_a_wait_naming_another_clock_answers_at_once(slots):
    slots(2)
    clock = wpaste.default_board.last_update
    thread, answer = held_poll(f'/last-update?wait={clock - 10**6}')
    answered(thread, answer, AT_ONCE)
    assert answer['status'] == 200
    assert answer['json'] == {'last_update': clock}


# Each value with a clock it would equal if it were read by float() alone, so a looser rule would hold the poll.
@pytest.mark.parametrize('wait, clock', [
    ('', None),
    ('abc', None),
    ('1e18', 10**18),
    ('-5', -5),
    ('1_000', 1000),
    ('١٢٣', 123),          # Arabic-Indic digits: float() reads them as 123
    ('１２３', 123),          # fullwidth digits, the same
    ('12.0', 12),
    ('12.5', None),
    ('{clock}x', None),
], ids=['empty', 'letters', 'exponent', 'minus', 'underscore', 'arabic-indic', 'fullwidth', 'point', 'fraction',
        'clock-and-a-letter'])
def test_a_wait_that_is_not_ascii_digits_is_a_plain_poll(slots, monkeypatch, wait, clock):
    '''`wait` only asks for a hold: anything but ASCII digits (the whitespace around them trimmed, as `limit`'s) is the
    same as no wait, never a 400, and an odd client still gets the clock.'''
    slots(2)
    if clock is not None:
        monkeypatch.setattr(wpaste.default_board, 'last_update', clock)
    clock = wpaste.default_board.last_update
    thread, answer = held_poll('/last-update', query_string={'wait': wait.format(clock=clock)})
    answered(thread, answer, AT_ONCE)
    assert answer['status'] == 200
    assert answer['json'] == {'last_update': clock}


def test_the_whitespace_around_a_wait_is_trimmed(client, slots, monkeypatch):
    slots(2)
    state = wpaste.default_board
    went_in = entered(state, monkeypatch)
    thread, answer = held_poll('/last-update', query_string={'wait': f' \t{state.last_update} '})
    assert went_in.wait(5)
    time.sleep(0.3)
    assert thread.is_alive()
    assert client.post('/message', data={'message': 'x'}).status_code == 200
    assert answered(thread, answer)['status'] == 200


def test_past_the_slots_a_wait_answers_at_once(client, slots, monkeypatch):
    '''Past the slots a poll that asks to wait is a plain poll (the page then polls at its 5 s tick); a hold that ended
    gives its slot back.'''
    slots(1)
    state = wpaste.default_board
    went_in = entered(state, monkeypatch)
    clock = state.last_update
    first = held_poll(f'/last-update?wait={clock}')
    assert went_in.wait(5)
    start = time.monotonic()
    r = client.get(f'/last-update?wait={clock}')
    assert time.monotonic() - start < AT_ONCE
    assert r.status_code == 200 and r.get_json() == {'last_update': clock}
    assert first[0].is_alive()
    assert client.post('/message', data={'message': 'x'}).status_code == 200
    answered(*first)
    went_in.clear()
    third = held_poll(f'/last-update?wait={state.last_update}')
    assert went_in.wait(5)
    time.sleep(0.3)
    assert third[0].is_alive()


def test_a_change_on_another_board_leaves_a_held_poll_held(client, slots, monkeypatch):
    slots(2)
    monkeypatch.setattr(wpaste, 'WAIT_MAX', 1.5)
    slug, _ = new_board(client, 'public')
    state = wpaste.boards.loaded_state(slug)
    went_in = entered(state, monkeypatch)
    clock = state.last_update
    thread, answer = held_poll(f'/b/{slug}/last-update?wait={clock}')
    assert went_in.wait(5)
    assert client.post('/message', data={'message': 'x'}).status_code == 200
    time.sleep(0.3)
    assert thread.is_alive()
    answered(thread, answer)
    assert answer['status'] == 200 and answer['json'] == {'last_update': clock}
    assert answer['seconds'] >= 1.5


def test_a_stop_ends_every_held_poll(client, slots, monkeypatch):
    '''The server's stop (gunicorn.conf.py's signal handlers call end()) answers every held poll at once, with the clock
    as it is, as a hold that ran out answers; and none is held after.'''
    slots(2)
    slug, _ = new_board(client, 'public')
    named = wpaste.boards.loaded_state(slug)
    default = wpaste.default_board
    in_default, in_named = entered(default, monkeypatch), entered(named, monkeypatch)
    clocks = default.last_update, named.last_update
    polls = held_poll(f'/last-update?wait={clocks[0]}'), held_poll(f'/b/{slug}/last-update?wait={clocks[1]}')
    assert in_default.wait(5) and in_named.wait(5)
    start = time.monotonic()
    wpaste.held_polls.end()
    for (thread, answer), clock in zip(polls, clocks):
        answered(thread, answer, AT_ONCE)
        assert answer['status'] == 200 and answer['json'] == {'last_update': clock}
    assert time.monotonic() - start < AT_ONCE
    start = time.monotonic()
    r = client.get(f'/last-update?wait={clocks[0]}')
    assert time.monotonic() - start < AT_ONCE
    assert r.status_code == 200 and r.get_json() == {'last_update': clocks[0]}


def test_deleting_a_board_ends_the_poll_held_on_it(client, slots, monkeypatch):
    slots(2)
    slug, _ = new_board(client, 'public')
    state = wpaste.boards.loaded_state(slug)
    went_in = entered(state, monkeypatch)
    clock = state.last_update
    thread, answer = held_poll(f'/b/{slug}/last-update?wait={clock}')
    assert went_in.wait(5)
    start = time.monotonic()
    assert client.post(f'/b/{slug}/delete_board').status_code == 200
    answered(thread, answer, AT_ONCE)
    assert time.monotonic() - start < AT_ONCE
    assert answer['status'] == 200 and answer['json']['last_update'] != clock
    assert client.get(f'/b/{slug}/last-update').status_code == 404


def test_a_logout_ends_a_held_poll_and_the_next_poll_is_refused(client, slots, monkeypatch):
    '''No login check after the wait: every end of a login moves the board's clock, so a poll held across it answers at
    once with the new clock, and the page's next request meets the 401.'''
    slots(2)
    slug, _ = new_board(client, 'private')
    state = wpaste.boards.loaded_state(slug)
    tab = wpaste.app.test_client()          # another tab of the owner's browser: the same cookie, its own client
    tab.set_cookie('session', client.get_cookie('session').value)
    went_in = entered(state, monkeypatch)
    clock = state.last_update
    thread, answer = held_poll(f'/b/{slug}/last-update?wait={clock}', tab)
    assert went_in.wait(5)
    start = time.monotonic()
    assert client.post(f'/b/{slug}/logout').status_code == 200
    answered(thread, answer, AT_ONCE)
    assert time.monotonic() - start < AT_ONCE
    assert answer['status'] == 200 and answer['json']['last_update'] != clock
    assert tab.get(f'/b/{slug}/last-update').status_code == 401


BODY = re.compile(r'<body\b[^>]*>')


def test_without_the_servers_hook_no_poll_is_held(client):
    '''flask run, python app.py and the test client run no gunicorn hook: no slots, every poll answers at once and the
    page polls every 5 s, as before.'''
    assert wpaste.held_polls.slots == 0
    clock = wpaste.default_board.last_update
    start = time.monotonic()
    r = client.get(f'/last-update?wait={clock}')
    assert time.monotonic() - start < AT_ONCE
    assert r.status_code == 200 and r.get_json() == {'last_update': clock}
    assert 'data-wait' not in BODY.search(client.get('/').get_data(as_text=True)).group()


def test_slots_are_the_threads_past_eight(client, capsys):
    '''The threads gunicorn runs, less the 8 every other request had before held polls; the page is told the most the
    server holds a poll (data-wait, in s) only when it holds any.'''
    slug, _ = new_board(client, 'public')
    pages = '/', f'/b/{slug}'
    capsys.readouterr()                   # the board's creation logs a line
    assert wpaste.serve_held_polls(9) == 1
    assert wpaste.serve_held_polls(8) == 0
    assert wpaste.serve_held_polls(4) == 0
    assert capsys.readouterr().out.splitlines() == [
        'Held polls: 1 of 9 threads (8 kept for every other request)',
        'Held polls: none (8 threads; held polls need more than 8, and a --threads on gunicorn\'s command line wins'
        ' over gunicorn.conf.py)',
        'Held polls: none (4 threads; held polls need more than 8, and a --threads on gunicorn\'s command line wins'
        ' over gunicorn.conf.py)',
    ]
    for page in pages:
        assert 'data-wait' not in BODY.search(client.get(page).get_data(as_text=True)).group()
    assert wpaste.serve_held_polls(32) == 24
    assert wpaste.held_polls.slots == 24
    assert capsys.readouterr().out == 'Held polls: 24 of 32 threads (8 kept for every other request)\n'
    for page in pages:
        assert 'data-wait="25"' in BODY.search(client.get(page).get_data(as_text=True)).group()


# --- under gunicorn ---------------------------------------------------------------------------------------------------
STOP_SIGNALS = signal.SIGTERM, signal.SIGINT, signal.SIGQUIT


def test_the_gunicorn_hook_tells_the_app_its_threads_and_chains_the_stop_signals():
    '''gunicorn.conf.py runs one worker of 32 threads, and its post_worker_init tells the app the thread count (24
    held polls) and chains the stop signals: each ends every held poll, then runs the handler gunicorn's worker installed
    before the hook (a stop, a quick stop or a Ctrl+C would otherwise wait out the longest hold).'''
    conf = runpy.run_path(os.path.join(ROOT, 'gunicorn.conf.py'))
    assert conf['workers'] == 1 and conf['threads'] == 32
    saved = {sig: signal.getsignal(sig) for sig in STOP_SIGNALS}
    got = []
    try:
        for sig in STOP_SIGNALS:
            signal.signal(sig, lambda sig, frame: got.append(sig))     # stands in for the worker's handler
        conf['post_worker_init'](types.SimpleNamespace(cfg=types.SimpleNamespace(threads=32)))
        assert wpaste.held_polls.slots == 24
        for sig in STOP_SIGNALS:
            wpaste.held_polls.stopping = False
            got.clear()
            signal.getsignal(sig)(sig, None)
            assert got == [sig]
            assert wpaste.held_polls.stopping
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def test_under_gunicorn_a_post_ends_a_held_poll_and_a_stop_ends_one_at_once():
    '''A real gunicorn from gunicorn.conf.py: the page says it holds polls, a held poll answers when a post lands, and
    a stop (SIGTERM, what systemd and docker send) ends the held poll at once, with the clock it named, and the server
    exits well inside the example unit's TimeoutStopSec=5, after which systemd kills it (measured: 0.3 s; without the
    hook's chain 23 s, the longest hold left).'''
    tmp = tempfile.mkdtemp(prefix='wpaste-gunicorn-')
    with open(os.path.join(tmp, 'wpaste.config.json'), 'w') as f:
        json.dump({'DEBUG': False}, f)
    port = free_port()
    base = f'http://127.0.0.1:{port}'
    log = open(os.path.join(tmp, 'server.log'), 'w+')
    proc = subprocess.Popen(
        [sys.executable, '-m', 'gunicorn', '-c', os.path.join(ROOT, 'gunicorn.conf.py'), '--pythonpath', ROOT,
         '-b', f'127.0.0.1:{port}', 'app:app'],
        cwd=tmp, env={**os.environ, 'HOME': tmp, 'XDG_RUNTIME_DIR': tmp, 'PYTHONDONTWRITEBYTECODE': '1'},
        stdout=log, stderr=subprocess.STDOUT)
    polls = []

    def get(path, timeout=40):
        with urllib.request.urlopen(base + path, timeout=timeout) as r:
            return r.status, r.read().decode()

    def hold(path):
        answer = {}

        def run():
            status, body = get(path)
            answer.update(status=status, json=json.loads(body), at=time.monotonic())

        thread = threading.Thread(target=run, daemon=True)
        polls.append(thread)
        thread.start()
        return thread, answer

    def clock():
        return json.loads(get('/last-update')[1])['last_update']

    try:
        deadline = time.monotonic() + 30           # it starts in about a second
        while True:
            try:
                page = get('/', timeout=5)[1]
                break
            except OSError:
                assert proc.poll() is None and time.monotonic() < deadline, 'the server did not start'
                time.sleep(0.1)
        assert 'data-wait="25"' in page
        log.seek(0)
        assert 'Held polls: 24 of 32 threads' in log.read()

        seen = clock()
        thread, answer = hold(f'/last-update?wait={seen}')
        time.sleep(1)
        assert thread.is_alive()
        request = urllib.request.Request(base + '/message', data=b'message=x', method='POST')
        posted = time.monotonic()
        with urllib.request.urlopen(request, timeout=10) as r:
            assert r.status == 200
        thread.join(5)
        assert not thread.is_alive() and answer['status'] == 200
        assert answer['json']['last_update'] != seen
        assert answer['at'] - posted < 5

        seen = clock()
        thread, answer = hold(f'/last-update?wait={seen}')
        time.sleep(1)
        assert thread.is_alive()
        stopped = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=10)
        assert time.monotonic() - stopped < 5
        thread.join(5)
        assert answer['status'] == 200 and answer['json'] == {'last_update': seen}
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for thread in polls:
            thread.join(5)
        log.close()
        shutil.rmtree(tmp, ignore_errors=True)
