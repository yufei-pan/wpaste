'''What one stranger can send must not stop the board or keep its owner out: request bodies take little memory and are
never cut, the threads that wait on clients are bounded, wrong codes lock nobody out, in a browser only the page's own
script writes, a board that is made and never used costs nothing, nothing is left on the disk unseen or dropped from a
board while its file is there, and the server starts only on a config and files it can use.'''
import ctypes
import errno
import glob
import io
import itertools
import json
import math
import os
import random
import re
import runpy
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
import types
import unicodedata
import weakref
from pathlib import Path
from urllib.parse import quote, quote_plus

import pyotp
import pytest
from flask.testing import FlaskClient
from gunicorn.config import Config
from werkzeug.exceptions import NotFound

import app as wpaste
import boards
from conftest import ROOT, code_lines, messages, new_board, upload
from test_held_polls import real_gunicorn

URLENCODED = 'application/x-www-form-urlencoded'
CHUNKED = {'wsgi.input_terminated': True, 'HTTP_TRANSFER_ENCODING': 'chunked', 'CONTENT_LENGTH': ''}


def send(client, path, body, content_type=URLENCODED, chunked=False, **environ):
    '''POST a body as it is, with its length or in chunks (as gunicorn hands both on).'''
    if chunked:
        environ = {**CHUNKED, **environ}
    elif 'CONTENT_LENGTH' not in environ:
        environ['CONTENT_LENGTH'] = str(len(body))
    stream = body if hasattr(body, 'read') else io.BytesIO(body)
    return client.open(path, method='POST', environ_overrides={'wsgi.input': stream, 'CONTENT_TYPE': content_type, **environ})


def multipart(*parts):
    '''(body, content type) of a form; a part is (name, file name or None, bytes), or the bytes of a whole part.'''
    out = b''
    for part in parts:
        if not isinstance(part, bytes):
            name, filename, data = part
            part = (f'Content-Disposition: form-data; name="{name}"' +
                    (f'; filename="{filename}"' if filename is not None else '')).encode() + b'\r\n\r\n' + data
        out += b'--XX\r\n' + part + b'\r\n'
    return out + b'--XX--\r\n', 'multipart/form-data; boundary=XX'


def spool():
    '''A PostForm's temp file, which post_message makes and closes.'''
    return tempfile.SpooledTemporaryFile(max_size=wpaste.SPOOL_MEMORY)


def files_on_disk():
    return sorted(p for p in glob.glob('messages/*/*') + glob.glob('boards/*/*/*') if os.path.isfile(p))


@pytest.fixture(autouse=True)
def no_files_left_over():
    '''Every test here leaves on the disk only what a board shows.'''
    before = set(files_on_disk())
    yield
    states = [wpaste.default_board, *wpaste.boards.loaded_states()]
    shown = {row[2] for state in states for row in list(state.index.values())}
    assert set(files_on_disk()) - before <= shown


# --- threads that wait on a client ------------------------------------------------------------------------------------
class Conns:
    '''Loopback connections: the server's end of each, and its client's.'''
    def __init__(self):
        self.listener = socket.create_server(('127.0.0.1', 0))
        self.clients = {}

    def new(self):
        client = socket.create_connection(self.listener.getsockname())
        server, _ = self.listener.accept()
        self.clients[server] = client
        return server

    def moves(self, server):
        '''The client sends a byte, and the server's end has it.'''
        self.clients[server].sendall(b'x')
        server.recv(1)

    def ended(self, server):
        '''Whether the server's side was shut down: its client reads the end at once.'''
        self.clients[server].settimeout(0.05)
        try:
            return self.clients[server].recv(1) == b''
        except TimeoutError:
            return False

    def close(self):
        for s in [self.listener, *self.clients, *self.clients.values()]:
            s.close()


@pytest.fixture
def conns():
    c = Conns()
    yield c
    c.close()


def test_a_transfer_past_the_slots_ends_the_idlest(conns):
    transfers = wpaste.Transfers(4)
    held = [conns.new() for _ in range(4)]
    for s in held:
        transfers.take(s)
    time.sleep(0.3)
    for s in (held[0], held[1], held[3]):
        conns.moves(s)
    new = conns.new()
    transfers.take(new)
    assert [conns.ended(s) for s in held] == [False, False, True, False] and not conns.ended(new)
    transfers.release(held[2])          # its thread wakes and ends it: gone already
    transfers.take(new)                 # one that holds a slot takes no second
    assert set(transfers._held) == {held[0], held[1], held[3], new}
    transfers.release(held[0])
    transfers.take(conns.new())                             # a free slot ends nobody's
    assert not any(conns.ended(s) for s in (held[1], held[3], new))


def test_the_transfers_with_no_login_go_first_and_then_those_on_the_newest_board(conns):
    '''However still the one on the oldest board is, whatever the others move and however many come.'''
    transfers = wpaste.Transfers(4)
    owner, second, newer, stranger = held = [conns.new() for _ in range(4)]
    for s, made in zip(held, (100, 200, 300, math.inf)):
        transfers.take(s, made)
        time.sleep(0.05)
    conns.moves(stranger)
    transfers.take(conns.new(), 300)
    assert [conns.ended(s) for s in held] == [False, False, False, True]        # no login, though it moved last
    transfers.take(conns.new(), 300)
    assert [conns.ended(s) for s in held[:3]] == [False, False, True]           # the newest board's, its stillest
    for made in [300, math.inf] * 20:                                           # a flood, of either kind
        transfers.take(conns.new(), made)
    assert not conns.ended(owner) and not conns.ended(second)
    transfers.take(conns.new(), 100)                                            # another of the owner's gets in at once
    assert sorted(made for made, _ in transfers._held.values())[:3] == [100, 100, 200]


def test_a_transfer_is_as_old_as_the_board_its_request_is_logged_in_to(client):
    slug, secret = new_board(client, 'public')
    made = float(wpaste.boards.meta(slug)['created'])
    code_of = lambda: {'X-TOTP': pyotp.TOTP(secret).now()}

    def of(path, headers=None, client=client):
        with client.application.test_request_context(path, method='POST', headers=headers):
            if client is not anon:
                with client.session_transaction() as s:
                    wpaste.session.update(s)
            wpaste.resolve(slug if path.startswith('/b/') else None, 'post')
            return wpaste.board_made()
    anon = wpaste.app.test_client()
    assert abs(made - time.time()) < 60
    assert of(f'/b/{slug}/message') == made == of(f'/b/{slug}/message', code_of(), anon)
    assert of(f'/b/{slug}/message', client=anon) == math.inf == of(f'/b/{slug}/message', {'X-TOTP': '1'}, anon)
    assert of('/message') == math.inf                       # the public board has no login
    with wpaste.app.test_request_context('/'):
        assert wpaste.board_made() == math.inf              # nothing has asked who it is
        wpaste.g._authed = {'gone': True, slug: True}       # a board deleted meanwhile
        assert wpaste.board_made() == made
        wpaste.g._authed = {'gone': True}
        assert wpaste.board_made() == math.inf


def board_made_at(client, made, perm=None):
    '''A new board made at `made` (the registry keeps whole seconds, so a test says when); `client` is logged in to it.'''
    slug, secret = new_board(client, perm)
    m = wpaste.boards.meta(slug)
    wpaste.boards._write_row(slug, secret=m['secret'], perm=m['perm'], retention=m['retention'],
                             tokens=wpaste.boards._tokens(slug), created=made, display=m['display'])
    return slug, secret


class Meanwhile(io.BytesIO):
    '''A request's body: as it is first read (the request holds its place then), something happens.'''
    def __init__(self, body, happens):
        super().__init__(body)
        self.happens = happens

    def read(self, size=-1):
        happens, self.happens = self.happens, lambda: None
        happens()
        return super().read(size)


def post_while(client, conns, path, happens, headers=(), data=b'hi'):
    '''Upload `data` to `path`; `happens` (of the socket) runs as the body is read. The answer and the socket.'''
    sock = conns.new()
    body, kind = multipart(('file', 'a.bin', data))
    environ = {'gunicorn.socket': sock, **{'HTTP_' + k.upper().replace('-', '_'): v for k, v in dict(headers).items()}}
    return send(client, path, Meanwhile(body, lambda: happens(sock)), kind, CONTENT_LENGTH=str(len(body)), **environ), sock


def place_of(client, conns, path, headers=()):
    '''Whose an upload to `path` is counted as: the `made` of its place.'''
    seen = []
    r, _ = post_while(client, conns, path, lambda sock: seen.append(wpaste.transfers._held[sock][0]), headers)
    assert r.status_code == 200, r.get_json()
    return seen[0]


def test_a_browser_logged_in_to_an_old_board_keeps_its_places_on_every_board(client, conns, monkeypatch):
    '''On the public board and on a newer board of the owner's, against visitors with no login and against visitors
    logged in to boards made after the owner's first one.'''
    monkeypatch.setattr(wpaste, 'transfers', wpaste.Transfers(3))
    stranger = wpaste.app.test_client()
    board_made_at(client, 100)
    younger = float(wpaste.boards.meta(board_made_at(stranger, 200)[0])['created'])
    newer, _ = board_made_at(client, 400)

    def flood(sock=None):
        for made in [math.inf, younger] * 10:
            wpaste.transfers.take(conns.new(), made)

    for prefix in ('', f'/b/{newer}'):
        data = b'\0' + os.urandom(2 * wpaste.SOCKET_TAKES)
        r, sock = post_while(client, conns, f'{prefix}/message', flood, data=data)
        assert r.status_code == 200 and not conns.ended(sock), prefix
        link, sock = messages(client, prefix)[0]['content'], conns.new()
        r = client.get(link, environ_overrides={'gunicorn.socket': sock})
        assert r.data == data and wpaste.transfers._held[sock][0] == 100.0, prefix
        flood()
        assert not conns.ended(sock), prefix
        wpaste.transfers.release(sock)
    # The flood does end what nothing spares: an upload with no login, and the owner's against boards older than theirs.
    for who in (wpaste.app.test_client(), client):
        if who is client:
            younger = 50.0
        r, sock = post_while(who, conns, '/message', flood)
        assert conns.ended(sock)
        wpaste.transfers.release(sock)


def test_a_transfer_is_of_the_oldest_board_of_every_login_that_holds(client, conns, monkeypatch):
    monkeypatch.setattr(wpaste, 'transfers', wpaste.Transfers(3))
    monkeypatch.setattr(wpaste.boards, 'max_sessions', 2)
    old, secret = board_made_at(client, 100, 'public')
    newer, _ = board_made_at(client, 400, 'public')
    anon = wpaste.app.test_client()
    code = lambda: {'X-TOTP': pyotp.TOTP(secret).now()}
    for path in ('/message', f'/b/{newer}/message', f'/b/{old}/message'):
        assert place_of(client, conns, path) == 100.0, path
        assert place_of(anon, conns, path) == math.inf, path
    # A code counts on its own board only, and beside a cookie's logins the older of the two counts.
    assert place_of(anon, conns, f'/b/{old}/message', code()) == 100.0
    assert place_of(anon, conns, '/message', code()) == math.inf
    assert place_of(anon, conns, f'/b/{newer}/message', code()) == math.inf      # the code is not that board's
    only_newer = wpaste.app.test_client()
    only_newer.set_cookie('session', client.get_cookie('session').value)
    assert only_newer.post(f'/b/{old}/logout').status_code == 200
    assert place_of(only_newer, conns, '/message') == 400.0                     # logged out of the old one
    assert place_of(only_newer, conns, f'/b/{old}/message', code()) == 100.0
    # A login that was revoked, or pushed out by newer logins, counts no more, whatever cookie still holds its token.
    assert place_of(client, conns, '/message') == 400.0
    third, _ = board_made_at(client, 300)
    for _ in range(2):
        wpaste.boards.issue_token(newer)
    assert place_of(client, conns, '/message') == 300.0
    # A board deleted since, a cookie that isn't ours, and no cookie at all.
    stale = client.get_cookie('session').value
    wpaste.boards.delete(third)
    assert place_of(client, conns, '/message') == math.inf
    # The last: a cookie with a login that holds, its signature changed.
    held = wpaste.app.test_client()
    board_made_at(held, 500)
    signed = held.get_cookie('session').value
    for forged in ('not-a-cookie', stale, signed[:-3] + ('abc' if signed[-3:] != 'abc' else 'xyz')):
        liar = wpaste.app.test_client()
        liar.set_cookie('session', forged)
        assert place_of(liar, conns, '/message') == math.inf, forged


