#!/usr/bin/env python3
'''
boards.py — named, TOTP-authenticated boards for wpaste.

This module owns everything that the single global board in app.py does NOT:
the board registry, per-board message indexes, TOTP secrets, session tokens
and permission decisions. app.py stays thin routing and delegates here.

Storage:
  - boards.nsv            TSVZ registry (null-separated), keyed by canonical slug.
  - boards/<slug>/index.tsv   per-board TSVZ message index (same shape as the
                              default board's mainIndex.tsv).
  - boards/<slug>/<date>/<id>.<ext>   per-board files.
  - boards/.used          when each board was last used, written by the sweep (app.py, last_uses).

Registry row (mirrors the project-wide TSVZ "offset" gotcha: the value list
INCLUDES the key at element [0], but writes assign only the trailing columns):
    header = [slug, secret, perm, retention, tokens, created, display]
    write:  registry[slug] = [secret, perm, retention, tokens, created, display, switches]
    read:   registry[slug][1]=secret [2]=perm [3]=retention [4]=tokens
            [5]=created [6]=display [7]=switches
A row may have one cell more, [7]: the board's switches (is_on). The header line keeps its seven names, as the wpaste
command (another repo) reads no registry whose first line it doesn't know; TSVZ takes a row that is longer than it.
'''
import contextlib
import datetime
import hmac
import os
import re
import time
import shutil
import secrets
import threading
import unicodedata
from collections import deque

import TSVZ
import pyotp

# print with flush on, matching app.py's convention.
from functools import partial
print = partial(print, flush=True)

# ---------------------------------------------------------------------------
# Permission model
# ---------------------------------------------------------------------------
# A board has one of these levels. "Owner" == anyone holding a valid session
# for the board (TOTP is the only credential), so an authenticated request can
# always do everything. The table below is the *public* (unauthenticated)
# capability for each level.
PERMS = ('private', 'read', 'append', 'public')
DEFAULT_PERM = 'private'        # new named boards start fully closed
PUBLIC_PERM = 'public'         # the default/root board behaves like this

# Actions: 'read' (list/serve), 'post', 'delete' (delete one / clear all),
# 'admin' (change perms/retention, delete board) — admin is session-only.
def can(perm, action, authed):
    '''Return True if `action` is allowed on a board at `perm` for a request
    that is (authed) or is not authenticated.'''
    if authed:
        return True
    if action == 'read':
        return perm in ('read', 'append', 'public')
    if action == 'post':
        return perm in ('append', 'public')
    if action == 'delete':
        return perm == 'public'
    # 'admin' and anything unknown: authenticated only.
    return False


# ---------------------------------------------------------------------------
# A board's switches: what its owner turns on or off there
# ---------------------------------------------------------------------------
# The core's own features, in the order Settings shows them. Each is off until a board's owner turns it on; a plugin that
# has a switch is on until they turn it off.
FEATURES = ('names', 'replies', 'reactions')

def is_on(cell, name):
    '''Whether the feature or plugin `name` is on, by the board's cell of switches: what differs from the default, joined
    by commas, a feature that is on by its name and a plugin that is off by its name behind a minus. So a board that
    was never switched has an empty one, and gets a plugin that is added later. A name nobody knows any more stays in it
    and means nothing.'''
    marks = cell.split(',')
    return name in marks if name in FEATURES else f'-{name}' not in marks


# ---------------------------------------------------------------------------
# Slug canonicalization (must match the JS canonicalizeSlug() in scripts.js)
# ---------------------------------------------------------------------------
# Reserved values are compared AFTER canonicalization, so they must be in
# canonical form ("default", not "__default__").
RESERVED_SLUGS = {'default', 'main'}   # both name the default/root board
_SLUG_SUB = re.compile(r'[^a-z0-9]+')

# A board's display name is stored at most this long: canonical_slug's maxlen, because the page sends the slug as the
# display name. Setup is the only place a name comes in, and anyone can call it: its form may be 128 KiB, and the row
# (name included) is written again on every login, so an uncapped name would grow the registry.
DISPLAY_MAX = 64

