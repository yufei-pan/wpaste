'''Test setup. app.py loads its config and opens its data files at import, in
the current directory, so the whole session runs in a throwaway directory with
its own wpaste.config.json (the first config path searched).'''
import io
import json
import os
import re
import shutil
import sys
import tempfile
import textwrap
import time
import uuid

import pyotp
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# The 16 JavaScript MIME type essences of the WHATWG MIME Sniffing standard ("JavaScript MIME type"), written out here
# once, apart from the app's JAVASCRIPT_TYPES: the tests that no post or plugin answer goes out as JavaScript take
# their types from this list, so a type dropped from the app's set fails them (test_app checks the two are equal).
WHATWG_JAVASCRIPT_TYPES = (
    'application/ecmascript', 'application/javascript', 'application/x-ecmascript', 'application/x-javascript',
    'text/ecmascript', 'text/javascript', 'text/javascript1.0', 'text/javascript1.1', 'text/javascript1.2',
    'text/javascript1.3', 'text/javascript1.4', 'text/javascript1.5', 'text/jscript', 'text/livescript',
    'text/x-ecmascript', 'text/x-javascript',
)

# The poll of the board's clock as the page sends it (scripts.js pollOnce): held (?wait=, with the deadline of a held
# poll) or plain. Tests that pin the page's statements name it here, once.
POLL_LINE = ("response = await fetchFresh(api(wait ? '/last-update?wait=' + lastKnownUpdate : '/last-update'), "
             "wait ? POLL_TIMEOUT + WAIT_MAX : POLL_TIMEOUT, ctrl);")

# fetchMessages' test of an answer that can no longer change the page (scripts.js): the page was locked by a 401, or it
# is the short list's answer and a whole list was handed over, or a newer whole list was asked for (listSeq; a short
# list takes the number of the whole list sent with it, so a whole list asked for after them drops both).
DROPPED_LINE = 'const dropped = () => !pollTimer || (limit && lastKnownUpdate !== 0) || mine !== listSeq;'

# drawCards' line that opens the page at the card a link names (scripts.js, showLinked), as the card is put in place.
LINKED_LINE = "if (location.hash === '#' + entry.el.id) showLinked(entry.el);"

WORKDIR = tempfile.mkdtemp(prefix='wpaste-test-')
os.chdir(WORKDIR)
with open('wpaste.config.json', 'w') as f:
    json.dump({'DEBUG': False}, f)

from flask.testing import FlaskClient  # noqa: E402

import app as wpaste  # noqa: E402  (must follow the chdir above)
from boards import RateLimiter  # noqa: E402


class PageClient(FlaskClient):
    '''Sends the header the page's own script sends with each POST; a plain FlaskClient is a form's, or curl.'''
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.environ_base['HTTP_X_WPASTE'] = '1'


wpaste.app.test_client_class = PageClient

# Tests call wpaste.sweep() and wpaste.board_lists.run_pending() themselves; keep the background threads (the sweep and
# the lists' rebuild) from starting on the first request and racing them.
wpaste._background_started.acquire()


@pytest.fixture(scope='session', autouse=True)
def close_indexes():
    # Close while still in WORKDIR: the TSVZ files are opened by relative path,
    # and pytest returns to the invocation dir before pytest_sessionfinish.
    yield
    wpaste.mainIndex.close()
    for state in list(wpaste.boards._states.values()):
        state.index.close()
    wpaste.boards.registry.close()


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(WORKDIR, ignore_errors=True)


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    '''Each test starts with an empty default board, no kept lists on any loaded board, no rate-limit history and the
    default retention settings.'''
    wpaste.default_board.index.clear()
    # The boards of earlier tests stay loaded: none keeps a list across tests.
    for state in [wpaste.default_board, *wpaste.boards.loaded_states()]:
        state.lists = dict.fromkeys(state.lists)
    monkeypatch.setattr(wpaste, 'board_lists', wpaste.BoardLists())     # nothing queued outlives a test
    monkeypatch.setattr(wpaste, 'rate_limiter', RateLimiter())
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 0)
    monkeypatch.setattr(wpaste, 'held_polls', wpaste.HeldPolls(0))   # no slots, not stopping: as with no gunicorn hook
    monkeypatch.setattr(wpaste, 'transfers', wpaste.Transfers(0))


@pytest.fixture
def client():
    return wpaste.app.test_client()