@pytest.mark.parametrize('logged_in', [False, True])
def test_the_look_at_the_logins_changes_no_answer(client, conns, monkeypatch, logged_in):
    '''No answer gains a `Vary: Cookie` or sends a cookie by it: a static file, a public file, a list and a poll, each
    with and without a cookie.'''
    transfers = wpaste.Transfers(8)
    monkeypatch.setattr(wpaste, 'transfers', transfers)
    upload(client, 'file', b'\0' * (2 * wpaste.SOCKET_TAKES), 'long.bin')
    for _ in range(2):
        assert client.post('/message', data={'message': 'x' * 40_000}).status_code == 200
    link = next(m['content'] for m in messages(client) if m['type'] == 'file')
    owner = wpaste.app.test_client()
    if logged_in:
        board_made_at(owner, 100)
    for path, counted in (('/static/js/vendor/markdown-it.min.js', True), (link, True), ('/messages', True),
                          ('/last-update', False)):
        sock = conns.new()
        r = owner.get(path, environ_overrides={'gunicorn.socket': sock})
        assert r.status_code == 200 and (sock in transfers._held) == counted, path
        if counted:
            assert transfers._held[sock][0] == (100.0 if logged_in else math.inf), path
            assert r.content_length > wpaste.SOCKET_TAKES, path
        assert r.headers.getlist('Set-Cookie') == [] and 'cookie' not in r.headers.get('Vary', '').lower(), path
        r.close()
        transfers.release(sock)


def test_a_transfer_is_idle_since_it_began_at_the_earliest(conns):
    '''A connection kept alive for a while before its request is not idle for that time.'''
    transfers, old, young = wpaste.Transfers(2), conns.new(), conns.new()
    time.sleep(0.3)
    transfers.take(old)
    assert transfers._idle(old) < 0.2
    time.sleep(0.3)
    transfers.take(young)
    assert transfers._idle(old) >= 0.3 > 0.2 > transfers._idle(young)
    conns.moves(old)
    assert transfers._idle(old) < 0.2           # received
    time.sleep(0.3)
    old.sendall(b'x')
    assert transfers._idle(old) < 0.2           # sent


def test_a_transfer_over_no_tcp_connection_is_idle_since_it_began():
    transfers, (a, b) = wpaste.Transfers(2), socket.socketpair()
    with a, b:
        transfers.take(a)
        time.sleep(0.1)
        assert transfers._idle(a) >= 0.1


def test_without_a_hook_no_transfer_is_counted(conns):
    transfers, counted = wpaste.Transfers(0), wpaste.Transfers(3)
    transfers.take(conns.new())
    counted.take(None)
    assert transfers._held == counted._held == {}


def sent(closes=False):
    '''gunicorn's Response, as its hook gets it.'''
    return types.SimpleNamespace(headers_sent=True, should_close=lambda: closes)


def test_a_long_answer_holds_a_transfer_until_gunicorns_hook_ends_it(client, conns, monkeypatch):
    transfers, sock = wpaste.Transfers(4), conns.new()
    monkeypatch.setattr(wpaste, 'transfers', transfers)
    conf = runpy.run_path(os.path.join(ROOT, 'gunicorn.conf.py'))
    upload(client, 'file', b'x' * wpaste.SOCKET_TAKES, 'fits.bin')
    upload(client, 'file', b'x' * (wpaste.SOCKET_TAKES + 1), 'long.bin')
    links = {m['filename']: m['content'] for m in messages(client)}
    environ = {'gunicorn.socket': sock}
    tag = client.get(links['long.bin']).headers['ETag']
    # The answer to a HEAD, and a 304, name the file's length and send none of it.
    for method, path, headers, held in (
            ('GET', links['fits.bin'], {}, []), ('GET', '/last-update', {}, []), ('HEAD', links['long.bin'], {}, []),
            ('GET', links['long.bin'], {'If-None-Match': tag}, []), ('GET', links['long.bin'], {}, [sock])):
        r = client.open(path, method=method, headers=headers, environ_overrides=environ)
        assert r.status_code == (304 if headers else 200) and list(transfers._held) == held, (method, path)
        conf['post_request'](None, None, r.request.environ, sent())
        assert transfers._held == {} and not conns.ended(sock)
    conf['post_request'](None, None, {}, None)          # a request that failed before it had an environ
    slug, _ = new_board(client)                         # and it is one of the board it is logged in to
    upload(client, 'file', b'x' * (wpaste.SOCKET_TAKES + 1), 'long.bin', f'/b/{slug}')
    client.get(messages(client, f'/b/{slug}')[0]['content'], environ_overrides=environ)
    assert transfers._held[sock][0] == float(wpaste.boards.meta(slug)['created'])


class Body(io.BytesIO):
    '''A request's body as gunicorn hands it on, and what is counted at each read of it.'''
    def __init__(self, data, transfers, ends=None):
        super().__init__(data)
        self.transfers, self.ends, self.seen = transfers, ends, []

    def read(self, size=-1):
        self.seen.append({s: made for s, (made, _) in self.transfers._held.items()})
        data = super().read(size)
        if not data and self.ends:
            raise self.ends
        return data


@pytest.mark.parametrize('named', [{'CONTENT_LENGTH': '9'}, {'HTTP_TRANSFER_ENCODING': 'chunked'}])
def test_what_is_left_of_a_body_is_read_as_a_transfer_once_the_answer_is_sent(conns, monkeypatch, named):
    transfers, sock = wpaste.Transfers(4), conns.new()
    monkeypatch.setattr(wpaste, 'transfers', transfers)
    environ = lambda body: {'gunicorn.socket': sock, 'wsgi.input': body, **named}
    ended = Body(b'x' * 200_000, transfers)
    wpaste.finish_request(environ(ended), sent())
    assert ended.seen == [{sock: math.inf}] * 5 and ended.tell() == 200_000     # a piece at a time, and the end
    assert transfers._held == {} and not conns.ended(sock)                      # the connection goes on
    for body in (Body(b'', transfers), Body(b'x', transfers)):                  # none is left of it
        wpaste.finish_request({**environ(body), 'wpaste.body_read': True}, sent())
        assert body.seen == []
    rests = Body(b'x', transfers, TimeoutError())
    wpaste.finish_request(environ(rests), sent())
    assert conns.ended(sock) and transfers._held == {}
    sock.close()                                                                # one that is gone already
    wpaste.finish_request(environ(rests), sent())
    assert transfers._held == {}


def test_a_request_with_no_body_is_finished_at_once(conns, monkeypatch):
    transfers = wpaste.Transfers(4)
    monkeypatch.setattr(wpaste, 'transfers', transfers)
    for named in ({}, {'CONTENT_LENGTH': '0'}, {'CONTENT_LENGTH': ''}):
        body = Body(b'', transfers)
        wpaste.finish_request({'gunicorn.socket': conns.new(), 'wsgi.input': body, **named}, sent())
        assert body.seen == []


def test_an_answer_that_ends_its_connection_waits_for_its_client_in_its_own_thread(conns, monkeypatch):
    transfers = wpaste.Transfers(4)
    monkeypatch.setattr(wpaste, 'transfers', transfers)
    for closes_first in (True, False):
        sock = conns.new()
        client = conns.clients[sock]
        client.settimeout(5)
        thread = threading.Thread(target=wpaste.finish_request, args=({'gunicorn.socket': sock}, sent(closes=True)))
        thread.start()
        assert client.recv(1) == b''                    # the client is told: nothing more comes
        assert list(transfers._held) == [sock]
        start = time.monotonic()                        # before the send: a stall after it must not fail the test
        client.sendall(b'what is left of a body')       # is read past
        if closes_first:
            client.shutdown(socket.SHUT_WR)
        thread.join(5)
        assert not thread.is_alive() and transfers._held == {} and sock.recv(1) == b''
        assert (time.monotonic() - start < wpaste.CLIENT_RESTS * 0.9) is closes_first
    never_sent = types.SimpleNamespace(headers_sent=False)      # the app failed: gunicorn is about to say so
    sock = conns.new()
    wpaste.finish_request({'gunicorn.socket': sock}, never_sent)
    assert not conns.ended(sock)


def test_an_answer_of_unknown_length_holds_a_transfer(client, conns, plugin_dir, monkeypatch):
    '''A plugin's own stream: nothing says how long it is.'''
    plugin_dir.write('t', """
        import flask
        def page(post, ctx):
            return flask.Response((b'x' for _ in range(3)), direct_passthrough=True)
    """)
    client.post('/message', data={'message': 'hi'})
    transfers, sock = wpaste.Transfers(4), conns.new()
    monkeypatch.setattr(wpaste, 'transfers', transfers)
    r = client.get(f"/p/t/{messages(client)[0]['id']}", environ_overrides={'gunicorn.socket': sock})
    assert r.status_code == 200 and list(transfers._held) == [sock]


def test_the_long_answer_is_judged_as_it_goes_out(client, conns, monkeypatch):
    '''After the gzip: a page of 100 KB that goes out as 20 needs no transfer.'''
    transfers = wpaste.Transfers(4)
    monkeypatch.setattr(wpaste, 'transfers', transfers)
    client.post('/message', data={'message': 'y' * 60_000})
    client.post('/message', data={'message': 'y' * 60_000})
    environ = {'gunicorn.socket': conns.new()}
    client.get('/', headers={'User-Agent': 'curl/8', 'Accept-Encoding': 'gzip'}, environ_overrides=environ)
    assert transfers._held == {}
    client.get('/', headers={'User-Agent': 'curl/8'}, environ_overrides=environ)
    assert len(transfers._held) == 1


@pytest.mark.parametrize('threads, polls, transfers', [(256, 24, 224), (128, 24, 96), (32, 4, 20), (31, 0, 0), (1, 0, 0)])
def test_the_threads_are_split(monkeypatch, capsys, threads, polls, transfers):
    monkeypatch.setattr(wpaste, 'transfers', wpaste.transfers)
    assert wpaste.serve_threads(threads) == polls == wpaste.held_polls.slots
    assert wpaste.transfers.slots == transfers
    assert capsys.readouterr().out == (
        f'Held polls: {polls} of {threads} threads ({transfers} for uploads and downloads, 8 kept for every other request)\n'
        if polls else f'Held polls: none, and slow uploads can hold every thread ({threads} threads; it takes 32 for both, '
        "and a --threads on gunicorn's command line or in GUNICORN_CMD_ARGS wins over gunicorn.conf.py)\n")


def test_the_hook_starts_the_background_threads_with_the_server(monkeypatch):
    '''Not with the first request: on a server that nobody asks anything, posts expire all the same.'''
    started = []
    monkeypatch.setattr(wpaste, 'start_background', lambda: started.append(1))
    monkeypatch.setattr(wpaste, 'held_polls', wpaste.held_polls)
    conf = runpy.run_path(os.path.join(ROOT, 'gunicorn.conf.py'))
    conf['post_worker_init'](types.SimpleNamespace(cfg=types.SimpleNamespace(threads=8)))
    assert started == [1]


def test_a_new_worker_holds_the_c_library_to_two_arenas(monkeypatch):
    '''gunicorn runs post_fork before the worker loads the app: memory that a long answer took comes back.'''
    conf, calls = runpy.run_path(os.path.join(ROOT, 'gunicorn.conf.py')), []
    library = types.SimpleNamespace(mallopt=lambda *args: calls.append(args))
    monkeypatch.setattr(ctypes, 'CDLL', lambda name: calls.append(name) or library)
    Config().set('post_fork', conf['post_fork'])            # gunicorn takes it under that name
    conf['post_fork'](None, None)
    assert calls == [None, (-8, 2)]                         # the program's own library; M_ARENA_MAX
    monkeypatch.setattr(ctypes, 'CDLL', lambda name: types.SimpleNamespace())
    conf['post_fork'](None, None)                           # a C library with no mallopt: nothing happens


@pytest.fixture
def server():
    with real_gunicorn(open_files=1024) as s:
        yield s


def test_the_workers_limit_on_open_files_is_raised(server):
    children = open(f'/proc/{server.proc.pid}/task/{server.proc.pid}/children').read().split()
    [line] = [line for line in open(f'/proc/{children[0]}/limits') if line.startswith('Max open files')]
    soft, hard = map(int, line.split()[3:5])
    assert soft == hard > 1024


@pytest.mark.parametrize('address, network', [
    ('203.0.113.7', '203.0.113.7'), ('2001:db8:1:2:3:4:5:6', '2001:db8:1:2::/64'), ('2001:db8:1:2::', '2001:db8:1:2::/64'),
    ('::ffff:203.0.113.7', '203.0.113.7'), ('unknown', 'unknown'), ('', '')])
def test_client_network(address, network):
    assert boards.client_network(address) == network


def test_the_lookups_count_an_ipv6_visitor_by_network(client):
    ask = lambda address: client.get('/b/some-board/access', environ_overrides={'REMOTE_ADDR': address}).status_code
    assert [ask(f'2001:db8::{i:x}') for i in range(31)] == [200] * 30 + [429]
    assert ask('2001:db8:0:1::1') == 200