def canonical_slug(raw, maxlen=64):
    '''Fold arbitrary user input to a filesystem- and URL-safe slug, or return
    None if nothing usable remains. Distinct inputs that fold to the same slug
    intentionally address the same board.'''
    if raw is None:
        return None
    s = _SLUG_SUB.sub('-', str(raw).strip().lower()).strip('-')
    s = s[:maxlen].strip('-')
    if not s or s in RESERVED_SLUGS:
        return None
    return s


def clean_display(raw, fallback):
    '''A board's display name as stored: stripped and cut to DISPLAY_MAX characters the way canonical_slug cuts a slug,
    or `fallback` (the slug) when it doesn't fold to that slug: a name that leads to another board, or to none, would
    let one board pass for another.'''
    display = str(raw or '').strip()[:DISPLAY_MAX].strip()
    return display if canonical_slug(display) == fallback else fallback


# ---------------------------------------------------------------------------
# TOTP helpers
# ---------------------------------------------------------------------------
def new_secret():
    return pyotp.random_base32()

# What new_secret() makes: 32 characters of A-Z and 2-7. Setup takes only that form (it is checked, not that the secret
# came from /access: any 32 such characters pass), so a client that makes codes from the registry can rely on the form.
# A secret that verifies here but that such a client refuses (lower case, short) would leave the board with no working
# code for it.
SECRET_FORM = re.compile(r'[A-Z2-7]{32}')

def valid_secret_form(secret):
    return bool(SECRET_FORM.fullmatch(secret or ''))

def provisioning_uri(secret, display, issuer='wpaste'):
    return pyotp.TOTP(secret).provisioning_uri(name=display or 'board', issuer_name=issuer)

# How many codes in a row a board asks for after its wrong ones of the day (Boards.try_code). Of the 10**(6 n) ways to
# write n codes three are right at any moment, and a server kept fully busy looks at 3,400 a second (measured
# 2026-12-25): in a year that finds two in a row with a chance of 27%, three in a row with one of 3 in ten million.
CODES_IN_A_ROW = 3
CODES = re.compile(r'(?:[0-9]{6}){1,%d}' % CODES_IN_A_ROW)
# What is typed or sent as a code is read up to this many characters: eighteen digits with a space between any two are 35.
TYPED_MAX = 64
DAY = 86400

def right_code(secret, typed, now=None):
    '''How many of the secret's TOTP codes in a row end what somebody typed or sent, the last of them the one at `now`
    (an aware datetime, default this moment) or one step either side: 0 for a wrong one, CODES_IN_A_ROW at most. None
    for what can't be codes: anything but six, twelve or eighteen digits, once the spaces are out ("123 456") and every
    script's digits are ASCII. The time handed to pyotp is always timezone-aware: given a naive one, it counts from
    local time through time.mktime, which in the hour repeated when daylight saving ends reads an hour early.'''
    typed = str(typed or '')
    if len(typed) > TYPED_MAX:
        return None
    digits = ''.join(str(unicodedata.decimal(c, c)) for c in typed if not c.isspace())
    if not CODES.fullmatch(digits):
        return None
    totp, now = pyotp.TOTP(secret), now or datetime.datetime.now(datetime.timezone.utc)
    at = [totp.at(now, counter_offset=step) for step in range(-CODES_IN_A_ROW, 2)]
    rows = [''.join(at[:end]) for end in (-2, -1, None)]        # each ends in one of the three that are right now
    return max((codes for codes in range(1, CODES_IN_A_ROW + 1) for row in rows
                if hmac.compare_digest(digits[-6 * codes:], row[-6 * codes:])), default=0)