def new_board(client, perm=None):
    '''Create a board with a random name; `client` ends up logged in to it.
    Returns (slug, secret).'''
    slug = 'b-' + uuid.uuid4().hex[:12]
    secret = pyotp.random_base32()
    r = client.post(f'/b/{slug}/setup', data={'secret': secret, 'code': pyotp.TOTP(secret).now()})
    assert r.status_code == 200, r.get_json()
    if perm:
        r = client.post(f'/b/{slug}/settings', data={'perm': perm})
        assert r.status_code == 200, r.get_json()
    return slug, secret


def upload(client, field, data, filename, prefix=''):
    return client.post(f'{prefix}/message', data={field: (io.BytesIO(data), filename)})


def messages(client, prefix=''):
    r = client.get(f'{prefix}/messages')
    assert r.status_code == 200
    return r.get_json()['messages']


def code_lines(script):
    """A script's statements as written, one per line: each line stripped, blank lines and // comments dropped, a
    comment after a statement too (one after a space: no string in the page's scripts holds ' // '), so a pin holds
    the statement, not what its comment says; a line of one-line /* ... */ comments alone goes too, so a statement
    commented out that way is gone and no pin matches it (a /* ... */ after a statement stays, as written)."""
    out, in_block = [], False
    for line in script.splitlines():
        code = re.sub(r'\s+//\s.*$', '', line).strip()
        if in_block:
            in_block = '*/' not in code
            continue
        if code.startswith('//') or re.fullmatch(r'(?:/\*(?:(?!\*/).)*\*/\s*)+', code):
            continue
        if '/*' in code and '*/' not in code[code.index('/*'):]:
            code = code[:code.index('/*')].strip()
            in_block = True
        if code:
            out.append(code)
    return out


class PluginDir:
    '''A plugin folder of a test's own, which the test's PluginHost loads. Every file it writes gets an mtime strictly
    later than the last one it set: Linux file times advance by the kernel's coarse clock tick (a few ms), so two
    writes inside one tick could otherwise look unchanged to the host, and the test would flake.'''
    def __init__(self, path, disabled):
        self.path = path
        self.disabled = disabled
        self._mtime = time.time_ns()

    def touch(self, file):
        # utime sets the time exactly, so any step keeps two writes apart whatever the kernel's clock tick; 10 ms
        # also keeps them apart on a filesystem that stores times to 10 ms (exFAT).
        self._mtime = max(self._mtime + 10_000_000, time.time_ns())
        os.utime(file, ns=(self._mtime, self._mtime))

    def write(self, name, plugin_py='', **files):
        '''plugins/<name>/plugin.py (dedented), and each extra file by its path relative to the folder
        (write('t', src, **{'templates/t.html': '...'})).'''
        folder = os.path.join(self.path, name)
        for rel, text in {'plugin.py': plugin_py, **files}.items():
            if text is None:
                continue
            target = os.path.join(folder, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, 'w', encoding='utf-8') as f:
                f.write(textwrap.dedent(text))
            self.touch(target)
        return folder

    def copy_shipped(self, name):
        folder = os.path.join(self.path, name)
        shutil.copytree(os.path.join(ROOT, 'plugins', name), folder,
                        ignore=shutil.ignore_patterns('__pycache__'))
        for root, _, files in os.walk(folder):
            for f in files:
                self.touch(os.path.join(root, f))
        return folder

    def disable(self, *names):
        wpaste.write_disabled(self.disabled, wpaste.read_disabled(self.disabled) | set(names))
        self.touch(self.disabled)

    def enable(self, *names):
        wpaste.write_disabled(self.disabled, wpaste.read_disabled(self.disabled) - set(names))
        self.touch(self.disabled)

    def remove(self, name):
        shutil.rmtree(os.path.join(self.path, name))


@pytest.fixture
def plugin_dir(tmp_path, monkeypatch):
    '''An empty plugin folder, loaded by a PluginHost of the test's own in place of the app's (which loads the shipped
    plugins).'''
    path = tmp_path / 'plugins'
    path.mkdir()
    helper = PluginDir(str(path), str(tmp_path / 'plugins.disabled'))
    monkeypatch.setattr(wpaste, 'plugins',
                        wpaste.PluginHost(helper.path, helper.disabled, on_swap=wpaste.bump_loaded_boards))
    return helper