# --- request bodies, and what is stored of them -----------------------------------------------------------------------
@pytest.mark.parametrize('chunked', [False, True])
def test_a_route_without_uploads_reads_a_small_body_only(client, plugin_dir, chunked):
    plugin_dir.write('t', """
        import flask
        def action(post, ctx):
            return {'got': len(flask.request.form.get('value', ''))}
    """)
    slug, secret = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'hi'})
    mid = messages(client, f'/b/{slug}')[0]['id']
    most = wpaste.SMALL_BODY_MAX
    for path, field in ((f'/b/{slug}x/setup', 'secret'), (f'/b/{slug}/login', 'code'), (f'/b/{slug}/settings', 'perm'),
                        (f'/b/{slug}/p/t/{mid}', 'value')):
        start = f'{field}='.encode()
        fits = send(client, path, start + b'x' * (most - len(start)), chunked=chunked)
        assert fits.status_code != 413, path
        if field == 'value':
            assert fits.get_json() == {'got': most - len(start)}
        assert send(client, path, start + b'x' * (most + 1 - len(start)), chunked=chunked).status_code == 413, path
        assert send(client, path, *multipart(('x', 'f', b'x' * most)), chunked=chunked).status_code == 413, path


def test_a_body_whose_length_is_over_the_bound_is_refused_unread(client):
    class Unread(io.RawIOBase):
        def read(self, size=-1):
            raise AssertionError('the body was read')
    slug, _ = new_board(client)
    assert send(client, f'/b/{slug}/login', Unread(), CONTENT_LENGTH=str(wpaste.SMALL_BODY_MAX + 1)).status_code == 413
    assert send(client, '/message', Unread(), CONTENT_LENGTH=str(wpaste.PASTE_MAX + 1)).status_code == 413


@pytest.mark.parametrize('path', ['login', 'message'])
@pytest.mark.parametrize('kind', ['short', 'broken'])
def test_a_body_cut_on_the_way_is_refused_not_stored(client, path, kind):
    '''One shorter than its Content-Length, and one whose reading fails (gunicorn: chunks that end too soon, a
    connection that broke).'''
    class Breaks(io.BytesIO):
        def read(self, size=-1):
            data = super().read(size)
            if not data:
                raise ValueError('NoMoreData')
            return data
    slug, _ = new_board(client)
    for body, content_type in ((b'message=half a sen', URLENCODED),
                               (multipart(('message', None, b'half a sentence'))[0][:-20], multipart()[1])):
        if kind == 'short':
            r = send(client, f'/b/{slug}/{path}', body, content_type, CONTENT_LENGTH=str(len(body) + 9))
        else:
            r = send(client, f'/b/{slug}/{path}', Breaks(body), content_type, chunked=True)
        assert r.status_code == 400
    assert messages(client, f'/b/{slug}') == []


def test_a_body_of_unknown_length_that_the_server_does_not_end_is_read_as_empty(client):
    asked = []

    class Endless(io.RawIOBase):
        def read(self, size=-1):
            asked.append(size)
            return b''
    r = client.open('/message', method='POST', environ_overrides={
        'wsgi.input': Endless(), 'CONTENT_TYPE': URLENCODED, 'HTTP_TRANSFER_ENCODING': 'chunked'})
    assert r.status_code == 400 and asked == []


def test_an_urlencoded_paste_is_read_as_a_form_whatever_piece_an_escape_falls_in(client, monkeypatch):
    monkeypatch.setattr(wpaste, 'BODY_PIECE', 5)
    rnd = random.Random(1)
    escape_all = lambda s: ''.join(f'%{b:02x}' for b in s.encode())
    for _ in range(300):
        text = 'x' + ''.join(rnd.choice('ab +%&=\u00e9\u4e2d0A') for _ in range(rnd.randrange(20)))
        encode = rnd.choice([quote_plus, quote, escape_all])
        pairs = [('a', '1'), ('messages', 'no'), ('message', text), ('message', 'a second one')]
        body = '&'.join(f'{encode(k)}={encode(v)}' for k, v in pairs) + rnd.choice(['', '&', '&message', '&=&'])
        with wpaste.app.test_request_context('/message', method='POST', environ_overrides={
                'wsgi.input': io.BytesIO(body.encode()), 'CONTENT_TYPE': URLENCODED, 'CONTENT_LENGTH': str(len(body))}):
            assert wpaste.PostForm(spool()).message == text, body
    assert send(client, '/message', b'message&other=x&' + b'n' * 300 + b'=y').status_code == 400      # no paste in it


def test_a_long_paste_is_stored_whole_and_a_blank_one_not(client):
    text = ('line \u4e2d\n' * 30_000).encode()
    for body, content_type in ((b'message=' + quote_plus(text).encode(), URLENCODED),
                               multipart(('message', None, text), ('message', None, b'another'))):
        assert send(client, '/message', body, content_type, chunked=True).status_code == 200
        [m] = messages(client)
        assert (m['type'], m['filename']) == ('file', f"{m['id']}.txt") and client.get(m['content']).data == text
        client.post('/delete_all')
        blank = b' \n' * wpaste.TEXT_POST_MAX
        body = b'message=' + blank if content_type == URLENCODED else multipart(('message', None, blank))[0]
        assert send(client, '/message', body, content_type).status_code == 400


def test_a_paste_over_its_bound_is_refused_whatever_its_framing(client, monkeypatch):
    monkeypatch.setattr(wpaste, 'PASTE_MAX', 300_000)
    for chunked in (False, True):
        assert send(client, '/message', b'message=' + b'x' * 300_000, chunked=chunked).status_code == 413
        assert send(client, '/message', *multipart(('message', None, b'x' * 300_001)), chunked=chunked).status_code == 413
        assert send(client, '/message', *multipart(('message', None, b'x' * 300_000)), chunked=chunked).status_code == 200
    # the bound is the paste's, not a file's
    assert send(client, '/message', *multipart(('file', 'big.bin', b'x' * 300_001))).status_code == 200


