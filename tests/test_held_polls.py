'''Held polls: a poll of /last-update that names the clock it drew (?wait=<clock>) is held until the board's clock
differs from it, the server stops, or WAIT_MAX passes, while one of the server's slots is free; past the slots, or with
no wait, it answers at once as before. The answer is the same in every case: the board's clock as it is then.'''
import contextlib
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
import urllib.error
import urllib.request

import pytest

import app as wpaste
from conftest import ROOT, new_board

AT_ONCE = 1.0      # s: "at once" for an answer; the hold is 25 s (shortened to 0.3 s or 3 s in the tests that wait it
                   # out), so an answer near it is a hold
# s: the most a held poll takes to answer after the change that ends it, timed from the end of the change's own request.
# Measured 2026-12-15 in Chromium 160 and WebKit 27.2, each from the end of a post's answer to the new card on the page,
# which is this step and the page's own list fetch and drawing, in two sets of runs: 1 to 9 ms in the first (3, 6 and 4
# ms in Chromium and 1, 2 and 3 in WebKit in its first run, 2 to 9 ms in the later runs, host load average 5 to 10), and
# 12 to 26 ms in the second (host load average 6 to 16: 12 to 22 after a load and for pairs of posts, the 26 the second
# post of a triple in WebKit). Half a second is about 19 times the worst of them, 26 ms, room for a loaded host, and
# under the one second a hold that looked at the clock once a second instead of being woken would take.
CHANGE_TO_ANSWER = 0.5
# s: the same, for 24 polls held by a real gunicorn, each answered by its own thread. In a container held to 5% of a CPU
# the slowest of 144 answers (6 rounds of 24) took 398 ms in one probe and 299 ms in a second (host load average 1.6 to
# 1.8), in steps of about 100 ms (the scheduler's quota period), where the whole CPU took at most 3.5 and 4.0 ms (probes
# of 2026-12-15): half a second sat on the edge of such a host, 2 s is five times the 398 and still far under the 25 s a
# poll whose thread is never woken would hold (the 0.5 s above stays in-process).
CHANGE_TO_ANSWER_UNDER_GUNICORN = 2.0
# s: from a stop signal to the end of the worker, with the poll answered. Measured 0.10 to 0.20 s on a whole CPU and
# 0.42 to 1.22 s in a container held to 5% of one (probes of 2026-12-15, the four stops of the test: 0.52 to 1.22 s in
# one set, the load not noted, and 0.42 to 0.60 s in another at host load average 1.5 to 1.6): 2 s is about 1.6 times the
# slowest, under the 2.2 s a stop takes with a browser's kept-alive connection open (this test's client leaves none)
# and far under the 24 s a hold that nothing ended leaves. A stop that waits before it answers, for the hold or for a
# timer, fails the answer's AT_ONCE; one that answers at once and then waits is caught only by this bound, from a wait
# of about two seconds.
STOP_TO_GONE = 2.0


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
        try:
            r = client.get(path, **kw)
            answer['status'] = r.status_code
            answer['json'] = r.get_json()
        except BaseException as e:                    # noqa: BLE001: whatever it was, the test's assertion shows it
            answer['error'] = repr(e)
        answer['at'] = time.monotonic()
        answer['seconds'] = answer['at'] - start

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


@pytest.fixture(autouse=True)
def plugins_loaded():
    '''The app's plugins are loaded before each test, whichever test runs first: a registry that has not loaded yet
    loads at the first request that takes the plugins, which moves every board's clock and logs a line. A test that
    read a board's clock before that request would then hold or answer on a clock already out of date (the first
    request of test_without_the_servers_hook_no_poll_is_held), and one that reads the log
    (test_slots_are_the_threads_past_eight) would find the load line in it; run after any other test of the process,
    both passed. Each test of this file passes run alone.'''
    wpaste.plugins.take()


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
    assert thread.is_alive()
    assert client.post('/message', data={'message': 'x'}).status_code == 200
    posted = time.monotonic()
    answered(thread, answer)
    assert answer['status'] == 200
    assert answer['json']['last_update'] != clock
    assert answer['json']['last_update'] == state.last_update
    assert answer['at'] - posted < CHANGE_TO_ANSWER       # a wake-up at the change, not a look at the clock later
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


