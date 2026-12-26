'''The server makes its boards' index files smaller itself (app.py, compact): each loses the lines of deleted posts at
the server's start and once every INDEX_REWRITE_INTERVAL, however often it is written, and holds the same posts after
it. The registry of boards is never written anew.'''
import os
import shutil
import threading
import time
import types

import pyotp
import pytest
import TSVZ

import app as wpaste
from boards import REGISTRY_HEADER, Boards
from conftest import messages, new_board

HOUR = 3600


def lines(index):
    '''The lines of an index's file, once all that was set is in it.'''
    index.commitAppendToFile()
    with open(index._fileName, 'rb') as f:
        return f.read().splitlines()[1:]


def as_a_restart_reads(index, header):
    '''The rows a new process finds in an index's file, read from a copy: {key: row}.'''
    lines(index)
    copy = f'{index._fileName}.copy{os.path.splitext(index._fileName)[1]}'
    shutil.copyfile(index._fileName, copy)
    opened = TSVZ.TSVZed(copy, header=header, verbose=False)
    rows = {key: list(opened[key]) for key in opened}
    opened.close()
    os.remove(copy)
    return rows


def run_the_loop(monkeypatch, each_round, rounds, step=HOUR):
    '''Runs the sweep's own loop for `rounds` rounds, with `step` seconds from one to the next, and calls
    each_round(round) in between.'''
    class Over(BaseException):
        pass
    now, done = [1000.0], []

    def sleep(seconds):
        done.append(seconds)
        each_round(len(done))
        if len(done) == rounds:
            raise Over
        now[0] += step
    ours = {**vars(time), 'monotonic': lambda: now[0], 'sleep': sleep}
    monkeypatch.setattr(wpaste, 'time', types.SimpleNamespace(**ours))
    with pytest.raises(Over):
        wpaste._sweep_loop()
    monkeypatch.setattr(wpaste, 'time', time)


@pytest.mark.parametrize('interval, compacting', [(20 * HOUR, [1, 21, 41]), (0, []), (1, list(range(1, 46)))])
def test_the_first_sweep_compacts_and_then_one_every_interval(monkeypatch, interval, compacting):
    sweeps = []
    monkeypatch.setattr(wpaste, 'sweep', sweeps.append)
    monkeypatch.setattr(wpaste, 'INDEX_REWRITE_INTERVAL', interval)
    run_the_loop(monkeypatch, lambda n: None, 45)
    assert [n for n, compacts in enumerate(sweeps, 1) if compacts] == compacting


def test_an_index_that_is_written_every_hour_gets_smaller(client, monkeypatch):
    '''Counted from the last write, as TSVZ counted it, the file of a board in daily use was never compacted.'''
    slug, _ = new_board(client)
    states, held = [wpaste.default_board, wpaste.boards.state(slug)], []
    monkeypatch.setattr(wpaste, 'INDEX_REWRITE_INTERVAL', 20 * HOUR)

    def an_hour_of_posts(n):
        for state in states:
            ids = [wpaste.store_paste(state, f'{n} {i}') for i in range(5)]
            for mid in ids[:4]:
                assert wpaste._purge(state, mid)
        held.append([len(lines(state.index)) for state in states])
    run_the_loop(monkeypatch, an_hour_of_posts, 42)
    # Each hour adds 5 posts and 4 deletions, 9 lines; one post stays.
    assert held[19] == [20 * 9] * 2                             # not before its time
    assert held[20] == [20 + 9] * 2 and held[40] == [40 + 9] * 2 and held[41] == [40 + 18] * 2
    for state in states:
        assert len(state.index) == 42 and as_a_restart_reads(state.index, wpaste.mainIndex.header) == dict(state.index)
    assert [m['content'] for m in messages(client, f'/b/{slug}')] == [f'{n} 4' for n in range(42, 0, -1)]