@pytest.mark.parametrize('kind', ['urlencoded', 'multipart'])
@pytest.mark.parametrize('step', [1, 3, 64 * 1024])
def test_a_paste_keeps_the_line_ends_that_were_typed(client, monkeypatch, kind, step):
    '''A browser sends CR LF for every line end of a form's field.'''
    typed = 'one\ntwo\n\nthree\rfour \u4e2d\n'
    sent = typed.replace('\n', '\r\n')
    body, content_type = ((f'message={quote_plus(sent)}'.encode(), URLENCODED) if kind == 'urlencoded' else
                          multipart(('message', None, sent.encode())))
    monkeypatch.setattr(wpaste, 'BODY_PIECE', step)
    monkeypatch.setattr(wpaste, 'PART_HEADERS_MAX', 64 * 1024)
    browser = {'HTTP_ORIGIN': 'https://b.example'}
    assert send(client, '/message', body, content_type, **browser).status_code == 200
    assert client.get(f"/text/{messages(client)[0]['id']}").data == typed.encode()
    # curl and the wpaste command send no Origin, and what they send is what they mean.
    assert send(client, '/message', body, content_type).status_code == 200
    assert client.get(f"/text/{messages(client)[0]['id']}").data == sent.encode()
    # Measured without the CRs: 64 KiB of short lines is still a text.
    monkeypatch.undo()
    lines = b'a\r\n' * (wpaste.TEXT_POST_MAX // 2)
    assert send(client, '/message', *multipart(('message', None, lines)), **browser).status_code == 200
    assert messages(client)[0]['type'] == 'text'
    # A file is stored as it was sent, whatever its field.
    assert send(client, '/message', *multipart(('text', 'dos.txt', b'a\r\nb')), **browser).status_code == 200
    assert client.get(f"/text/{messages(client)[0]['id']}").data == b'a\r\nb'
    assert send(client, '/message', b'message=ends+in%0D', **browser).status_code == 200
    assert client.get(f"/text/{messages(client)[0]['id']}").data == b'ends in\r'


def test_an_upload_over_the_servers_bound_is_refused(client, monkeypatch):
    monkeypatch.setattr(wpaste, 'MAX_CONTENT_LENGTH', 200_000)
    for chunked in (False, True):
        assert send(client, '/message', *multipart(('file', 'big.bin', b'x' * 200_000)), chunked=chunked).status_code == 413
    assert messages(client) == []


def memory_of(work):
    tracemalloc.start()
    try:
        r = work()
        return r, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


MIB = 1024 * 1024
HEADERS = b'Content-Disposition: form-data; name="file"; filename="a"\r\n'


@pytest.mark.parametrize('name, body, content_type, status', [
    ('one long text', b'message=' + b'x' * 20 * MIB, URLENCODED, 200),
    ('many short names', b'a&' * 10 * MIB, URLENCODED, 413),
    ('one long name', b'n' * 20 * MIB, URLENCODED, 400),
    ('one long other value', b'a=' + b'x' * 20 * MIB, URLENCODED, 400),
    ('one long text part', *multipart(('message', None, b'x' * 20 * MIB)), 200),
    ('many files that a spool each would hold', *multipart(*[('file', 'a', b'x' * 100_000)] * 200), 200),
    ('long file names', *multipart(*[('file', 'n' * 9_000, b'x')] * 600), 200),     # 5.4 MB of names, over the bound
    ('one part with many header lines', *multipart(HEADERS + b'A:\r\n' * 4 * MIB + b'\r\nx'), 413),
    ('a part that is never named', b'x' * 20 * MIB, multipart()[1], 413),
    ('bytes past the end', multipart(('file', 'a', b'x'))[0] + b'x' * 20 * MIB, multipart()[1], 413),
])
def test_no_form_takes_more_than_a_few_megabytes_of_memory(client, name, body, content_type, status):
    '''Only the reading of the form is measured, which is what a stranger may repeat.'''
    def read():
        with wpaste.app.test_request_context('/message', method='POST', environ_overrides={
                'wsgi.input': io.BytesIO(body), 'CONTENT_TYPE': content_type, **CHUNKED}):
            try:
                form = wpaste.PostForm(spool())
            except wpaste.RequestEntityTooLarge:
                return 413
            return 200 if form.message or len(form.files) else 400
    got, peak = memory_of(read)
    assert got == status and peak < 4 * MIB, f'{name}: {got}, {peak / MIB:.1f} MiB'


def test_a_form_of_many_files_is_one_temp_file(client, monkeypatch):
    '''A thousand small files in one post, and the page's own fields beside them; past FORM_PARTS_MAX it is a 413.'''
    made, real = [], tempfile.SpooledTemporaryFile
    monkeypatch.setattr(wpaste.tempfile, 'SpooledTemporaryFile', lambda **k: made.append(k['dir']) or real(**k))
    names = [f'{i:04}.bin' for i in range(1000)]
    body, content_type = multipart(('image', '', b''), *[('file', n, n.encode() * 100) for n in names], ('message', None, b''))
    assert send(client, '/message', body, content_type).status_code == 200 and made == [wpaste.BASE_DIR]
    listed = messages(client)
    assert sorted(m['filename'] for m in listed) == names
    for m in listed[::97]:
        assert client.get(m['content']).data == m['filename'].encode() * 100
    client.post('/delete_all')
    most = wpaste.FORM_PARTS_MAX
    assert send(client, '/message', *multipart(*[('file', 'a', b'x')] * (most + 1))).status_code == 413
    assert send(client, '/message', b'a=1&' * (most - 1) + b'message=hi').status_code == 200
    assert send(client, '/message', b'a=1&' * most + b'message=hi').status_code == 413


def test_a_file_is_the_bytes_that_were_sent_wherever_a_piece_of_the_form_ends(monkeypatch):
    '''Every cut of a form in two, and pieces of every small size. Werkzeug's decoder gives the last file a CR too many
    when a piece ends between the form's two last dashes.'''
    files = [('file', 'a', b'one\r\n--X\r'), ('file', 'b', b''), ('file', 'c', b'-\r\n--')]
    body, content_type = multipart(('message', None, b'typed\r\n'), *files)

    class Cut(io.BytesIO):
        def read(self, size=-1):
            return super().read(cut if self.tell() == 0 and cut else size)

    monkeypatch.setattr(wpaste, 'PART_HEADERS_MAX', 4096)
    for step, cut in [(64 * 1024, cut) for cut in range(1, len(body))] + [(step, 0) for step in range(1, 40)]:
        monkeypatch.setattr(wpaste, 'BODY_PIECE', step)
        with wpaste.app.test_request_context('/message', method='POST', environ_overrides={
                'wsgi.input': Cut(body), 'CONTENT_TYPE': content_type, 'CONTENT_LENGTH': str(len(body)),
                'HTTP_ORIGIN': 'https://b.example'}):
            form = wpaste.PostForm(spool())
            assert form.message == 'typed\n', (step, cut)
            assert [(k, f.filename, f.stream.read()) for k, f in form.files.items(multi=True)] == files, (step, cut)


def test_a_named_boards_form_goes_to_the_disk_of_the_boards(client, monkeypatch):
    made, real = [], tempfile.SpooledTemporaryFile
    monkeypatch.setattr(wpaste.tempfile, 'SpooledTemporaryFile', lambda **k: made.append(k['dir']) or real(**k))
    slug, _ = new_board(client)
    before = sorted(os.listdir('boards'))
    assert upload(client, 'file', b'x' * wpaste.SPOOL_MEMORY * 2, 'big.bin', f'/b/{slug}').status_code == 200
    assert made == ['boards/'] and set(os.listdir('boards')) - set(before) <= {slug}


def test_a_form_that_breaks_off_or_is_none_stores_nothing(client, monkeypatch):
    '''Whatever came whole before the break.'''
    monkeypatch.setattr(wpaste, 'BODY_PIECE', 64)               # the first file is whole before the form breaks off
    whole, content_type = multipart(('file', 'a.bin', b'1'), ('file', 'b.bin', b'2'))
    assert send(client, '/message', whole, content_type.split(';')[0]).status_code == 400          # no boundary named
    # between the last two dashes, before them, after a file's data, in a part's headers
    for cut in (whole[:-3], whole[:-4], whole[:-10], whole[:-12]):
        assert send(client, '/message', cut, content_type, chunked=True).status_code == 400
    bad = b'Content-Disposition: form-data; name="file"; filename="\xff"\r\n\r\n2'
    assert send(client, '/message', *multipart(('file', 'a.bin', b'1'), bad)).status_code == 400
    assert send(client, '/message', b'message=hi', 'text/plain').status_code == 400
    assert messages(client) == []


@pytest.mark.parametrize('end, status', [('stored', 200), ('cut', 400), ('too large', 413), ('closed to its sender', 401)])
def test_a_form_leaves_no_temp_file_open_however_it_ends(client, monkeypatch, end, status):
    '''An open one holds its disk space until Python's cycle collector comes by: an error's traceback keeps it.'''
    slug, _ = new_board(client, 'public')
    made, real = [], tempfile.SpooledTemporaryFile
    monkeypatch.setattr(wpaste.tempfile, 'SpooledTemporaryFile', lambda **k: made.append(real(**k)) or made[-1])
    body, content_type = multipart(('file', 'a.bin', b'x' * 2 * wpaste.SPOOL_MEMORY))
    length = {}
    if end == 'cut':
        length, body = {'CONTENT_LENGTH': str(len(body))}, body[:-100]
    elif end == 'too large':
        monkeypatch.setattr(wpaste, 'FORM_PARTS_MAX', 0)
    elif end == 'closed to its sender':
        pieces = wpaste.body_pieces

        def slow(limit):
            yield from pieces(limit)
            wpaste.boards.set_perm(slug, 'read')
        monkeypatch.setattr(wpaste, 'body_pieces', slow)
    r = send(wpaste.app.test_client(), f'/b/{slug}/message', body, content_type, **length)
    assert r.status_code == status and [f.closed for f in made] == [True]


def test_a_body_is_never_asked_for_past_its_end(client):
    '''A server that hands on the bare connection (flask run) would wait there for ever.'''
    body, asked = b'message=hi', []

    class Connection(io.BytesIO):
        def read(self, size=-1):
            asked.append(self.tell() + size)
            return super().read(size)
    assert send(client, '/message', Connection(body), CONTENT_LENGTH=str(len(body))).status_code == 200
    assert asked and max(asked) == len(body)


def test_a_part_is_read_a_piece_at_a_time():
    spool = io.BytesIO(b'before' + b'the part' + b'after')
    part = wpaste.FormPart(spool, 6, 8)
    assert [part.read(3), part.read(0), part.read(100), part.read(1)] == [b'the', b'', b' part', b'']
    part.seek(4)
    assert part.read() == b'part'


def test_a_part_that_is_not_the_boards_is_read_past(client):
    body = multipart(('other', 'a.bin', b'1'), ('text', None, b'2'), ('message', 'paste.txt', b'3'), ('file', 'b.bin', b'4'))
    assert send(client, '/message', *body).status_code == 200
    [m] = messages(client)
    assert m['filename'] == 'b.bin' and client.get(m['content']).data == b'4'
    with wpaste.app.test_request_context('/message', method='POST', data=body[0], content_type=body[1]):
        form = wpaste.PostForm(spool())
        assert list(form.files) == ['file'] and form._spool.tell() == 1         # and takes no room


def test_reading_a_body_holds_a_transfer_until_the_body_ends(client, conns, monkeypatch):
    transfers, sock = wpaste.Transfers(4), conns.new()
    monkeypatch.setattr(wpaste, 'transfers', transfers)
    environs, app = [], wpaste.app.wsgi_app             # as the server made it: the test client hands on a copy
    monkeypatch.setattr(wpaste.app, 'wsgi_app', lambda environ, start: environs.append(environ) or app(environ, start))
    real, during_the_save = wpaste.store_post, []
    monkeypatch.setattr(wpaste, 'store_post', lambda *a: during_the_save.append(dict(transfers._held)) or real(*a))
    slug, _ = new_board(client)
    made = float(wpaste.boards.meta(slug)['created'])
    # On the public board too, the login of the cookie counts.
    for who, path, counted_as in ((wpaste.app.test_client(), '', math.inf), (client, '', made),
                                  (client, f'/b/{slug}', made)):
        body = Body(b'message=hi', transfers)
        r = send(who, f'{path}/message', body, CONTENT_LENGTH='10', **{'gunicorn.socket': sock})
        assert r.status_code == 200 and body.seen == [{sock: counted_as}] and during_the_save.pop() == {}
        wpaste.finish_request(environs[-1], sent())
        assert len(body.seen) == 1                      # it was read whole: nothing is left to wait for
    for path, body, length, status in ((f'/b/{slug}/login', b'code=1', 99, 400), ('/message', b'message=x', 10 ** 9, 413),
                                       (f'/b/{slug}x/message', b'message=x', 99, 404)):
        body = Body(body, transfers)
        r = send(client, path, body, CONTENT_LENGTH=str(length), **{'gunicorn.socket': sock})
        assert r.status_code == status and transfers._held == {}
        read = len(body.seen)
        wpaste.finish_request(environs[-1], sent())
        assert len(body.seen) > read and transfers._held == {}      # what is left of it is waited for once it is answered


def raw(server, data):
    s = socket.create_connection(('127.0.0.1', server.port))
    s.sendall(data)
    return s


def answer(s, sends=True):
    '''One whole answer off a connection: (status, head, body). `sends`: whether a body comes after the head.'''
    s.settimeout(20)
    got = b''
    while b'\r\n\r\n' not in got:
        got += s.recv(1 << 16) or pytest.fail(f'the connection ended before its answer: {got[:200]}')
    head, _, body = got.partition(b'\r\n\r\n')
    named = [line for line in head.lower().split(b'\r\n') if line.startswith(b'content-length:')]
    length = int(named[0].split(b':')[1]) if named and sends else 0
    while len(body) < length:
        body += s.recv(1 << 16) or pytest.fail(f'the answer was cut at {len(body)} of {length}')
    return int(head.split()[1]), head, body


def logged_in(server, slug):
    '''Set a board up; (the Cookie header of its login, its secret).'''
    secret = pyotp.random_base32()
    with server.post(f'/b/{slug}/setup', f'secret={secret}&code={pyotp.TOTP(secret).now()}'.encode()) as r:
        return f"Cookie: {r.headers['Set-Cookie'].split(';')[0]}\r\nX-Wpaste: 1\r\n", secret


def slowest_get(server, times=10):
    '''The longest of some plain page loads, in s.'''
    took = []
    for _ in range(times):
        start = time.monotonic()
        assert server.get('/', timeout=20)[0] == 200
        took.append(time.monotonic() - start)
    return max(took)


def test_stalled_uploads_and_unread_downloads_stop_nothing(server):
    '''Each held every thread for good; here all the held polls are taken too, so only the threads kept for the rest
    are left. The owner's upload to a board of theirs goes on through all of it, though it rests the whole time and
    strangers log in to boards that they made later; and a new one gets in.'''
    def upload(path, login, name, size):
        body, content_type = multipart(('file', name, b'm' * size))
        return (f'POST {path}/message HTTP/1.1\r\nHost: x\r\n{login}Content-Type: {content_type}\r\n'
                f'Content-Length: {len(body)}\r\n\r\n'.encode(), body)
    assert answer(raw(server, b''.join(upload('', '', 'big.bin', 9_000_000))))[0] == 200
    link = server.get('/messages')[1].split('"content":"')[1].split('"')[0]
    owner, _ = logged_in(server, 'mine')
    time.sleep(1.1)                                 # a board is as old as the second it was made in
    newer, _ = logged_in(server, 'theirs')
    head, body = upload('/b/mine', owner, 'mine.bin', 100_000)
    mine, held = raw(server, head + body[:1000]), []
    seen = server.clock()
    polls = [server.hold(f'/last-update?wait={seen}') for _ in range(24)]
    try:
        for kind, first in (('stalled', upload('', '', 'a', 100)[0] + b'--XX'), ('unread', f'GET {link} HTTP/1.1\r\nHost: x\r\n\r\n'.encode()),
                            ('logged in', upload('/b/theirs', newer, 'a', 100)[0] + b'--XX')):
            held += [raw(server, first) for _ in range(120)]
            assert slowest_get(server) < 5, kind
            assert answer(raw(server, b''.join(upload('/b/mine', owner, f'{kind}.bin', 100_000))))[0] == 200
        assert all(thread.is_alive() for thread, _ in polls)
        mine.sendall(body[1000:])
        assert answer(mine)[0] == 200
        listed = answer(raw(server, f'GET /b/mine/messages HTTP/1.1\r\nHost: x\r\n{owner}\r\n'.encode()))[2]
        assert sorted(m['filename'] for m in json.loads(listed)['messages']) == ['logged in.bin', 'mine.bin', 'stalled.bin', 'unread.bin']
    finally:
        for s in [*held, mine]:
            s.close()


def test_a_client_that_rests_after_its_answer_keeps_nobody_waiting(server):
    '''However its request ends: each gets its whole answer, and then its connection is shut, whatever it still owes.'''
    big = b'z' * 300_000
    body, content_type = multipart(('file', 'big.bin', big))
    head = f'POST /message HTTP/1.1\r\nHost: x\r\nContent-Type: {content_type}\r\nContent-Length: {len(body)}\r\n\r\n'
    assert answer(raw(server, head.encode() + body))[0] == 200
    link = json.loads(server.get('/messages')[1])['messages'][0]['content']
    logged_in(server, 'mine')
    owes = 'Content-Length: 900\r\n\r\nx'
    tag = answer(raw(server, f'HEAD {link} HTTP/1.1\r\nHost: x\r\n\r\n'.encode()), sends=False)[1].split(b'ETag: ')[1].split(b'\r\n')[0]
    asks = {
        'refused': (401, f'POST /b/mine/message HTTP/1.1\r\nHost: x\r\n{owes}'),
        'refused by its length': (413, 'POST /b/mine/login HTTP/1.1\r\nHost: x\r\nContent-Length: 900000\r\n\r\nx'),
        'chunks that never end': (401, 'POST /b/mine/message HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nab'),
        'a GET': (200, f'GET /favicon.ico HTTP/1.1\r\nHost: x\r\n{owes}'),
        'a HEAD': (200, f'HEAD {link} HTTP/1.1\r\nHost: x\r\n{owes}'),
        'a 304': (304, f'GET {link} HTTP/1.1\r\nHost: x\r\nIf-None-Match: {tag.decode()}\r\n{owes}'),
        'a file': (200, f'GET {link} HTTP/1.1\r\nHost: x\r\n{owes}'),
        'a held poll': (200, f'GET /last-update?wait={server.clock()} HTTP/1.1\r\nHost: x\r\n{owes}'),
        'HTTP/1.0': (200, 'GET /favicon.ico HTTP/1.0\r\nHost: x\r\n\r\n'),
        'HTTP/1.0, a file': (200, f'GET {link} HTTP/1.0\r\nHost: x\r\n\r\n'),
        'closing': (401, f'POST /b/mine/message HTTP/1.1\r\nHost: x\r\nConnection: close\r\n{owes}'),
    }
    held = [(what, status, raw(server, ask.encode())) for what, (status, ask) in asks.items() for _ in range(5)]
    try:
        time.sleep(0.5)
        server.post('/message').close()                 # ends the held polls
        start = time.monotonic()
        for what, status, s in held:
            got, _, body = answer(s, sends=what not in ('a HEAD', 'a 304'))
            assert got == status and (body == big) is what.endswith('a file'), what
        for what, _, s in held:
            assert s.recv(1) == b'', what
        assert time.monotonic() - start < 10            # side by side: one after the other they take 2 s each
        assert slowest_get(server) < 5
    finally:
        for _, _, s in held:
            s.close()


def test_the_rest_of_a_refused_body_that_comes_late_leaves_the_connection_usable(server):
    logged_in(server, 'mine')
    s = raw(server, b'POST /b/mine/message HTTP/1.1\r\nHost: x\r\nContent-Length: 200000\r\n\r\n' + b'x' * 100_000)
    try:
        assert answer(s)[0] == 401
        time.sleep(0.5)
        s.sendall(b'x' * 100_000)
        for _ in range(2):
            s.sendall(b'GET /last-update HTTP/1.1\r\nHost: x\r\n\r\n')
            assert answer(s)[0] == 200
    finally:
        s.close()


# --- answers made in memory, and forms of many fields -----------------------------------------------------------------
def test_a_long_answer_made_in_memory_goes_out_of_a_file(client, monkeypatch):
    '''So whoever reads it slowly holds none of it in memory, nor the list it was cut from.'''
    monkeypatch.setattr(wpaste, 'ANSWER_IN_MEMORY', 100_000)
    monkeypatch.setattr(wpaste, 'SHORT_LIST_GZIP_MAX', 100_000)
    wpaste.plugins.take()                               # their first load moves the clock
    made, dirs, real = [], set(), tempfile.TemporaryFile
    monkeypatch.setattr(wpaste.tempfile, 'TemporaryFile',
                        lambda **k: dirs.add(k.get('dir')) or made.append(real(**k)) or made[-1])
    for i in range(5):
        client.post('/message', data={'message': f'{i} ' * 30_000})
    whole = client.get('/messages').data
    data = json.loads(whole)
    short = wpaste.list_json({**data, 'messages': data['messages'][:4], 'truncated': True})
    curl = {'User-Agent': 'curl/8'}
    view = client.get('/', headers=curl).data
    assert len(view) > 300_000
    asks = [('/messages', {}, whole), ('/messages?limit=4', {}, short),
            ('/messages?limit=4', {'Accept-Encoding': 'gzip'}, short), ('/', curl, view)]
    for path, headers, expected in asks:
        r = client.get(path, headers=headers)
        assert (r.data, int(r.headers['Content-Length'])) == (expected, len(expected)) and 'Content-Encoding' not in r.headers
        client.get('/messages')                         # the board's list is kept, whichever is asked for
        files, old = len(made), wpaste.default_board.lists[False]
        r = client.get(path, headers=headers, buffered=False)
        old, wpaste.default_board.lists[False] = weakref.ref(old), None
        assert old() is None, path                      # freed, though the answer is not read yet
        assert b''.join(r.response) == expected and len(made) == files + 1
        r.close()
        assert made[-1].closed, path
        environ = {**r.request.environ, 'wsgi.file_wrapper': type('Wrapper', (wpaste.wrap_file({}, None).__class__,), {})}
        it = wpaste.app.wsgi_app(environ, lambda *args: None)
        assert type(it) is environ['wsgi.file_wrapper'], path               # as the server knows a file it may sendfile
        it.close()
    assert dirs == {wpaste.BASE_DIR}                    # never the system's temp folder, which can be memory
    assert [name for name in os.listdir(wpaste.BASE_DIR) if not os.path.isdir(os.path.join(wpaste.BASE_DIR, name))] == []
    assert client.get('/messages?limit=1', headers={'Accept-Encoding': 'gzip'}).headers['Content-Encoding'] == 'gzip'

    upload(client, 'file', whole, 'big.bin')
    link, files = messages(client)[0]['content'], len(made)
    assert client.get(link).data == whole and len(made) == files            # a file is one already
    client.post(f"/delete/{messages(client)[0]['id']}")

    def no_room(lines):
        raise OSError(errno.ENOSPC, 'No space left on device')

    def full(**kwargs):                                 # the file is made, and fails as it is written
        file = real(**kwargs)
        file.writelines = no_room
        made.append(file)
        return file
    monkeypatch.setattr(wpaste.tempfile, 'TemporaryFile', full)
    files = len(made)
    asks = [(path, headers, client.get(path, headers=headers).data) for path, headers, _ in asks]
    assert len(asks[0][2]) == len(whole)
    for path, headers, expected in asks:                # a full disk: out of memory
        r = client.get(path, headers=headers)
        assert (r.status_code, r.data) == (200, expected), path
    assert len(made) > files


def test_a_small_form_has_at_most_a_hundred_fields(client, plugin_dir):
    '''Of either kind, on every route but /message; what is in a field doesn't count.'''
    plugin_dir.write('t', """
        import flask
        def action(post, ctx):
            return {'fields': len(flask.request.form), 'value': len(flask.request.form.get('value', ''))}
    """)
    client.post('/message', data={'message': 'hi'})
    path = f"/p/t/{messages(client)[0]['id']}"
    slug, _ = new_board(client)
    for n in (100, 101):
        for body in ((b'&'.join(b'f%d=1' % i for i in range(n)), URLENCODED), multipart(*[(f'f{i}', None, b'1') for i in range(n)])):
            assert send(client, f'/b/{slug}/login', *body).status_code == (401 if n == 100 else 413)
            r = send(client, path, *body)
            assert r.get_json() == {'fields': 100, 'value': 0} if n == 100 else r.status_code == 413
    assert send(client, path, *multipart(('value', None, b'&' * 1000))).get_json() == {'fields': 1, 'value': 1000}
    assert send(client, path, b'value=' + b'%26' * 1000).get_json() == {'fields': 1, 'value': 1000}


@pytest.mark.parametrize('body', [{'message': 'x' * 10}, {'message': 'x' * 100_000}, 'text', 'file'])
def test_a_save_that_fails_leaves_nothing(client, monkeypatch, capsys, body):
    before = files_on_disk()

    def full(path):
        with open(path, 'wb') as f:
            f.write(b'part of it')
        raise OSError(errno.ENOSPC, 'No space left on device')
    real = wpaste.store_post
    monkeypatch.setattr(wpaste, 'store_post', lambda *args: real(*args[:-1], full))
    data = {body: (io.BytesIO(b'hello'), 'a.txt')} if isinstance(body, str) else body
    r = client.post('/message', data=data, content_type='multipart/form-data')
    assert r.status_code == 507 and 'full' in r.get_json()['error'] and 'The disk is full' in capsys.readouterr().out
    assert files_on_disk() == before and messages(client) == []


def test_a_disk_that_fills_while_the_form_is_read_is_a_507(client, monkeypatch):
    real = tempfile.SpooledTemporaryFile

    def full(**k):
        spool = real(**k)

        def write(data):
            raise OSError(errno.ENOSPC, 'No space left on device')
        spool.write = write
        return spool
    monkeypatch.setattr(wpaste.tempfile, 'SpooledTemporaryFile', full)
    assert upload(client, 'file', b'x', 'a.txt').status_code == 507 and messages(client) == []


def test_any_other_error_of_the_disk_is_a_500(client, monkeypatch):
    monkeypatch.setitem(wpaste.app.config, 'PROPAGATE_EXCEPTIONS', False)
    def fails(*args):
        raise OSError(errno.EIO, 'I/O error')
    monkeypatch.setattr(wpaste, 'store_post', fails)
    assert client.post('/message', data={'message': 'x'}).status_code == 500


@pytest.mark.parametrize('when', ['before', 'before its file', 'after its file'])
def test_a_paste_that_races_its_boards_deletion_leaves_no_folder(client, monkeypatch, when):
    slug, _ = new_board(client)
    client.get(f'/b/{slug}/messages')
    state, real = wpaste.boards.state(slug), wpaste.store_post

    def store(*args):
        def save(path):
            if when == 'before its file':           # the day's folder is gone: the file can't be made
                wpaste.boards.delete(slug)
            args[-1](path)
            if when == 'after its file':
                wpaste.boards.delete(slug)
        return real(*args[:-1], save)
    monkeypatch.setattr(wpaste, 'store_post', store)
    if when == 'before':
        monkeypatch.setattr(wpaste, 'PostForm', lambda spool, form=wpaste.PostForm: wpaste.boards.delete(slug) and form(spool))
    r = client.post(f'/b/{slug}/message', data={'message': 'late'})
    assert r.status_code == 404 and glob.glob(f'boards/{slug}*') == [] and state.deleted
    with pytest.raises(NotFound):                   # as a plugin's action that runs on
        wpaste.store_paste(state, 'later still')
    assert glob.glob(f'boards/{slug}*') == []


@pytest.mark.parametrize('route', ['message', 'action'])
@pytest.mark.parametrize('level, status', [('append', 200), ('read', 401), ('private', 401), (None, 404), ('again', 404)])
def test_a_post_lands_only_on_a_board_that_is_still_open_to_its_sender(client, monkeypatch, route, level, status):
    '''The body of an upload, or of a plugin's action, may take hours: before its last byte the owner closes the board,
    deletes it, or deletes it and makes one of the same name.'''
    slug, _ = new_board(client, 'public')
    client.post(f'/b/{slug}/message', data={'message': '```options\nyes\n```'})
    [m] = messages(client, f'/b/{slug}')
    path, data = ((f'/b/{slug}/message', {'message': 'late'}) if route == 'message' else
                  (f'/b/{slug}/p/options/{m["id"]}', {'value': 'late'}))
    real = wpaste.body_pieces

    def slow(limit):
        yield from real(limit)
        if level in (None, 'again'):
            wpaste.boards.delete(slug)
        if level == 'again':
            wpaste.boards.create(slug, slug, 'public')
        elif level:
            wpaste.boards.set_perm(slug, level)
    monkeypatch.setattr(wpaste, 'body_pieces', slow)
    r = wpaste.app.test_client().post(path, data=data)
    assert r.status_code == (204 if (route, status) == ('action', 200) else status)
    assert status != 401 or r.get_json()['auth_required'] is True
    if level is not None:       # a board made again holds nothing of the one before
        assert len(messages(client, f'/b/{slug}')) == {'append': 2, 'again': 0}.get(level, 1)


def test_a_change_of_settings_lands_only_on_a_board_its_sender_still_administers(client):
    '''The body may take hours: meanwhile the board is deleted, and another is set up under its name.'''
    slug, _ = new_board(client)

    def replaced():
        wpaste.boards.delete(slug)
        wpaste.boards.create(slug, slug)
    body = b'perm=public'
    r = send(client, f'/b/{slug}/settings', Meanwhile(body, replaced), CONTENT_LENGTH=str(len(body)),
             HTTP_X_WPASTE='1')
    assert r.status_code == 401 and wpaste.boards.meta(slug)['perm'] == boards.DEFAULT_PERM


def ftyp(brand):
    return b'\0\0\0\x14ftyp' + brand + b'\0\0\2\0' + brand


@pytest.mark.parametrize('name, start, kind', [
    ('phone.mov', ftyp(b'qt  '), 'video'), ('old.mov', b'\0\0\0\x08wide\0\0\1\0mdat', 'video'),
    ('moov.mov', b'\0\0\1\0moov\0\0\0\x6cmvhd', 'video'), ('hevc.mp4', ftyp(b'hvc1'), 'video'),
    ('a.3gp', ftyp(b'3gp5'), 'video'), ('dash.mp4', ftyp(b'iso6'), 'video'), ('av1.mp4', ftyp(b'av01'), 'video'),
    ('rec.ts', (b'G\x40\0\x10' + b'\xff' * 184) * 4, 'video'), ('rec.m2ts', (b'\0\0\0\0G\x40\0\x10' + b'\xff' * 184) * 4, 'video'),
    ('a.webm', b'\x1aE\xdf\xa3\x9fB\x86\x81\x01B\xf7\x81\x01B\xf2\x81\x04B\xf3\x81\x08B\x82\x84webm', 'video'),
    ('a.ogg', b'OggS' + b'\0' * 40, 'video'), ('a.mj2', b'\0\0\0\x0cjP  \r\n\x87\n\0\0\0\x14ftypmjp2', 'video'),
    ('list.m3u8', b'#EXTM3U\n#EXT-X-VERSION:3\nhttps://other.example/a.ts\n', 'file'),
    ('list.mpd', b'<?xml version="1.0"?><MPD><BaseURL>https://other.example/</BaseURL></MPD>', 'file'),
    ('empty.mp4', b'', 'file'), ('picture.mp4', b'\x89PNG\r\n\x1a\n' + b'0' * 300, 'file'),
    ('G.mp4', b'Good evening, this is a text.', 'file')])
def test_a_video_is_what_starts_as_one(client, name, start, kind):
    '''Only what starts as a video or a sound is kept as a video.'''
    data = start + b'\0' * 600 if kind == 'video' else start
    upload(client, 'video', data, name)
    [m] = messages(client)
    assert (m['type'], m['filename']) == (kind, name) and client.get(m['content']).data == data


def test_an_uploads_name_is_cut_once(client, monkeypatch):
    real, cut = wpaste.clean_name, []
    monkeypatch.setattr(wpaste, 'clean_name', lambda name: cut.append(name) or real(name))
    r = client.post('/message', data={'text': (io.BytesIO(b'x'), 'a.txt'), 'file': (io.BytesIO(b'y'), 'b.bin')})
    assert r.status_code == 200 and sorted(cut) == ['a.txt', 'b.bin']


# --- codes ------------------------------------------------------------------------------------------------------------
@pytest.fixture
def clock(monkeypatch):
    '''The clock of the limits, moved by the test (the codes go by the real time).'''
    fake = types.SimpleNamespace(monotonic=lambda: fake.now, time=time.time, time_ns=time.time_ns, now=1_000_000.0)
    monkeypatch.setattr(boards, 'time', fake)
    monkeypatch.setattr(wpaste, 'rate_limiter', boards.RateLimiter())
    return fake


def code(secret, steps=0):
    return pyotp.TOTP(secret).at(time.time() + 30 * steps)


def row(secret, steps=0, codes=3):
    return ''.join(code(secret, steps - back) for back in reversed(range(codes)))


def wrong_code(secret):
    near = {code(secret, step) for step in range(-4, 5)}
    return next(c for c in (f'{n:06}' for n in itertools.count()) if c not in near)


def login(slug, typed, address='198.51.100.1', client=None):
    return (client or wpaste.app.test_client()).post(f'/b/{slug}/login', data={'code': typed},
                                                     environ_overrides={'REMOTE_ADDR': address}).status_code


def headless(slug, typed, address='198.51.100.1'):
    return wpaste.app.test_client().get(f'/b/{slug}/last-update', headers={'X-TOTP': typed},
                                        environ_overrides={'REMOTE_ADDR': address}).status_code


def test_ten_wrong_codes_a_day_from_anywhere_and_then_only_three_in_a_row_get_in(client, clock):
    slug, secret = new_board(client)
    other, other_secret = new_board(wpaste.app.test_client())
    assert login(slug, code(secret)) == 200 and headless(slug, code(secret)) == 200
    tried = [ask(slug, wrong_code(secret), f'198.51.100.{i}') for i in range(1, 11) for ask in (login, headless)]
    assert tried == [401] * 10 + [429, 401] * 5
    for address in ('198.51.100.1', '192.0.2.9', '127.0.0.1', '::1'):       # one code no more, wherever it comes from
        for few in (code(secret), row(secret, codes=2)):
            assert login(slug, few, address) == 429 and headless(slug, few, address) == 401
        assert login(slug, row(secret), address) == 200 and headless(slug, row(secret), address) == 200
    assert client.get(f'/b/{slug}/last-update').status_code == 200          # a login that lasts needs no code
    assert login(other, code(other_secret)) == 200                          # and another board has a count of its own
    clock.now += wpaste.DAY - 1
    assert [login(slug, wrong_code(secret)) for _ in range(10)] == [429] * 10 and login(slug, code(secret)) == 429
    clock.now += 2                          # a day after the ten: what came since wasn't looked at as a code alone
    assert login(slug, code(secret)) == 200


def test_a_boards_count_goes_with_the_board(client, monkeypatch):
    slug, secret = new_board(client)
    tried = lambda typed: wpaste.boards.try_code(slug, typed, 10)
    assert [tried(wrong_code(secret)) for _ in range(11)] == [(False, True)] * 10 + [(False, False)]
    wpaste.boards.delete(slug)
    assert tried(code(secret)) == (None, True) and slug not in wpaste.boards._wrong
    wpaste.boards.create(slug, slug, secret=secret)                 # made again, it starts afresh
    assert tried(code(secret)) == (True, True)
    real = boards.right_code

    def meanwhile(*args):
        wpaste.boards.delete(slug)
        return real(*args)
    monkeypatch.setattr(boards, 'right_code', meanwhile)            # deleted while the code is looked at
    assert tried(code(secret)) == (None, True) and slug not in wpaste.boards._wrong


def test_the_log_says_once_that_a_board_was_sent_its_tenth_wrong_code(client, clock, capsys):
    slug, secret = new_board(client)
    told = lambda: [line for line in capsys.readouterr().out.splitlines() if slug in line]
    for _ in range(12):                                             # one every three hours: never ten within a day
        login(slug, wrong_code(secret))
        clock.now += 3 * 3600
    assert told() == []
    clock.now += wpaste.DAY
    for _ in range(9):
        login(slug, wrong_code(secret))
    assert told() == []
    login(slug, code(secret))
    login(slug, wrong_code(secret))
    assert told() == [f"Board '{slug}' was sent 10 wrong codes within a day: it now lets in only 3 codes in a row"]
    for typed in (wrong_code(secret), wrong_code(secret) * 3, row(secret)):
        login(slug, typed)
    assert told() == []


def test_a_login_takes_its_code_from_the_header_too(client):
    slug, secret = new_board(client)
    ask = lambda typed: wpaste.app.test_client().post(f'/b/{slug}/login', headers={'X-TOTP': typed}).status_code
    assert ask(code(secret)) == 200 and ask(wrong_code(secret)) == 401


def test_a_right_code_takes_nothing_off_the_count(client, clock):
    slug, secret = new_board(client)
    for _ in range(9):
        assert login(slug, wrong_code(secret)) == 401 and login(slug, code(secret)) == 200
    assert login(slug, wrong_code(secret)) == 401 and login(slug, code(secret)) == 429


def test_how_many_codes_in_a_row_what_is_typed_ends_in(client):
    secret = pyotp.random_base32()
    for codes in (1, 2, 3):
        # The code of the step before and of the step after are right too: a slow typist, a clock that is off.
        assert [boards.right_code(secret, row(secret, step, codes)) for step in (-3, -1, 0, 1, 3)] == [0, codes, codes, codes, 0]
    now, before, first, wrong = code(secret), code(secret, -1), code(secret, -2), wrong_code(secret)
    for typed, codes in ((first + before + wrong, 0), (first + wrong + now, 1), (wrong + before + now, 2), (first + first + now, 1),
                         (now + before + first, 0), (before + before + now, 2), (now * 3, 1),
                         (code(secret, -3) + before + now, 2), (first + now, 1), (wrong + now, 1), (before + wrong, 0)):
        assert boards.right_code(secret, typed) == codes, typed


def test_the_count_is_read_and_the_try_counted_in_one_step(client, monkeypatch):
    slug, secret = new_board(client)
    answers = []

    class Slow(boards.deque):
        def append(self, at):
            time.sleep(0.01)
            super().append(at)
    monkeypatch.setattr(boards, 'deque', Slow)
    threads = [threading.Thread(target=lambda: answers.append(login(slug, wrong_code(secret)))) for _ in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert sorted(answers) == [401] * 10 + [429] * 30


def test_the_locked_answer_asks_for_the_next_code(client, clock):
    slug, secret = new_board(client)
    ask = lambda typed: wpaste.app.test_client().post(f'/b/{slug}/login', data={'code': typed})
    assert 'next_code' not in ask(wrong_code(secret)).get_json()
    for _ in range(9):
        login(slug, wrong_code(secret))
    for typed in (code(secret), wrong_code(secret)):                # the answer doesn't tell a right one from a wrong
        r = ask(typed)
        assert r.status_code == 429 and r.get_json()['next_code'] is True and 'three in a row' in r.get_json()['message']
    r = ask('12345')
    assert r.status_code == 401 and 'next_code' not in r.get_json()


def test_spaces_and_other_scripts_digits_are_read_and_what_is_no_code_is_not_counted(client, clock):
    slug, secret = new_board(client)
    now = code(secret)
    scripts = [''.join(chr(zero + int(d)) for d in now) for zero in (0xff10, 0x660, 0x966)]     # wide, Arabic, Devanagari
    for typed in (now, f' {now[:3]} {now[3:]}\n', f'{now[:3]}\u00a0{now[3:]}', *scripts, f'{code(secret, -1)} {now}', ' '.join(row(secret))):
        assert boards.right_code(secret, typed), typed
        assert login(slug, typed) == 200, typed
    assert headless(slug, f'{now[:3]} {now[3:]}') == 200
    for typed in ('', '   ', None, '12345', '1234567', '12345a', '123-456', '\u2460' * 6, now * 4, now + ' ' * 59, '1' * 100_000):
        assert boards.right_code(secret, typed) is None, typed
        assert [login(slug, typed or '') for _ in range(3)] == [401] * 3
    assert login(slug, now + ' ' * 58) == 200


def test_setup_checks_its_code_and_counts_nothing(client):
    secret = pyotp.random_base32()
    setup = lambda typed: client.post('/b/never-set-up/setup', data={'secret': secret, 'code': typed}).status_code
    assert [setup(wrong_code(secret)) for _ in range(12)] == [401] * 12 and setup('12') == 401
    assert setup(f'{code(secret)[:3]} {code(secret)[3:]}') == 200
    client.post('/b/never-set-up/delete_board')


def test_the_lookup_throttle_slides_and_forgets_its_visitors(clock):
    rl = boards.RateLimiter(sweep_interval=10)
    assert [rl.allow('a', 2, 60) for _ in range(3)] == [True, True, False]
    clock.now += 30
    assert [rl.allow('a', 2, 60) for _ in range(2)] == [False, False]
    clock.now += 30
    assert not rl.allow('a', 2, 60)                 # still within the window
    clock.now += 1                                  # and those that were refused were not counted
    assert rl.allow('a', 2, 60)
    rl.allow('gone', 2, 60)
    clock.now += 61
    rl.allow('b', 2, 60)
    assert list(rl._events) == ['b']


def test_a_code_in_the_address_is_no_code(client, clock):
    '''A code is read from the header or the form only.'''
    slug, secret = new_board(client)
    anon = wpaste.app.test_client()
    for typed in (code(secret), *[wrong_code(secret)] * 11):
        assert anon.get(f'/b/{slug}/last-update?totp={typed}').status_code == 401
    assert headless(slug, code(secret)) == 200


# --- requests other pages make ----------------------------------------------------------------------------------------
@pytest.mark.parametrize('headers, passes', [
    ({}, True),                                                                 # curl, the wpaste command
    ({'X-Wpaste': '1', 'Origin': 'https://b.example', 'Cookie': 'session=x'}, True),        # the page
    ({'X-Wpaste': '1', 'Origin': 'http://board.lan'}, True),                    # behind a proxy that hides the name
    ({'Origin': 'https://b.example', 'Cookie': 'session=x'}, False),            # a form in a post
    ({'Origin': 'https://b.example'}, False),
    ({'Origin': 'null', 'Cookie': 'session=x'}, False),
    ({'Origin': 'https://evil.example'}, False),
    ({'Cookie': 'session=x'}, False),
])
def test_a_browsers_post_is_taken_only_from_the_pages_own_script(client, headers, passes):
    slug, secret = new_board(client)
    sends = {'/message': {'message': 'x'}, f'/b/{slug}/login': {'code': code(secret)}, f'/b/{slug}/settings': {'perm': 'read'},
             f'/b/{slug}/logout': {}, '/delete_all': {}, '/p/t/abc': {}, f'/b/{slug}x/setup': {'code': '1'}}
    for path, data in sends.items():
        r = FlaskClient(wpaste.app, wpaste.app.response_class, use_cookies=False).post(path, data=data, headers=headers)
        assert (r.status_code != 403) is passes, path
        if not passes:
            assert r.get_json()['success'] is False and 'Set-Cookie' not in r.headers


def test_a_browser_reads_without_the_header(client):
    browser = FlaskClient(wpaste.app, wpaste.app.response_class, use_cookies=False)
    for method, path in (('GET', '/'), ('GET', '/messages'), ('HEAD', '/')):
        assert browser.open(path, method=method, headers={'Cookie': 'session=x'}).status_code == 200


def test_another_sites_script_is_not_allowed_the_pages_header(client):
    '''Before it sends one, the browser asks; an answer that allows no header is a no.'''
    r = client.options('/message', headers={'Origin': 'https://evil.example', 'Access-Control-Request-Method': 'POST',
                                            'Access-Control-Request-Headers': 'x-wpaste'})
    assert not [name for name in r.headers.keys() if name.lower().startswith('access-control')]


def test_every_post_of_the_page_carries_its_header(client):
    '''The server takes no POST of a browser without it. The page sends by `post` (its buttons and dialogs), `upload`
    (every message: the form, a paste, a drop) and a plugin button's own fetch; no form of it, and no plugin's page,
    sends anything by itself.'''
    lines = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert "const OURS = { 'X-Wpaste': '1' };" in lines
    posts = [i for i, line in enumerate(lines) if re.search(r'''['"`]post['"`]''', line, re.I)]
    header = "xhr.setRequestHeader('X-Wpaste', OURS['X-Wpaste']);"
    assert [lines[i] for i in posts if 'headers: OURS' not in lines[i]
            and not (lines[i].startswith('xhr.open(') and lines[i + 1] == header)] == []
    assert len(posts) == 3 and len([line for line in lines if 'new XMLHttpRequest' in line]) == 1
    assert not [line for line in lines if re.search(r'sendBeacon|requestSubmit|\.submit\(', line)]
    root = Path(ROOT)
    pages = [*root.glob('templates/*.html'), *root.glob('plugins/*/templates/*.html'), *root.glob('plugins/*/static/*.js')]
    assert len(pages) >= 3 and not [p.name for p in pages if re.search(
        r'''method\s*[=:]\s*['"]?post|XMLHttpRequest|sendBeacon''', p.read_text(), re.I)]


def test_a_delete_that_was_not_done_says_why(client):
    lines = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    for url, failed in (('api(`/delete/${messageIndex}`)', 'Delete failed'), ("api('/delete_all')", 'Delete all failed')):
        at = lines.index(f"const r = await post({url});")
        assert lines[at + 2] == f"if (!r.ok) showToast((await r.json().catch(() => ({{}}))).message || '{failed}');"


def test_the_login_dialog_sends_the_two_codes_before_in_front_of_the_next(client):
    lines = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    at = lines.index("fd.append('code', typed.length > 6 ? typed : before + typed);")
    # Kept from one Log in to the next: outside the handler.
    assert lines[at - 5:at - 3] == ["let before = '';", "document.getElementById('codeForm').onsubmit = async function(e) {"]
    kept = lines.index('if (j.next_code) {')
    assert at < kept < at + 10 and lines[kept + 1:kept + 4] == [
        'if (!before.endsWith(typed)) before = (before + typed).slice(-12);', "input.value = ''; input.focus();", '}']


# --- boards nobody uses, and what goes from the disk ------------------------------------------------------------------
@pytest.mark.parametrize('value, status', [('0' * 31 + '4', 200), ('0' * 32 + '4', 400), ('4' + ' ' * 40 + 'h', 400)])
def test_a_boards_retention_is_short(client, value, status):
    slug, _ = new_board(client)
    assert client.post(f'/b/{slug}/settings', data={'retention': value}).status_code == status
    assert wpaste.boards.meta(slug)['retention'] == (value if status == 200 else '')


@pytest.mark.parametrize('display, stored', [('My  Board!', 'My  Board!'), ('other', 'my-board'), ('\u6f22', 'my-board'),
                                             ('', 'my-board'), ('default', 'my-board')])
def test_a_boards_display_name_leads_to_that_board(display, stored):
    assert boards.clean_display(display, 'my-board') == stored


def unload(slug):
    state = wpaste.boards._states.pop(slug)
    state.index.close()
    return state


def test_a_board_that_is_made_and_never_used_is_never_loaded(client, monkeypatch):
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 3600)
    slug, secret = new_board(client)
    assert login(slug, pyotp.TOTP(secret).now(), '203.0.113.7') == 200
    anon = wpaste.app.test_client()
    assert anon.get(f'/b/{slug}/messages').status_code == 401 and anon.get(f'/b/{slug}').status_code == 200
    wpaste.sweep()
    assert wpaste.boards.loaded_state(slug) is None and not os.path.exists(f'boards/{slug}')
    listed = client.get(f'/b/{slug}/messages').get_json()              # its owner opens it
    assert listed['last_update'] == wpaste.boards.loaded_state(slug).last_update and listed['authed'] is True


def test_a_change_that_lands_while_a_board_is_loaded_for_its_list_is_in_the_list(client, monkeypatch):
    '''The first request for a board that isn't loaded has no clock to read before it reads the permission: it reads
    both again, or its list would carry the change's clock and the permission from before it, until the next change.'''
    slug, _ = new_board(client, 'public')
    unload(slug)
    wpaste.plugins.take()           # a first load would move the clock under the list
    real, calls = wpaste.resolve, []

    def resolve(name, action):
        got = real(name, action)
        calls.append(action)
        if len(calls) == 1:
            wpaste.boards.set_perm(slug, 'append')
            got[0].bump()
        return got
    monkeypatch.setattr(wpaste, 'resolve', resolve)
    listed = client.get(f'/b/{slug}/messages').get_json()
    assert (listed['perm'], listed['last_update']) == ('append', wpaste.boards.loaded_state(slug).last_update)


def test_the_sweep_loads_a_board_only_when_it_may_have_something_to_purge(client, monkeypatch):
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'old'})
    [mid] = wpaste.boards.state(slug).index
    unload(slug)
    wpaste.sweep()                                      # no retention: nothing to purge
    assert wpaste.boards.loaded_state(slug) is None
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 3600)
    wpaste.sweep()                                      # loaded, and kept: nothing has expired
    assert list(wpaste.boards.loaded_state(slug).index) == [mid]
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 1e-9)
    unload(slug)
    wpaste.sweep()
    assert list(wpaste.boards.loaded_state(slug).index) == [] and glob.glob(f'boards/{slug}/*/*') == []
    unload(slug)
    wpaste.sweep()                                      # its day's folder is empty
    assert wpaste.boards.loaded_state(slug) is None