# A value float() or int() would read as a number comes with a board clock equal to that number, so a looser rule than
# ASCII digits would hold the poll (the answer would take WAIT_MAX, not AT_ONCE); the others (empty, letters, a clock
# and a letter) have none: a rule that refused them with a 400, or took a clock's prefix, fails on them.
@pytest.mark.parametrize('wait, clock', [
    ('', None),
    ('abc', None),
    ('1e18', 10**18),
    ('-5', -5),
    ('1_000', 1000),
    ('١٢٣', 123),          # Arabic-Indic digits: float() reads them as 123
    ('１２３', 123),          # fullwidth digits, the same
    ('12.0', 12),
    ('{clock}x', None),
], ids=['empty', 'letters', 'exponent', 'minus', 'underscore', 'arabic-indic', 'fullwidth', 'point',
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
    monkeypatch.setattr(wpaste, 'WAIT_MAX', 3)           # the hold outlasts a post and a pause on a loaded host
    slug, _ = new_board(client, 'public')
    state = wpaste.boards.loaded_state(slug)
    went_in = entered(state, monkeypatch)
    clock = state.last_update
    thread, answer = held_poll(f'/b/{slug}/last-update?wait={clock}')
    assert went_in.wait(5)
    assert thread.is_alive()
    assert client.post('/message', data={'message': 'x'}).status_code == 200      # the default board's
    time.sleep(0.3)
    assert thread.is_alive()
    answered(thread, answer)
    assert answer['status'] == 200 and answer['json'] == {'last_update': clock}
    assert answer['seconds'] >= 3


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


class RacingSlots:
    """Stands in for HeldPolls' semaphore and, where `when` says, moves the board's clock (`state.bump()`) or stops the
    server (`polls.end()`): where a poll that passed its entry check is about to take a slot ('before': a change),
    has taken it and is about to wait ('after': a change), or has taken it when the server stops ('stop')."""
    def __init__(self, real, when, state, polls):
        self.real, self.when, self.state, self.polls = real, when, state, polls

    def acquire(self, blocking=True):
        if self.when == 'before':
            self.state.bump()
        taken = self.real.acquire(blocking=blocking)
        if self.when == 'after':
            self.state.bump()
        elif self.when == 'stop':
            self.polls.end()
        return taken

    def release(self):
        self.real.release()


@pytest.mark.parametrize('when', ['before', 'after', 'stop'])
def test_a_change_or_a_stop_between_the_entry_check_and_the_wait_ends_the_hold_at_once(monkeypatch, when):
    """The window between the clock's check at the entry and the wait: a change that lands in it (before the slot is
    taken, or after) or a stop (after) must not be missed. The wait reads the clock under the condition the change sets
    it under, so it sees the new clock and returns; a hold that went to sleep on the old one would sleep WAIT_MAX
    (shortened here to 3 s). The slot is given back each time."""
    state = wpaste.default_board
    polls = wpaste.HeldPolls(2)
    polls._free = RacingSlots(polls._free, when, state, polls)
    monkeypatch.setattr(wpaste, 'held_polls', polls)
    monkeypatch.setattr(wpaste, 'WAIT_MAX', 3)
    seen = float(state.last_update)
    start = time.monotonic()
    polls.hold(state, seen)
    assert time.monotonic() - start < AT_ONCE
    assert float(state.last_update) != seen or when == 'stop'
    assert polls._free.real._value == 2


def test_a_stop_takes_no_lock_a_request_thread_holds_across_a_disk_read(client, slots):
    """The stop's signal handler (end()) runs on the main thread: a lock a request thread holds for a while, the board
    registry's across the load of a board's index from disk, would hold the stop (and gunicorn's own handler after it)
    for as long, and the service manager kills a stop past its timeout. end() copies the loaded boards without it."""
    slots(2)
    slug, _ = new_board(client, 'public')
    state = wpaste.boards.loaded_state(slug)
    holding, release = threading.Event(), threading.Event()

    def hold_the_registry():
        with wpaste.boards._lock:
            holding.set()
            release.wait(10)

    locker = threading.Thread(target=hold_the_registry, daemon=True)
    locker.start()
    try:
        assert holding.wait(5)
        ended = threading.Thread(target=wpaste.held_polls.end, daemon=True)
        ended.start()
        ended.join(AT_ONCE)
        assert not ended.is_alive(), 'end() waited for the registry lock'
        assert wpaste.held_polls.stopping
        assert state in wpaste.boards.loaded_states_now()
    finally:
        release.set()
        locker.join(5)


BODY = re.compile(r'<body\b[^>]*>')


def test_without_the_servers_hook_no_poll_is_held(client):
    """With no slots every poll answers at once and the page polls every 5 s, as before (conftest installs none, as the
    module does with no hook: test_the_module_holds_no_poll_until_the_hook_says_so is the module's own default)."""
    assert wpaste.held_polls.slots == 0
    clock = wpaste.default_board.last_update
    start = time.monotonic()
    r = client.get(f'/last-update?wait={clock}')
    assert time.monotonic() - start < AT_ONCE
    assert r.status_code == 200 and r.get_json() == {'last_update': clock}
    assert 'data-wait' not in BODY.search(client.get('/').get_data(as_text=True)).group()


def test_the_module_holds_no_poll_until_the_hook_says_so():
    """What `flask run` and `python app.py` have: a process of its own imports the module, with no hook, and finds no
    slot, no data-wait on the page and an answer at once to a poll that asks to wait (conftest's own reset to no slots
    would hide a module that started with some)."""
    tmp = tempfile.mkdtemp(prefix='wpaste-import-')
    try:
        with open(os.path.join(tmp, 'wpaste.config.json'), 'w') as f:
            json.dump({'DEBUG': False}, f)
        code = (f'import sys; sys.path.insert(0, {ROOT!r}); import app, json, re; c = app.app.test_client(); '
                "clock = c.get('/last-update').get_json()['last_update']; "
                "r = c.get(f'/last-update?wait={clock}'); "
                "body = re.search(r'<body[^>]*>', c.get('/').get_data(as_text=True)); "
                'print(json.dumps([app.held_polls.slots, r.status_code, r.get_json()["last_update"] == clock, '
                "'data-wait' in body.group()]))")
        done = subprocess.run([sys.executable, '-c', code], cwd=tmp, capture_output=True, text=True, timeout=60,
                              env={**os.environ, 'HOME': tmp, 'PYTHONDONTWRITEBYTECODE': '1'})
        assert done.returncode == 0, done.stderr
        assert json.loads(done.stdout.splitlines()[-1]) == [0, 200, True, False]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_slots_are_the_threads_past_eight(client, capsys):
    """The threads gunicorn runs, less the 8 every other request had before held polls; the page is told the most the
    server holds a poll (data-wait, in s) only when it holds any. With none, the log line says why (a --threads on the
    command line or in GUNICORN_CMD_ARGS, which both win over gunicorn.conf.py)."""
    slug, _ = new_board(client, 'public')
    pages = '/', f'/b/{slug}'
    capsys.readouterr()                   # the board's creation logs a line
    assert wpaste.serve_held_polls(9) == 1
    assert wpaste.serve_held_polls(8) == 0
    assert wpaste.serve_held_polls(4) == 0
    none = ("Held polls: none ({} threads; held polls need more than 8, and a --threads on gunicorn's command line or "
            'in GUNICORN_CMD_ARGS wins over gunicorn.conf.py)')
    assert capsys.readouterr().out.splitlines() == [
        'Held polls: 1 of 9 threads (8 kept for every other request)', none.format(8), none.format(4)]
    for page in pages:
        assert 'data-wait' not in BODY.search(client.get(page).get_data(as_text=True)).group()
    assert wpaste.serve_held_polls(32) == 24
    assert wpaste.held_polls.slots == 24
    assert capsys.readouterr().out == 'Held polls: 24 of 32 threads (8 kept for every other request)\n'
    for page in pages:
        assert 'data-wait="25"' in BODY.search(client.get(page).get_data(as_text=True)).group()


# --- the hook ---------------------------------------------------------------------------------------------------------
STOP_SIGNALS = signal.SIGTERM, signal.SIGINT, signal.SIGQUIT


@pytest.fixture
def worker_signals():
    """Stand-ins for the handlers gunicorn's gthread worker installs before the hook: TERM's (handle_exit) sets the
    worker's `alive` flag and wakes its poller, and returns; INT's and QUIT's (handle_quit) shut the thread pool down
    without waiting, set the flag and leave by SystemExit. The stand-ins record what each saw of the app's `stopping`
    when it ran, and raise SystemExit for INT and QUIT; the real handlers are put back at the end."""
    saved = {sig: signal.getsignal(sig) for sig in STOP_SIGNALS}
    ran = []

    def handler(sig, frame):
        ran.append((sig, wpaste.held_polls.stopping))
        if sig != signal.SIGTERM:
            raise SystemExit(0)

    for sig in STOP_SIGNALS:
        signal.signal(sig, handler)
    try:
        yield ran, handler
    finally:
        for sig, original in saved.items():
            signal.signal(sig, original)


def test_the_gunicorn_hook_tells_the_app_its_threads_and_chains_the_stop_signals(worker_signals, monkeypatch):
    """gunicorn.conf.py runs one worker of 32 threads, and its post_worker_init tells the app the thread count (24 held
    polls) and chains the stop signals: each ends every held poll, THEN runs the handler gunicorn's worker installed
    before the hook, which for INT and QUIT raises SystemExit (handle_quit), so anything after it would never run: a
    Ctrl+C or a quick stop would otherwise wait out the longest hold."""
    ran, handler = worker_signals
    monkeypatch.setattr(wpaste, 'held_polls', wpaste.held_polls)           # put back whatever the hook installs
    conf = runpy.run_path(os.path.join(ROOT, 'gunicorn.conf.py'))
    assert conf['workers'] == 1 and conf['threads'] == 32
    conf['post_worker_init'](types.SimpleNamespace(cfg=types.SimpleNamespace(threads=32)))
    assert wpaste.held_polls.slots == 24
    for sig in STOP_SIGNALS:
        wpaste.held_polls.stopping = False
        ran.clear()
        if sig == signal.SIGTERM:
            signal.getsignal(sig)(sig, None)
        else:
            with pytest.raises(SystemExit):
                signal.getsignal(sig)(sig, None)
        assert ran == [(sig, True)]          # the stand-in ran once, and the app was already stopping


def test_the_gunicorn_hook_runs_the_workers_handler_whatever_ending_the_polls_does(worker_signals, monkeypatch):
    """gunicorn's own handler always runs: an exception in end() must not skip it (the worker would go on running)."""
    ran, handler = worker_signals
    monkeypatch.setattr(wpaste, 'held_polls', wpaste.held_polls)
    conf = runpy.run_path(os.path.join(ROOT, 'gunicorn.conf.py'))
    conf['post_worker_init'](types.SimpleNamespace(cfg=types.SimpleNamespace(threads=32)))

    def broken(self):
        raise RuntimeError('end() failed')

    monkeypatch.setattr(wpaste.HeldPolls, 'end', broken)
    with pytest.raises(RuntimeError):
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
    assert ran == [(signal.SIGTERM, False)]


def test_the_gunicorn_hook_leaves_the_handlers_alone_when_no_poll_can_be_held(worker_signals, monkeypatch):
    """With no slots (a --threads of 8 or fewer on gunicorn's command line) there is nothing to end at a stop: the
    handlers stay the worker's own, and the app holds none."""
    ran, handler = worker_signals
    monkeypatch.setattr(wpaste, 'held_polls', wpaste.held_polls)
    conf = runpy.run_path(os.path.join(ROOT, 'gunicorn.conf.py'))
    conf['post_worker_init'](types.SimpleNamespace(cfg=types.SimpleNamespace(threads=8)))
    assert wpaste.held_polls.slots == 0
    assert [signal.getsignal(sig) for sig in STOP_SIGNALS] == [handler] * 3


# --- under a real gunicorn --------------------------------------------------------------------------------------------
def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class RealGunicorn:
    """A gunicorn started from gunicorn.conf.py (`-c`, with the file's own threads and its `workers = 1`; the example
    unit's `--workers 1 -t 0` are not given here, and a test of the unit only parses them), in a session of its own:
    whatever happens in a test, the session's processes (the master and its worker) can all be killed at its end, by
    the master's pid, which is the session's."""
    def __init__(self, tmp, log):
        self.port = free_port()
        self.base = f'http://127.0.0.1:{self.port}'
        self.log = log
        self.threads = []
        self.proc = subprocess.Popen(
            [sys.executable, '-m', 'gunicorn', '-c', os.path.join(ROOT, 'gunicorn.conf.py'), '--pythonpath', ROOT,
             '-b', f'127.0.0.1:{self.port}', 'app:app'],
            cwd=tmp, env={**os.environ, 'HOME': tmp, 'XDG_RUNTIME_DIR': tmp, 'PYTHONDONTWRITEBYTECODE': '1'},
            stdout=log, stderr=subprocess.STDOUT, start_new_session=True)

    def get(self, path, timeout=40):
        with urllib.request.urlopen(self.base + path, timeout=timeout) as r:
            return r.status, r.read().decode()

    def post(self, path, body=b'message=x'):
        return urllib.request.urlopen(urllib.request.Request(self.base + path, data=body, method='POST'), timeout=10)

    def clock(self):
        return json.loads(self.get('/last-update')[1])['last_update']

    def hold(self, path):
        """GET `path` in a thread of its own: the dict gets the status (an HTTP error's too), json and `at`, the time
        the answer came."""
        answer = {}

        def run():
            try:
                answer['status'], body = self.get(path)
                answer['json'] = json.loads(body)
            except urllib.error.HTTPError as e:
                answer['status'] = e.code
            except Exception as e:                 # noqa: BLE001: shown by the test's assertion
                answer['error'] = repr(e)
            answer['at'] = time.monotonic()

        thread = threading.Thread(target=run, daemon=True)
        self.threads.append(thread)
        thread.start()
        return thread, answer

    def log_text(self):
        self.log.flush()
        self.log.seek(0)
        return self.log.read()

    def worker_pid(self):
        return int(re.findall(r'Booting worker with pid: (\d+)', self.log_text())[-1])

    def kill_session(self):
        """The master and the worker, and nothing else: the session this class started."""
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self.proc.pid, signal.SIGKILL)
        self.proc.wait()
        for thread in self.threads:
            thread.join(5)


@contextlib.contextmanager
def real_gunicorn():
    """A running RealGunicorn, its folder and log made inside the try and everything removed at the end, so a test that
    fails (a stop that waited out the hold, say) leaves no server and no folder behind."""
    tmp = log = server = None
    try:
        tmp = tempfile.mkdtemp(prefix='wpaste-gunicorn-')
        with open(os.path.join(tmp, 'wpaste.config.json'), 'w') as f:
            json.dump({'DEBUG': False}, f)
        log = open(os.path.join(tmp, 'server.log'), 'w+')
        server = RealGunicorn(tmp, log)
        deadline = time.monotonic() + 30           # it starts in about a second
        while True:
            try:
                server.get('/', timeout=5)
                break
            except OSError:
                assert server.proc.poll() is None and time.monotonic() < deadline, 'the server did not start'
                time.sleep(0.1)
        yield server
    finally:
        if server:
            server.kill_session()
        if log:
            log.close()
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def test_under_gunicorn_24_held_polls_leave_the_other_threads_free_and_a_post_ends_them_all():
    """A real gunicorn from gunicorn.conf.py: the page says it holds polls, 24 polls are held and a 25th answers at once
    as a plain one, the 8 threads kept for everything else still answer (the page, the list, a plain poll, a post), and
    the post ends all 24 held polls at once, each with a clock that moved."""
    with real_gunicorn() as server:
        assert 'data-wait="25"' in server.get('/')[1]
        assert 'Held polls: 24 of 32 threads' in server.log_text()
        seen = server.clock()
        polls = [server.hold(f'/last-update?wait={seen}') for _ in range(24)]
        time.sleep(1)
        assert all(thread.is_alive() for thread, _ in polls)
        start = time.monotonic()
        status, body = server.get(f'/last-update?wait={seen}', timeout=10)
        assert status == 200 and json.loads(body) == {'last_update': seen}
        for path in ('/', '/messages', '/last-update'):
            assert server.get(path, timeout=10)[0] == 200
        assert time.monotonic() - start < AT_ONCE
        with server.post('/message') as r:
            assert r.status == 200
        posted = time.monotonic()
        for thread, answer in polls:
            thread.join(5)
            assert not thread.is_alive() and answer['status'] == 200 and answer['json']['last_update'] != seen
            assert answer['at'] - posted < CHANGE_TO_ANSWER_UNDER_GUNICORN


@pytest.mark.parametrize('how, to_worker, sig', [
    ('TERM to the master (systemd, docker stop)', False, signal.SIGTERM),
    ('INT to the master (the master quits its worker)', False, signal.SIGINT),
    ('QUIT to the worker (a quick stop)', True, signal.SIGQUIT),
    ('INT to the worker (Ctrl+C, which the terminal sends to the whole group)', True, signal.SIGINT),
], ids=['term', 'int-master', 'quit-worker', 'int-worker'])
def test_under_gunicorn_a_stop_ends_a_held_poll_at_once(how, to_worker, sig):
    """Each way a worker is stopped, a held poll is answered at once (within AT_ONCE of the signal), with the clock it
    named, and the worker is gone within STOP_TO_GONE, well inside the example unit's TimeoutStopSec=5, after which
    systemd kills it. Measured 2026-12-15 with one poll held, from the signal to the container's end, by a client that
    leaves no connection open (this test's, which closes its own): TERM 0.3 s and INT 0.4 s. With a browser page open on
    the server TERM took 2.2 s, as gunicorn 27.0.1's gthread worker keeps a stopping worker's idle kept-alive
    connections for up to STOP_KEEPALIVE_LINGER (2.0 s); INT or QUIT to the worker alone took 0.16 s. Without the hook's
    chain the same client waited 24 s for INT and for TERM (the hold left); a client that asks again at once on a
    kept-alive connection waited 24 s for INT and 30 s for TERM (the hold, then that next request, which holds the
    graceful stop up to gunicorn's graceful_timeout). INT and QUIT end the worker with SystemExit, so end() must come
    before gunicorn's handler. A signal to the worker alone is replaced by a new worker, which the end of the test
    stops."""
    with real_gunicorn() as server:
        seen = server.clock()
        thread, answer = server.hold(f'/last-update?wait={seen}')
        time.sleep(1)
        assert thread.is_alive()
        worker = server.worker_pid()
        stopped = time.monotonic()
        if to_worker:
            os.kill(worker, sig)
        else:
            server.proc.send_signal(sig)
        thread.join(5)
        assert not thread.is_alive(), how
        assert answer['status'] == 200 and answer['json'] == {'last_update': seen}
        assert answer['at'] - stopped < AT_ONCE, how
        deadline = stopped + STOP_TO_GONE
        while time.monotonic() < deadline:
            try:
                os.kill(worker, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            raise AssertionError(f'{how}: the worker was still there after {STOP_TO_GONE} s')
        if not to_worker:
            server.proc.wait(timeout=5)
            assert time.monotonic() - stopped < 5
