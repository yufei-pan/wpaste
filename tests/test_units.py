import base64
from datetime import datetime, timezone
import hmac
import operator
import re
import struct
import time

import pyotp
import pytest

import app as wpaste
import boards
from conftest import DROPPED_LINE, POLL_LINE, code_lines
from boards import PERMS, RateLimiter, can, canonical_slug


# --- permission matrix -------------------------------------------------------
# What an anonymous visitor may do at each level; a logged-in owner may do all.
ANON = {
    'private': set(),
    'read':    {'read'},
    'append':  {'read', 'post'},
    'public':  {'read', 'post', 'delete'},
}

@pytest.mark.parametrize('perm', PERMS)
@pytest.mark.parametrize('action', ['read', 'post', 'delete', 'admin', 'bogus'])
def test_can(perm, action):
    assert can(perm, action, authed=False) == (action in ANON[perm])
    assert can(perm, action, authed=True)


# --- slugs -------------------------------------------------------------------
@pytest.mark.parametrize('raw, slug', [
    ('My Board!', 'my-board'),
    ('  --x--  ', 'x'),
    ('a__b..c', 'a-b-c'),
    ('x' * 80, 'x' * 64),
    ('default', None),
    ('__DEFAULT__', None),
    ('', None),
    ('日本', None),
    (None, None),
])
def test_canonical_slug(raw, slug):
    assert canonical_slug(raw) == slug


# --- sizes and durations -----------------------------------------------------
@pytest.mark.parametrize('value, size', [
    (512, 512), ('512', 512), ('100MB', 100 * 1024**2), ('16gb', 16 * 1024**3),
    ('1.5K', 1536), ('0', 0),
])
def test_parse_size(value, size):
    assert wpaste.parse_size(value) == size

@pytest.mark.parametrize('value, seconds', [
    (3600, 3600), ('90', 90), ('30m', 1800), ('4h', 14400), ('7d', 604800),
    ('1.5h', 5400), ('0', 0), ('0s', 0),
])
def test_parse_duration(value, seconds):
    assert wpaste.parse_duration(value) == seconds

@pytest.mark.parametrize('value', ['-1', -1, '-5m', 'inf', 'nan', 'abc', '4w', ''])
def test_bad_amounts_are_rejected(value):
    with pytest.raises(ValueError):
        wpaste.parse_duration(value)
    with pytest.raises(ValueError):
        wpaste.parse_size(value)


# --- staleness ---------------------------------------------------------------
def test_stale():
    now = time.time()
    fresh = ['id', str(now - 10), 'p', 'text', 'f']
    old = ['id', str(now - 100), 'p', 'text', 'f']
    assert not wpaste._stale(fresh, 60, now)
    assert wpaste._stale(old, 60, now)
    assert not wpaste._stale(old, 0, now)                       # 0 = keep forever
    assert wpaste._stale(['id', '', '', '', ''], 0, now)        # blank (old tombstone)


# --- a board's clock ---------------------------------------------------------
JS_COMPARE = {'===': operator.eq, '!==': operator.ne, '>': operator.gt, '>=': operator.ge, '<': operator.lt,
              '<=': operator.le}

def page_skips_the_list(scripts, polled, drawn):
    """Whether the page's poll, finding the board's clock at `polled` with its list drawn at `drawn`, fetches no list:
    pollOnce's one statement that compares the two, read and evaluated on the two numbers as the page holds them (a
    JSON number is a double: today's clock in ns is exact only to 256 ns)."""
    [line] = [line for line in scripts if line.startswith('if (') and 'data.last_update' in line]
    found = re.fullmatch(r'if \((!?)\(?data\.last_update (===|!==|>=|<=|>|<) lastKnownUpdate\)?\) return;', line)
    assert found, line
    return JS_COMPARE[found.group(2)](float(polled), float(drawn)) != bool(found.group(1))

def test_the_page_fetches_the_list_on_any_change_of_the_boards_clock(client):
    """The page skips the list only when the board's clock it polls is the one it drew: a later clock and an earlier
    one both fetch it. (A held poll names the clock it drew, and the server answers when its clock differs from it.) A
    check of the page's statements: no test runs the page's scripts."""
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert [line for line in scripts if 'lastKnownUpdate' in line] == [
        'let lastKnownUpdate = 0;', 'if (lastKnownUpdate === 0) {',
        'if (WAIT_MAX > 0 && lastKnownUpdate !== 0) pollAgain = true;',
        POLL_LINE,
        'if (data.last_update === lastKnownUpdate) return;',
        'lastKnownUpdate = 0;',                    # a login in another tab: the page then fetches the whole list itself
        DROPPED_LINE,
        'lastKnownUpdate = result.last_update;']
    drawn = 1_765_000_000_000_000_000                                                   # 2025-12-06, in ns
    assert page_skips_the_list(scripts, drawn, drawn)
    assert not page_skips_the_list(scripts, drawn + 1_000_000_000, drawn)               # a second later
    assert not page_skips_the_list(scripts, drawn - 1_000_000_000, drawn)               # and earlier