def test_a_board_that_cannot_be_loaded_stops_no_others_retention(client, monkeypatch, capsys):
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 1e-9)
    slugs = []
    for _ in range(3):
        slug, _ = new_board(client)
        client.post(f'/b/{slug}/message', data={'message': 'old'})
        slugs.append(slug)
    for slug in slugs:
        unload(slug)
    real = wpaste.boards.state

    def state(slug):
        if slug == slugs[0]:
            raise OSError(errno.EIO, 'Input/output error')
        return real(slug)
    monkeypatch.setattr(wpaste.boards, 'state', state)
    wpaste.sweep()
    assert f'Sweep of board {slugs[0]} failed' in capsys.readouterr().out
    assert [len(glob.glob(f'boards/{slug}/*/*')) for slug in slugs] == [1, 0, 0]
    monkeypatch.setattr(wpaste.boards, 'state', real)
    wpaste.sweep()


def test_a_post_that_arrives_during_delete_all_stays_whole(client, monkeypatch):
    client.post('/message', data={'message': 'before'})
    state, real = wpaste.default_board, wpaste.delete_file_on_disk
    arrived = []

    def deletes(index, mid):
        if not arrived:
            arrived.append(wpaste.store_paste(state, 'during'))
        return real(index, mid)
    monkeypatch.setattr(wpaste, 'delete_file_on_disk', deletes)
    assert client.post('/delete_all').get_json()['success']
    assert [m['content'] for m in messages(client)] == ['during']