# ---------------------------------------------------------------------------
# Per-board in-memory state
# ---------------------------------------------------------------------------
class BoardState:
    '''Holds a board's live index and its own update clock. Used for both the
    default/root board (slug=None) and named boards.'''
    def __init__(self, slug, index, base_dir, on_bump=None):
        self.slug = slug              # None for the default/root board
        self.index = index            # TSVZ.TSVZed
        self.base_dir = base_dir      # directory files are written under
        self.last_update = time.time_ns()
        # The board's finished /messages lists (app.py, BoardLists): one place for each kind of viewer the board has,
        # logged in or not (the default board has no login), made here and never added or removed; each holds that
        # viewer's list (a BoardList) or None. A place is read and set by one item access, so a reader takes no lock;
        # a build holds the build lock of its own place, so a request waits only for a build of its own list.
        self.lists = dict.fromkeys((False,) if slug is None else (True, False))
        self.build_locks = {authed: threading.Lock() for authed in self.lists}
        self.on_bump = on_bump        # called with this state after each move of the clock (app.py: the lists' rebuild)
        # Notified at each move of the clock: a poll that names the clock it drew waits on it (app.py, HeldPolls). One
        # per board, so a change of one board wakes only the polls held on it.
        self.changed = threading.Condition()
        # Set, under `rows`, when the board is deleted (Boards.delete). A post is stored under the same lock (app.py,
        # store_post), so none gets a row in a board that is gone, and its folder is not made again; and the index is
        # compacted under it (app.py, sweep).
        self.deleted = False
        self.rows = threading.Lock()

    def bump(self):
        '''Set the clock to the server's time. A page fetches the list whenever the clock it polls differs from the one
        it drew (scripts.js pollOnce), so a clock set back (the server's own stepped back, or a restart after that)
        still brings every open page the change. The clock is set under `changed`, which every poll held on the board
        is woken by (app.py, HeldPolls): its wait reads the clock under the same lock, so no change is missed. Then
        on_bump, outside it (no lock held across the rebuild's queue), which queues the board's lists for a rebuild.'''
        with self.changed:
            self.last_update = time.time_ns()
            self.changed.notify_all()
        if self.on_bump is not None:
            self.on_bump(self)


# ---------------------------------------------------------------------------
# Board manager — registry + named board states
# ---------------------------------------------------------------------------
REGISTRY_HEADER = ['slug', 'secret', 'perm', 'retention', 'tokens', 'created', 'display']