def test_a_clock_set_back_still_brings_every_open_page_the_change(client, monkeypatch):
    """A bump takes the server's own time, which an NTP correction may set back (a restart after that starts the clock
    lower too): the clock a page polls is then earlier than the one it drew, and the page still fetches the list."""
    drawn = client.get('/last-update').get_json()['last_update']
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    monkeypatch.setattr(boards.time, 'time_ns', lambda: drawn - 3_600_000_000_000)     # an hour back
    assert client.post('/message', data={'message': 'after the step'}).status_code == 200
    polled = client.get('/last-update').get_json()['last_update']
    assert polled == drawn - 3_600_000_000_000
    assert not page_skips_the_list(scripts, polled, drawn)


def test_code_lines_gives_the_statements_and_none_of_the_comments():
    """The pins of the page's scripts hold what the code says: a statement commented out, on a line of its own, by
    `//` or by a one-line `/* ... */` (several too), is gone, and so are blank lines, a multi-line block comment and
    a `//` comment after a statement; a one-line `/* ... */` after a statement stays, as written."""
    script = """
// const a = 1;
/* const b = 2; */
/* const c = 3; */ /* const d = 4; */
/*
const e = 5;
*/
const f = 6;     // const g = 7;
try { f(); } catch (e) { /* as written */ }
  const h = '/' + 8;
"""
    assert code_lines(script) == ['const f = 6;', 'try { f(); } catch (e) { /* as written */ }', "const h = '/' + 8;"]


# --- rate limiter ------------------------------------------------------------
def test_rate_limiter_allows_up_to_the_limit():
    rl = RateLimiter()
    assert all(rl.allow('k', 3, 60) for _ in range(3))
    assert not rl.allow('k', 3, 60)
    assert rl.allow('other', 3, 60)

def test_rate_limiter_counts_a_boards_wrong_codes():
    rl = RateLimiter()
    asked = []

    def answers(right):
        return lambda alone: asked.append(alone) or right
    assert [rl.attempt('b', 3, 60, answers(False)) for _ in range(2)] == [(False, True)] * 2
    assert rl.attempt('b', 3, 60, answers(True)) == (True, True)            # which takes nothing off the count
    assert rl.attempt('b', 3, 60, answers(None)) == (None, True)            # and this adds nothing
    assert rl.attempt('b', 3, 60, answers(False)) == (False, True)
    assert rl.attempt('b', 3, 60, answers(False)) == (False, False)
    assert rl.attempt('b', 3, 60, answers(True)) == (True, False)
    assert rl.attempt('other', 3, 60, answers(True)) == (True, True)
    assert asked == [True] * 5 + [False] * 2 + [True]


# --- TOTP time ---------------------------------------------------------------
def rfc6238(secret, at):
    '''The code at Unix time `at` by RFC 6238 itself (SHA-1, 30 s, 6 digits), apart from pyotp.'''
    key = base64.b32decode(secret, casefold=True)
    mac = hmac.new(key, struct.pack('>Q', int(at) // 30), 'sha1').digest()
    offset = mac[-1] & 15
    return '%06d' % ((struct.unpack('>I', mac[offset:offset + 4])[0] & 0x7FFFFFFF) % 10**6)


@pytest.fixture
def pacific(monkeypatch):
    '''Local time on the US Pacific coast, whose clocks went back from 02:00 PDT to 01:00 PST on 2026-11-01 (a POSIX
    rule, so no zoneinfo file is needed).'''
    monkeypatch.setenv('TZ', 'PST8PDT,M3.2.0,M11.1.0')
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_right_code_in_the_hour_daylight_saving_repeats(pacific):
    '''pyotp before 2.12 counts a naive time from local time through time.mktime, which in the second 01:30 reads an
    hour early: every valid code was refused, the phone's too. Both 01:30s take their own code. Only what right_code
    does with an aware time is tested, so that the test holds on every pyotp (what the naive path does varies with the
    pyotp and with libc's own state in the process, which one earlier call can change); that right_code hands pyotp an
    aware time is the next test.'''
    first, second = (datetime(2026, 11, 1, h, 30, tzinfo=timezone.utc) for h in (8, 9))   # 01:30 PDT, 01:30 PST
    secret = pyotp.random_base32()
    for at in (first, second):
        assert boards.right_code(secret, rfc6238(secret, at.timestamp()), now=at), at
        assert not boards.right_code(secret, rfc6238(secret, at.timestamp() - 3600), now=at), at


def test_right_code_hands_pyotp_an_aware_time(monkeypatch):
    '''The default path (now): pyotp is given this moment, timezone-aware, never a naive time.'''
    seen = []

    def at(self, for_time, counter_offset=0):
        seen.append(for_time)
        return '123456'
    monkeypatch.setattr(pyotp.TOTP, 'at', at)
    assert boards.right_code(pyotp.random_base32(), '123456')
    [for_time] = seen
    assert for_time.tzinfo is not None
    assert abs(for_time.timestamp() - time.time()) < 5