def cannot_be_removed(monkeypatch, *paths):
    real = os.remove

    def remove(path):
        if path in paths:
            raise PermissionError(errno.EACCES, 'Permission denied')
        real(path)
    monkeypatch.setattr(wpaste.os, 'remove', remove)


def test_a_post_whose_file_cannot_be_removed_stays(client, monkeypatch, capsys):
    for text in ('one', 'two', 'three'):
        client.post('/message', data={'message': text})
    state = wpaste.default_board
    kept = messages(client)[1]
    cannot_be_removed(monkeypatch, state.index[kept['id']][2])
    r = client.post(f"/delete/{kept['id']}")
    assert r.status_code == 500 and r.get_json()['success'] is False
    assert f"message {kept['id']} stays" in capsys.readouterr().out
    clock = state.last_update
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 1e-9)
    assert client.get(f"/text/{kept['id']}").status_code == 404      # expired: not shown, though its file is there
    assert wpaste.live_rows(state) == [] and list(state.index) == [kept['id']]
    after = state.last_update
    assert after != clock                                               # the two others went
    wpaste.sweep()
    assert state.last_update == after                                   # and the one that can't go moves no clock
    r = client.post('/delete_all')
    assert r.status_code == 500 and r.get_json()['success'] is False and list(state.index) == [kept['id']]
    monkeypatch.undo()
    assert client.post('/delete_all').get_json()['success'] and list(state.index) == []