def test_nothing_is_lost_or_doubled_by_what_is_done_meanwhile(client, monkeypatch):
    '''Fifteen compactions of two boards, each beside posts and deletions on them and logins.'''
    slugs = [new_board(client)[0] for _ in range(3)]
    states, registry = [wpaste.default_board, wpaste.boards.state(slugs[0])], wpaste.boards.registry
    kept = {state: [wpaste.store_paste(state, str(i)) for i in range(400)] for state in states}
    logins, errors, turns, threads = {slug: [] for slug in slugs}, [], [], []

    def deletes(state):
        assert wpaste._purge(state, kept[state].pop(0))

    def posts(state):
        kept[state].append(wpaste.store_paste(state, 'new'))

    def logs_in(slugs):
        for slug in slugs:
            logins[slug].append(wpaste.boards.issue_token(slug))

    def worker(work, on, turn):
        try:
            for _ in range(15 * 2):
                # Only a compaction releases a turn: with none coming this ends (30 s: they come in milliseconds).
                assert turn.acquire(timeout=30), 'no compaction came'
                for _ in range(8):
                    work(on)
        except BaseException as e:
            errors.append(e)
    for work, on in [(deletes, state) for state in states] + [(posts, state) for state in states] + [(logs_in, slugs)]:
        turns.append(threading.Semaphore(0))
        threads.append(threading.Thread(target=worker, args=(work, on, turns[-1])))
        threads[-1].start()
    compact, indexes = wpaste.compact, [state.index for state in states]

    def beside_the_others(index):
        if any(index is ours for ours in indexes):
            for turn in turns:
                turn.release()
        compact(index)
    monkeypatch.setattr(wpaste, 'compact', beside_the_others)
    for _ in range(15):
        wpaste.sweep(compacting=True)
    for thread in threads:
        thread.join()
    assert errors == [] and [len(ids) for ids in kept.values()] == [400, 400]
    for state in states:
        assert sorted(state.index) == sorted(kept[state]) == sorted(mid for _, mid, _ in wpaste.live_rows(state))
        assert as_a_restart_reads(state.index, wpaste.mainIndex.header) == dict(state.index)
        deletes(state)
    assert [wpaste.boards._tokens(slug) for slug in slugs] == [logins[slug][-wpaste.MAX_SESSIONS:] for slug in slugs]
    assert as_a_restart_reads(registry, REGISTRY_HEADER) == dict(registry)
    wpaste.sweep(compacting=True)
    for index in indexes:
        assert len(lines(index)) == len(index)          # a line for each row, no other


def test_a_board_reads_the_same_after_a_compaction_and_a_restart(client):
    slug, _ = new_board(client)
    prefix = f'/b/{slug}'
    for text in ('one', 'zwei\nZeilen', '# drei', 'four', '五'):
        assert client.post(f'{prefix}/message', data={'message': text}).status_code == 200
    listed = messages(client, prefix)
    assert client.post(f"{prefix}/delete/{listed.pop(1)['id']}").status_code == 200
    state = wpaste.boards.state(slug)
    assert len(lines(state.index)) == 6
    wpaste.sweep(compacting=True)
    assert len(lines(state.index)) == 4 and messages(client, prefix) == listed
    wpaste.boards._states.pop(slug).index.close()
    assert messages(client, prefix) == listed and wpaste.boards.state(slug) is not state


