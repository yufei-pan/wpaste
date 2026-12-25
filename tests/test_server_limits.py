'''What one stranger can send must not stop the board or keep its owner out: request bodies take little memory and are
never cut, the threads that wait on clients are bounded, wrong codes lock nobody out, in a browser only the page's own
script writes, a board that is made and never used costs nothing, nothing is left on the disk unseen or dropped from a
board while its file is there, and the server starts only on a config and files it can use.'''
import errno
import glob
import io
import itertools
import json
import os
import random
import runpy
import shutil
import socket
import sys
import tempfile
import threading
import time
import tracemalloc
import types
import unicodedata
from urllib.parse import quote, quote_plus

import pyotp
import pytest
from flask.testing import FlaskClient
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
    for i, s in enumerate(held):
        transfers.take(s, f'visitor {i}')
    time.sleep(0.3)
    for s in (held[0], held[1], held[3]):
        conns.moves(s)
    new = conns.new()
    transfers.take(new, 'phone')
    assert [conns.ended(s) for s in held] == [False, False, True, False] and not conns.ended(new)
    transfers.release(held[2])          # its thread wakes and ends it: gone already
    transfers.take(new, 'phone')        # one that holds a slot takes no second
    assert set(transfers._held) == {held[0], held[1], held[3], new}
    transfers.release(held[0])
    transfers.take(conns.new(), 'phone')                    # a free slot ends nobody's
    assert not any(conns.ended(s) for s in (held[1], held[3], new))


def test_an_address_that_holds_over_a_quarter_of_the_slots_loses_first(conns):
    '''However idle another's is; one that holds a quarter is as any other.'''
    transfers = wpaste.Transfers(8)
    owner, greedy, others = conns.new(), [conns.new() for _ in range(3)], [conns.new() for _ in range(4)]
    transfers.take(owner, 'owner')
    time.sleep(0.2)
    for s in greedy:
        transfers.take(s, 'greedy')
        time.sleep(0.05)
    for i, s in enumerate(others):
        transfers.take(s, f'visitor {i}')
    transfers.take(conns.new(), 'phone')
    assert [conns.ended(s) for s in (owner, *greedy)] == [False, True, False, False]
    transfers.take(conns.new(), 'phone')                    # greedy holds two of eight now: the idlest of all goes
    assert [conns.ended(s) for s in (owner, *greedy[1:])] == [True, False, False]


def test_a_transfer_is_idle_since_it_began_at_the_earliest(conns):
    '''A connection kept alive for a while before its request is not idle for that time.'''
    transfers, old, young = wpaste.Transfers(2), conns.new(), conns.new()
    time.sleep(0.3)
    transfers.take(old, 'a')
    assert transfers._idle(old) < 0.2
    time.sleep(0.3)
    transfers.take(young, 'a')
    assert transfers._idle(old) >= 0.3 > 0.2 > transfers._idle(young)
    conns.moves(old)
    assert transfers._idle(old) < 0.2           # received
    time.sleep(0.3)
    old.sendall(b'x')
    assert transfers._idle(old) < 0.2           # sent


def test_a_transfer_over_no_tcp_connection_is_idle_since_it_began():
    transfers, (a, b) = wpaste.Transfers(2), socket.socketpair()
    with a, b:
        transfers.take(a, 'a')
        time.sleep(0.1)
        assert transfers._idle(a) >= 0.1


def test_without_a_hook_no_transfer_is_counted(conns):
    transfers = wpaste.Transfers(0)
    transfers.take(conns.new(), 'a')
    wpaste.Transfers(3).take(None, 'a')
    assert transfers._held == {}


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
        conf['post_request'](None, None, r.request.environ, None)
        assert transfers._held == {}
    conf['post_request'](None, None, {}, None)          # a request that failed before it had an environ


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