def test_a_disk_that_fails_for_a_moment_costs_no_post_its_row(client, monkeypatch):
    wpaste.plugins.take()           # a first load would move the clock under the list made below
    client.post('/message', data={'message': 'healthy'})
    upload(client, 'file', b'x', 'f.bin')
    state, real_stat, real_open = wpaste.default_board, os.stat, open
    paths = {row[2] for row in state.index.values()}

    def fails(real):
        def call(path, *args, **kwargs):
            if path in paths:
                raise OSError(errno.EIO, 'Input/output error')
            return real(path, *args, **kwargs)
        return call
    with monkeypatch.context() as m:
        m.setattr(wpaste.os, 'stat', fails(real_stat))
        m.setattr('builtins.open', fails(real_open))
        wpaste.sweep()
        during = client.get('/messages').get_json()
        assert client.get('/', headers={'User-Agent': 'curl/8'}).status_code == 200
    assert len(state.index) == 2 and [m['type'] for m in during['messages']] == ['file']
    # the list made meanwhile lacks a post that is there: it is not the one the next visitor gets
    assert sorted(m['type'] for m in client.get('/messages').get_json()['messages']) == ['file', 'text']
    os.remove(next(p for p in paths if p.endswith('.txt')))
    wpaste.sweep()
    assert len(state.index) == 1


def test_a_board_set_up_again_does_not_take_over_a_leftover_folder(client, capsys):
    slug = 'left-over'
    os.makedirs(f'boards/{slug}/2026-01-01')
    for path in (f'boards/{slug}/index.tsv', f'boards/{slug}/2026-01-01/old.txt'):
        with open(path, 'w') as f:
            f.write('id\tunix_time\tpath\ttype\tfilename\nold\t1e10\tboards/left-over/2026-01-01/old.txt\ttext\told.txt\n')
    secret = pyotp.random_base32()
    assert client.post(f'/b/{slug}/setup', data={'secret': secret, 'code': pyotp.TOTP(secret).now()}).status_code == 200
    assert messages(client, f'/b/{slug}') == []
    [aside] = glob.glob(f'boards/{slug}~*')
    assert aside in capsys.readouterr().out and os.path.exists(f'{aside}/2026-01-01/old.txt')
    shutil.rmtree(aside)


def test_a_board_that_was_never_opened_is_deleted(client):
    '''As `admin remove-board` finds the boards somebody made and left: they have no folder.'''
    slug, _ = new_board(client)
    assert not os.path.exists(f'boards/{slug}')
    assert wpaste.boards.delete(slug) is True and not wpaste.boards.exists(slug)
    assert wpaste.boards.delete(slug) is False


def test_a_deleted_board_gives_its_name_back_whatever_becomes_of_its_files(client, monkeypatch, capsys):
    slug, secret = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'secret'})
    real = boards.shutil.rmtree
    monkeypatch.setattr(boards.shutil, 'rmtree', lambda *a, **k: None)
    assert client.post(f'/b/{slug}/delete_board').status_code == 200
    [aside] = glob.glob(f'boards/{slug}~*')
    assert aside in capsys.readouterr().out and not os.path.exists(f'boards/{slug}')
    monkeypatch.undo()
    real(aside)
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'secret'})
    writer = wpaste.boards.state(slug).index.appendThread
    assert client.post(f'/b/{slug}/delete_board').status_code == 200
    writer.join(5)
    assert not writer.is_alive()                    # its index's thread ends, or it would write where nothing is left
    assert glob.glob(f'boards/{slug}*') == [] and 'could not be removed' not in capsys.readouterr().out


def test_the_folders_of_expired_days_go_with_what_has_no_row(client, monkeypatch):
    '''A file whose post never got its row, as after a kill in the middle of an upload.'''
    base = wpaste.default_board.base_dir
    day = lambda ago: time.strftime('%Y-%m-%d', time.localtime(time.time() - ago * wpaste.DAY))
    folders = [day(0), day(1), day(3), day(9), '2001-01-01', 'not-a-day']
    try:
        for folder in folders:
            os.makedirs(os.path.join(base, folder), exist_ok=True)
            open(os.path.join(base, folder, 'orphan.bin'), 'w').close()
        left = lambda: [f for f in folders if os.path.exists(os.path.join(base, f, 'orphan.bin'))]
        wpaste.sweep()                                              # no retention: nothing expires
        assert left() == folders
        monkeypatch.setattr(wpaste, 'RETENTION_TIME', 4 * wpaste.DAY)
        wpaste.sweep()
        assert left() == [day(0), day(1), day(3), 'not-a-day']
        monkeypatch.setattr(wpaste, 'RETENTION_TIME', 1)
        wpaste.sweep()
        assert left() == [day(0), day(1), 'not-a-day'] and os.path.exists(wpaste.INDEX_FILE)
    finally:
        shutil.rmtree(os.path.join(base, 'not-a-day'))
        for folder in left():
            os.remove(os.path.join(base, folder, 'orphan.bin'))