def test_the_registry_is_never_written_anew(client):
    '''A rewrite goes over a file in place, and a crash in it can lose a line: here a board's secret, for good. The
    registry's file only grows, and a restart reads every board and login from it.'''
    slug, secret = new_board(client, 'read')
    other, _ = new_board(wpaste.app.test_client())
    gone, _ = new_board(wpaste.app.test_client())
    for _ in range(30):
        wpaste.boards.issue_token(slug)
    logged_in = wpaste.app.test_client()
    assert logged_in.post(f'/b/{slug}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200
    assert wpaste.boards.delete(gone)
    registry, tokens = wpaste.boards.registry, wpaste.boards._tokens(slug)
    before, written = dict(registry), lines(registry)
    assert len(written) > len(registry) + 30
    wpaste.sweep(compacting=True)
    assert lines(registry) == written and dict(registry) == before and gone not in registry
    os.makedirs('again')
    registry.commitAppendToFile()
    shutil.copyfile(registry._fileName, 'again/boards.nsv')
    again = Boards(boards_dir='again/boards', registry_file='again/boards.nsv', max_sessions=wpaste.MAX_SESSIONS)
    try:
        assert dict(again.registry) == before and again.list_boards() == wpaste.boards.list_boards()
        assert again._tokens(slug) == tokens and len(tokens) == wpaste.MAX_SESSIONS and again.exists(other)
    finally:
        again.registry.close()
        shutil.rmtree('again')
    assert logged_in.get(f'/b/{slug}/messages').get_json()['authed'] is True


def test_an_index_with_nothing_to_leave_out_is_not_written(client):
    slug, _ = new_board(client)
    state = wpaste.boards.state(slug)
    for text in ('one', 'two', 'three'):
        wpaste.store_paste(state, text)
    wpaste.sweep(compacting=True)                       # what earlier tests deleted
    tables = [wpaste.mainIndex, state.index]
    assert not any(table.dirty for table in tables)
    [table.commitAppendToFile() for table in tables]
    written = [os.stat(table._fileName).st_mtime_ns for table in tables]
    time.sleep(0.02)                                    # past a tick of the file system's clock
    wpaste.sweep(compacting=True)
    assert [os.stat(table._fileName).st_mtime_ns for table in tables] == written


def test_a_board_deleted_meanwhile_is_left_alone_and_a_failure_stops_no_other(client, monkeypatch, capsys):
    slugs = [new_board(client)[0] for _ in range(4)]
    states = [wpaste.boards.state(slug) for slug in slugs]
    for state in states:
        for mid in [wpaste.store_paste(state, text) for text in ('one', 'two')][:1]:
            wpaste._purge(state, mid)
    real = wpaste.remove_old_days

    def deletes(state):                                 # as an owner does it between the purge and the compaction
        if state is states[0]:
            wpaste.boards.delete(slugs[0])
        real(state)
    monkeypatch.setattr(wpaste, 'remove_old_days', deletes)

    def fails(force):
        raise OSError(28, 'No space left on device')
    monkeypatch.setattr(states[1].index, 'rewrite', fails)
    capsys.readouterr()
    wpaste.sweep(compacting=True)
    said = [line for line in capsys.readouterr().out.splitlines() if any(slug in line for slug in slugs)]
    assert said == [f'Sweep of board {slugs[1]} failed: [Errno 28] No space left on device']
    assert not os.path.exists(f'boards/{slugs[0]}')
    assert [len(lines(state.index)) for state in states[1:]] == [3, 1, 1]


class Watched:
    '''A lock that sets `waited` when a thread finds it held.'''
    def __init__(self):
        self.inner, self.waited = threading.Lock(), threading.Event()

    def __enter__(self):
        if not self.inner.acquire(blocking=False):
            self.waited.set()
            self.inner.acquire()

    def __exit__(self, *exc):
        self.inner.release()


def test_a_boards_deletion_waits_for_its_compaction(client, monkeypatch):
    '''Else it closes the index and moves the folder away while the file is being written.'''
    slug, _ = new_board(client)
    state = wpaste.boards.state(slug)
    assert wpaste._purge(state, wpaste.store_paste(state, 'deleted'))
    lock, compact, seen = Watched(), wpaste.compact, []
    monkeypatch.setattr(state, 'rows', lock)
    deletion = threading.Thread(target=wpaste.boards.delete, args=(slug,))

    def deleted_meanwhile(index):
        if index is state.index:
            deletion.start()
            seen.append((lock.waited.wait(10), state.deleted))     # 10 s: it comes to the lock at once
        compact(index)
    monkeypatch.setattr(wpaste, 'compact', deleted_meanwhile)
    wpaste.sweep(compacting=True)
    assert seen == [(True, False)]
    deletion.join(10)
    assert not deletion.is_alive() and state.deleted and not os.path.exists(f'boards/{slug}')


def test_tsvz_is_asked_for_no_rewrites_of_its_own(client):
    '''Its `rewrite_interval` goes away: TSVZ 5.29 warns of it, and a later one ignores it.'''
    slug, _ = new_board(client)
    for table in (wpaste.mainIndex, wpaste.boards.registry, wpaste.boards.state(slug).index):
        assert not getattr(table, 'rewrite_interval', 0)