class Boards:
    def __init__(self, *, boards_dir, registry_file, max_sessions, on_bump=None,
                 index_rewrite_interval=None):
        # index_rewrite_interval: not used. The wpaste command's tests (another repo) pass it, to this version and
        # older ones.
        self.boards_dir = boards_dir
        self.on_bump = on_bump        # given to every board state loaded (BoardState.bump)
        self.max_sessions = int(max_sessions)
        os.makedirs(boards_dir, exist_ok=True)
        self.registry = TSVZ.TSVZed(registry_file, header=REGISTRY_HEADER, verbose=False)
        self._states = {}             # slug -> BoardState
        self._wrong = {}              # slug -> deque: when its last wrong codes came (try_code)
        self._used = {}               # slug -> when it was last used since the start, in ns (note_use)
        # Reentrant: mutators hold it across a read-modify-write AND call the
        # readers below (which also take it).
        self._lock = threading.RLock()

    # --- existence / metadata ---------------------------------------------
    def exists(self, slug):
        with self._lock:
            return slug in self.registry

    def list_boards(self):
        with self._lock:
            return [m for m in (self.meta(s) for s in list(self.registry)) if m]

    def meta(self, slug):
        '''Return {slug, secret, perm, retention, created, display, switches} or None.'''
        with self._lock:
            row = self.registry[slug] if slug in self.registry else None
            if row is None:
                return None
            return {
                'slug': slug,
                'secret': row[1],
                'perm': row[2] if row[2] in PERMS else DEFAULT_PERM,
                'retention': row[3],    # '' = inherit site default, else seconds
                'created': row[5],
                'display': row[6],
                'switches': row[7] if len(row) > 7 else '',     # is_on reads it
            }

    def _write_row(self, slug, *, secret, perm, retention, tokens, created, display, switches=''):
        # tokens is a list[str]; store comma-joined (tokens are url-safe, no commas). TSVZ leaves out an empty last cell.
        self.registry[slug] = [secret, perm, str(retention), ','.join(tokens),
                               str(created), display, switches]

    def _change(self, slug, **fields):
        '''Write a board's row again with `fields` changed; False when there is no such board. Read and written under one
        lock, so that no other change is lost in between.'''
        with self._lock:
            row = self.meta(slug)
            if row:
                self._write_row(**{**row, 'tokens': self._tokens(slug), **fields})
            return bool(row)

    # --- per-board live state ---------------------------------------------
    def state(self, slug):
        '''Lazily load a registered board's BoardState (index + base dir), or
        None if there is no such board. Locked so concurrent first requests
        share one index (two TSVZ writers on one file would lose messages).'''
        with self._lock:
            st = self._states.get(slug)
            if st is None and slug in self.registry:
                base_dir = os.path.join(self.boards_dir, slug)
                os.makedirs(base_dir, exist_ok=True)
                index_file = os.path.join(base_dir, 'index.tsv')
                # Opened here first: a file that can't be written raises, where TSVZ keeps its rows in memory only (a
                # restart then loses them); and one that TSVZ makes it names in the log, a private board's name.
                open(index_file, 'ab').close()
                index = TSVZ.TSVZed(index_file,
                                    header=['id', 'unix_time', 'path', 'type', 'filename'],
                                    verbose=False)
                st = BoardState(slug, index, base_dir, on_bump=self.on_bump)
                self._states[slug] = st
            return st

    def loaded_states(self):
        '''The boards loaded so far, copied with no lock: the stop's signal handler asks too (app.py, HeldPolls.end),
        and must not wait for the registry's lock, which a request thread holds across the load of a board's index from
        disk. dict.copy() is one atomic call (the free-threaded build's too), so the copy is whole. A board that is
        loaded after it has no page yet that polls it.'''
        return list(self._states.copy().values())

    def loaded_state(self, slug):
        '''The board's state when it is loaded, else None; never loads it (state() would make a deleted board's folder
        again).'''
        with self._lock:
            return self._states.get(slug)

    # --- lifecycle ---------------------------------------------------------
    def create(self, slug, display, perm=DEFAULT_PERM, retention='', secret=None):
        '''Atomically register a NEW board and return its TOTP secret, or None if
        a board with this slug already exists. No session yet. Pass `secret` to
        commit a secret already shown to the user as a QR. The display name is
        stored through clean_display (at most DISPLAY_MAX characters). Files found under the name (a registry that
        was lost, a removal that failed) are set aside first: a new board never shows what another one held.'''
        secret = secret or new_secret()
        with self._lock:
            if slug in self.registry:
                return None
            aside = self._set_aside(slug)
            if aside:
                print(f"Board '{slug}' is new, but {self.boards_dir} held a folder of that name: moved to {aside}")
            self._write_row(slug, secret=secret,
                            perm=perm if perm in PERMS else DEFAULT_PERM,
                            retention=retention, tokens=[],
                            created=int(time.time()), display=clean_display(display, slug))
        return secret

    def set_perm(self, slug, perm):
        return perm in PERMS and self._change(slug, perm=perm)

    def set_retention(self, slug, retention):
        return self._change(slug, retention=retention)

    def set_switches(self, slug, on, off):
        '''Turn the features and plugins named in `on` on and those in `off` off; every other stays as it is, though
        another owner changes it at the same moment.'''
        with self._lock:
            meta = self.meta(slug)
            if meta is None:
                return False
            marks = dict.fromkeys(filter(None, meta['switches'].split(',')))        # in order
            for name, wanted in [(name, True) for name in on] + [(name, False) for name in off]:
                mark, differs = (name, wanted) if name in FEATURES else (f'-{name}', not wanted)
                marks.pop(mark, None)
                if differs:
                    marks[mark] = None
            return self._change(slug, switches=','.join(marks))

    def regen_secret(self, slug):
        '''Admin: issue a fresh secret and invalidate every session.'''
        secret = new_secret()
        return secret if self._change(slug, secret=secret, tokens=[]) else None

    def delete(self, slug, unused_since=None):
        '''Remove a board: drop its registry row, live state, and files. With `unused_since` (a time in ns) only when it
        holds no post's file and nobody has used it after that: asked here, once nobody can store a post or begin a
        request on it, as either may have come since the caller looked. Whether it was removed.'''
        with self._lock:
            st = self._states.get(slug)
            with st.rows if st is not None else contextlib.nullcontext():
                if unused_since is not None and (self._used.get(slug, 0) > unused_since or self.holds_files(slug)):
                    return False
                if st is not None:
                    st.deleted = True       # a post being stored has its row by now, or finds the board gone
            if st is not None:
                del self._states[slug]
                # Stop the per-board index's append thread before removing its file,
                # or it errors flushing to a path that no longer exists.
                try:
                    st.index.close()
                except Exception:
                    pass
            # Out of the name's way first: the name can be set up again at once, whatever becomes of the removal. And
            # before its row goes: where the disk refuses, the board stays whole, and is loaded anew when it is next
            # asked for.
            aside = self._set_aside(slug)
            existed = slug in self.registry
            if existed:
                del self.registry[slug]
            self._wrong.pop(slug, None)
            self._used.pop(slug, None)
        if aside:
            shutil.rmtree(aside, ignore_errors=True)
            if os.path.exists(aside):
                print(f"Board '{slug}' is deleted, but some of its files could not be removed: {aside}")
        return existed

    def _set_aside(self, slug):
        '''Move a board's folder to a name no board can have (a slug holds no `~`); its new path, or None when there
        was none.'''
        folder = os.path.join(self.boards_dir, slug)
        if not os.path.isdir(folder):
            return None
        aside = f'{folder}~{time.time_ns()}'
        os.rename(folder, aside)
        return aside

    def holds_files(self, slug):
        '''Whether the board's folder holds a post's file (each is in a folder of its day). Read from the disk; the
        board is not loaded.'''
        try:
            with os.scandir(os.path.join(self.boards_dir, slug)) as entries:
                return any(os.listdir(day.path) for day in entries if day.is_dir())
        except FileNotFoundError:           # never opened, so it has no folder yet (or deleted this moment)
            return False

    # --- use -----------------------------------------------------------------
    def note_use(self, slug):
        '''Somebody uses the board now (app.py, resolve). In memory, and written down by the sweep (app.py, last_uses):
        a full or read-only disk keeps nobody from their board.'''
        with self._lock:
            if slug in self.registry:
                self._used[slug] = time.time_ns()

    def used(self, meta):
        '''When a board was last used, in ns, as far as this process knows: what note_use has noted since the start, and
        never before the board was made (the file of uses may still hold the time of one that had the name before). One
        whose row is damaged there counts as used now, and stays.'''
        made = int(meta['created']) * 10**9 if meta['created'].isdecimal() else time.time_ns()
        return max(self._used.get(meta['slug'], 0), made)

    # --- codes ---------------------------------------------------------------
    def try_code(self, slug, typed, most):
        '''The one place a board's code is tried, for a login and for X-TOTP alike. Gives (right, alone): `right` is None
        for what is no code, and `alone` whether one code is enough today. After `most` wrong ones within a day, from
        anybody, it isn't, and only CODES_IN_A_ROW get in, from anywhere: so nobody is locked out, and nobody guesses.
        (Three codes of a million are right at any moment: ten tries a day, every day for a year, find one with a chance
        of 1.1%.) The code is looked at first, outside the lock that every request takes; the count is then read and
        raised under it in one step, so requests sent side by side get no more tries; nothing takes one off, and what
        is no code is not counted. In memory: a restart forgets it.'''
        meta = self.meta(slug)
        codes = meta and right_code(meta['secret'], typed)
        if codes is None:
            return None, True
        with self._lock:
            if slug not in self.registry:           # deleted meanwhile, and its count with it
                return None, True
            wrong, now = self._wrong.setdefault(slug, deque(maxlen=most)), time.monotonic()
            enough = lambda: len(wrong) < most or now - wrong[0] > DAY
            alone = enough()
            if alone and not codes:
                wrong.append(now)
                if not enough():
                    # Whoever runs the site may have a watcher look for this line: its words stay as they are.
                    print(f"Board '{slug}' was sent {most} wrong codes within a day: it now lets in only "
                          f'{CODES_IN_A_ROW} codes in a row')
            return codes >= (1 if alone else CODES_IN_A_ROW), alone

    # --- sessions / tokens -------------------------------------------------
    def _tokens(self, slug):
        with self._lock:
            row = self.registry[slug] if slug in self.registry else None
            if row is None:
                return []
            return [t for t in row[4].split(',') if t]

    def valid_token(self, slug, token):
        return bool(token) and token in self._tokens(slug)

    def issue_token(self, slug):
        '''Create a new session token, evict the oldest beyond max_sessions,
        persist, and return it. Returns None if the board is gone.'''
        token = secrets.token_urlsafe(18)
        with self._lock:
            tokens = deque([*self._tokens(slug), token], maxlen=self.max_sessions)     # evicts the oldest when full
            self.note_use(slug)
            return token if self._change(slug, tokens=tokens) else None

    def revoke_token(self, slug, token):
        with self._lock:
            self._change(slug, tokens=[t for t in self._tokens(slug) if t != token])