def test_old_days_go_by_the_boards_own_retention(client, monkeypatch):
    '''A board set to never keeps its folders, however short the server's retention.'''
    slug, _ = new_board(client)
    assert client.post(f'/b/{slug}/settings', data={'retention': '0'}).status_code == 200
    client.post(f'/b/{slug}/message', data={'message': 'loads it'})
    orphan = os.path.join(wpaste.boards.state(slug).base_dir, '2001-01-01', 'orphan.bin')
    os.makedirs(os.path.dirname(orphan))
    open(orphan, 'w').close()
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 1)
    wpaste.sweep()
    assert os.path.exists(orphan)
    os.remove(orphan)


def test_a_boards_folder_named_like_a_day_is_not_removed_as_one(monkeypatch):
    '''It may lie in the main board's folder, where the folders of days go by their names.'''
    day = os.path.join(wpaste.default_board.base_dir, '2001-01-01')
    os.makedirs(os.path.join(day, 'boards'))
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 1)
    try:
        for boards_dir in (day, os.path.join(day, 'boards')):
            monkeypatch.setattr(wpaste, 'BOARDS_DIR', boards_dir)
            wpaste.sweep()
            assert os.path.isdir(boards_dir)
        monkeypatch.setattr(wpaste, 'BOARDS_DIR', 'boards/')
        wpaste.sweep()
        assert not os.path.exists(day)
    finally:
        shutil.rmtree(day, ignore_errors=True)


def test_what_the_browser_and_the_journal_keep_of_a_private_board(client, capsys):
    assert client.get('/b/a-new-name/access').headers['Cache-Control'] == 'no-store'
    capsys.readouterr()
    slug, _ = new_board(client)
    upload(client, 'file', b'x', 'f.bin', f'/b/{slug}')
    client.post(f'/b/{slug}/message', data={'message': 'hi'})
    for m in messages(client, f'/b/{slug}'):
        client.post(f"/b/{slug}/delete/{m['id']}")
    client.post(f'/b/{slug}/delete_all')
    client.post(f'/b/{slug}/logout')
    wpaste.sweep()
    assert slug not in capsys.readouterr().out


# --- the curl view and the short list ---------------------------------------------------------------------------------
@pytest.mark.parametrize('keep', ['', '\t', '\n\t'])
def test_the_compiled_class_is_the_rule_for_every_code_point(keep):
    every = [chr(c) for c in range(sys.maxunicode + 1)]
    expected = ''.join(c if c in keep or c in wpaste.TEXT_SHAPING or
                       unicodedata.category(c) not in wpaste.TERMINAL_UNSAFE else '_' for c in every)
    assert wpaste.terminal_text(''.join(every), keep=keep) == expected
    # As ranges (24 of them): a class that names its 2,280 characters one by one takes 200 times as long.
    assert len(wpaste.terminal_unsafe(keep).pattern) < 500


def test_a_short_list_is_cut_from_the_kept_body(client):
    wpaste.plugins.take()           # a first load would move the clock, and the first list would not be kept
    for i in range(6):
        client.post('/message', data={'message': f'post {i} "messages":[ \u6f22 \\ "'})
    whole = client.get('/messages')
    data = whole.get_json()
    entry = wpaste.default_board.lists[False]
    assert whole.data == wpaste.list_json(data) == entry.body
    for limit in (1, 2, 5, 6, 7):
        assert client.get(f'/messages?limit={limit}').data == wpaste.list_json(
            {**data, 'messages': data['messages'][:limit], 'truncated': limit < 6})


def test_a_long_short_list_is_not_gzipped(client, monkeypatch):
    monkeypatch.setattr(wpaste, 'SHORT_LIST_GZIP_MAX', 100_000)
    for i in range(3):
        client.post('/message', data={'message': f'{i}' * 60_000})
    for limit, coding in ((1, 'gzip'), (2, None)):
        r = client.get(f'/messages?limit={limit}', headers={'Accept-Encoding': 'gzip'})
        assert (r.headers.get('Content-Encoding'), r.headers['Vary']) == (coding, 'Accept-Encoding')


@pytest.mark.parametrize('dest, loads', [(None, True), ('document', True), ('empty', True), ('image', False),
                                         ('iframe', False), ('script', False)])
def test_a_list_is_no_picture(client, dest, loads):
    '''A list is read by a script or opened, never drawn as a picture or framed.'''
    headers = {'Sec-Fetch-Dest': dest} if dest else {}
    for path in ('/messages', '/messages?limit=1'):
        assert client.get(path, headers=headers).status_code == (200 if loads else 403), path
    assert client.get('/last-update', headers=headers).status_code == 200


# --- what the server starts on ----------------------------------------------------------------------------------------
@pytest.mark.parametrize('text, mode', [('{"RETENTION_TIME": "30d",}', 0o600), ('{"RETENTION_TIME": "30d"}', 0),
                                        ('\u00ff'.encode('latin-1'), 0o600)])
def test_a_config_file_that_cannot_be_loaded_stops_the_start(tmp_path, monkeypatch, text, mode):
    path = tmp_path / 'wpaste.config.json'
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    path.chmod(mode)
    monkeypatch.setattr(wpaste, 'CONFIG_SEARCH_PATHS', [str(tmp_path / 'missing.json'), str(path)])
    if mode == 0 and os.access(path, os.R_OK):
        pytest.skip('this account reads any file (root)')
    with pytest.raises(RuntimeError, match=str(path)):
        wpaste.load_config()
    path.chmod(0o600)
    path.write_text('{"RETENTION_TIME": "30d"}')
    assert wpaste.load_config()['RETENTION_TIME'] == 30 * wpaste.DAY
    path.unlink()
    assert wpaste.load_config()['RETENTION_TIME'] == 4 * 3600


def test_a_config_that_is_a_link_to_nothing_stops_the_start(tmp_path, monkeypatch):
    '''As on a disk that is not mounted: on the defaults the sweep would delete what the config meant to keep.'''
    path = tmp_path / 'wpaste.config.json'
    path.symlink_to(tmp_path / 'unmounted' / 'wpaste.config.json')
    monkeypatch.setattr(wpaste, 'CONFIG_SEARCH_PATHS', [str(path)])
    with pytest.raises(RuntimeError, match=f"{path} can't be loaded"):
        wpaste.load_config()


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / 'c.json'
    monkeypatch.setattr(wpaste, 'CONFIG_SEARCH_PATHS', [str(path)])

    def load(**keys):
        path.write_text(json.dumps(keys))
        return wpaste.load_config()
    return load


@pytest.mark.parametrize('key, value', [
    ('MAX_SESSIONS', 0), ('MAX_SESSIONS', 'many'), ('MAX_SESSIONS', None),
    ('TOTP_BOARD_MAX_FAILURES', 0), ('ACCESS_RATE_LIMIT', 0), ('TRUSTED_PROXY_HOPS', -1), ('PORT', 'http'),
    ('MAX_CONTENT_LENGTH', 0), ('MAX_CONTENT_LENGTH', '16 gigs'), ('DEBUG', 'false'), ('PREFER_SECURE_COOKIES', 1),
    ('RETENTION_TIME', '-1h'), ('RETENTION_TIME', '4 hours'), ('RETENTION_TIME', 1e999), ('RETENTION_TIME', ''),
    ('ACCESS_RATE_WINDOW', []), ('INDEX_REWRITE_INTERVAL', 'daily'), ('BASE_DIR', 5), ('INDEX_FILE', None), ('HOST', 0),
    ('SECRET_KEY', 1234567)])
def test_a_value_that_a_key_cannot_take_stops_the_start_and_names_the_key(config, key, value):
    with pytest.raises(RuntimeError, match=rf'c\.json: {key}: ') as e:
        config(**{key: value})
    assert '1234567' not in str(e.value)


def test_a_config_is_read_key_by_key(config, capsys):
    assert set(wpaste.CONFIG_RULES) == set(wpaste.DEFAULT_CONFIG)
    defaults = config()             # read before the file holds the example
    read = config(_comment='text', _comment_boards='text', RETENTION_TIMES='4h', INDEX_REWRITE_INTERVAL='20h', RETENTION_TIME=0,
                  MAX_CONTENT_LENGTH='1GB', MAX_SESSIONS='3', DEBUG=False)
    assert (read['INDEX_REWRITE_INTERVAL'], read['RETENTION_TIME'], read['MAX_CONTENT_LENGTH'], read['MAX_SESSIONS'],
            read['DEBUG']) == (72000, 0, 1024 ** 3, 3, False)
    assert "Ignoring unknown config keys" in (out := capsys.readouterr().out) and "['RETENTION_TIMES']" in out
    with open(os.path.join(ROOT, 'wpaste.config.example.json')) as f:
        assert config(**json.load(f)) == defaults
    assert 'Ignoring' not in capsys.readouterr().out
    with pytest.raises(RuntimeError, match="can't be loaded"):
        with open(wpaste.CONFIG_SEARCH_PATHS[0], 'w') as f:
            f.write('["a list"]')
        wpaste.load_config()


@pytest.mark.parametrize('base, boards_dir, stops', [
    ('data', 'data', True), ('data/', './data', True), ('data', 'data/boards', False), ('data/main', 'data', True),
    ('.', 'boards', False), ('data', 'data-boards', False), ('messages/', 'boards/', False)])
def test_the_main_boards_folder_and_the_boards_folder_stay_apart(config, base, boards_dir, stops):
    if stops:
        with pytest.raises(RuntimeError, match='BASE_DIR and BOARDS_DIR'):
            config(BASE_DIR=base, BOARDS_DIR=boards_dir)
    else:
        assert config(BASE_DIR=base, BOARDS_DIR=boards_dir)['BASE_DIR'] == base


def test_the_defaults_are_checked_too(monkeypatch, tmp_path):
    '''With no config file: `boards/` may be a link to `messages/`.'''
    monkeypatch.setattr(wpaste, 'CONFIG_SEARCH_PATHS', [])
    monkeypatch.chdir(tmp_path)
    os.mkdir('messages')
    os.symlink('messages', 'boards')
    with pytest.raises(RuntimeError, match='the defaults: BASE_DIR and BOARDS_DIR'):
        wpaste.load_config()


def test_a_file_that_cannot_be_written_stops_the_start(tmp_path):
    '''TSVZ would say so once and keep the rows in memory: the next restart forgets every board.'''
    path = tmp_path / 'boards.nsv'
    assert wpaste.open_for_rows(str(path)) == str(path) and path.read_bytes() == b''
    path.write_bytes(b'rows')
    wpaste.open_for_rows(str(path))
    assert path.read_bytes() == b'rows'
    for refused in (str(tmp_path), str(tmp_path / 'no-folder' / 'boards.nsv')):
        with pytest.raises(RuntimeError, match=refused):
            wpaste.open_for_rows(refused)


def start(folder, **config):
    '''Import app in `folder`, as a worker does at its start.'''
    (folder / 'wpaste.config.json').write_text(json.dumps(config))
    env = {**os.environ, 'HOME': str(folder), 'PYTHONPATH': os.pathsep.join([ROOT, os.environ.get('PYTHONPATH', '')])}
    # 60 s: as the other subprocess of the suite (test_held_polls); an import takes about a second.
    return subprocess.run([sys.executable, '-c', 'import app'], cwd=folder, env=env, capture_output=True, text=True,
                          timeout=60)


def test_a_registry_inside_a_boards_folder_that_is_not_there_yet_starts(tmp_path):
    '''A first start, or a restore into an empty folder.'''
    r = start(tmp_path, BOARDS_DIR='data/boards', REGISTRY_FILE='data/boards/boards.nsv')
    assert r.returncode == 0, r.stderr
    assert (tmp_path / 'data' / 'boards' / 'boards.nsv').exists()


@pytest.mark.parametrize('name', ['mainIndex.tsv', 'boards.nsv'])
def test_the_start_stops_on_an_index_or_a_registry_it_cannot_write(tmp_path, name):
    path = tmp_path / name
    path.touch(mode=0o400)
    if os.access(path, os.W_OK):
        pytest.skip('this account writes any file (root)')
    r = start(tmp_path)
    assert r.returncode != 0 and f"{path} can't be written" in r.stderr, r.stderr
