#!/usr/bin/env python3
from __future__ import annotations     # annotations such as `str | None` stay unevaluated: imports on Python 3.9 too
from flask import (Flask, request, jsonify, render_template, send_file, send_from_directory, abort,
                   session, g, make_response, Response)
from werkzeug.datastructures import FileStorage, MultiDict
from werkzeug.exceptions import ClientDisconnected, HTTPException, InternalServerError, RequestEntityTooLarge
from werkzeug.http import parse_options_header
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.sansio.multipart import Data, Epilogue, Field, File, MultipartDecoder, NeedData
from werkzeug.security import safe_join
from werkzeug.utils import cached_property
from werkzeug.wsgi import get_content_length, wrap_file
from datetime import datetime
from urllib.parse import unquote_plus, unquote_to_bytes
import time
import os
import ast
import base64
import errno
import functools
import io
import re
import shutil
import socket
import struct
import sys
import math
import random
import json
import secrets
import contextlib
import contextvars
import dataclasses
import gc
import gzip
import hashlib
import importlib.abc
import importlib.util
import itertools
import traceback
import mimetypes
import zlib
import tempfile
import threading
import unicodedata
import weakref
import TSVZ
import brotli
import jinja2
#import imghdr
import filetype

from boards import (Boards, BoardState, canonical_slug, clean_display, can,
                    new_secret, valid_secret_form, right_code, provisioning_uri, DAY,
                    PERMS, DEFAULT_PERM, PUBLIC_PERM, FEATURES, is_on)

version = '1.7.0'

# The admin CLI must act on the server's data. The server runs from the app's
# folder (`gunicorn app:app`, the systemd WorkingDirectory), where the config
# file and relative data paths resolve, so run the CLI from there too.
if __name__ == '__main__' and sys.argv[1:2] == ['admin']:
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

# print with flush on
from functools import partial
print = partial(print, flush=True)

# ---------------------------------------------------------------------------
# Configuration
#
# Defaults below can be overridden by a JSON config file. The first file found
# in CONFIG_SEARCH_PATHS wins. Sizes accept plain bytes or human-readable
# strings like "16GB"/"100MB"; durations accept seconds or strings like
# "4h"/"30m". Only keys present in DEFAULT_CONFIG are honored.
# ---------------------------------------------------------------------------
DEFAULT_CONFIG = {
    'BASE_DIR': 'messages/',                        # where default-board files live
    'INDEX_FILE': 'mainIndex.tsv',                  # TSVZ-backed default-board index
    'INDEX_REWRITE_INTERVAL': 3600 * 20,            # how often the server compacts the boards' indexes (s; 0 = never)
    'RETENTION_TIME': '4h',                          # purge entries older than this (0 = never)
    'MAX_CONTENT_LENGTH': '16GB',                    # max accepted upload size
    'HOST': '127.0.0.1',                             # dev server bind host
    'PORT': 5000,                                    # dev server bind port
    'DEBUG': True,                                    # dev server debug mode
    # --- private boards ---
    'BOARDS_DIR': 'boards/',                          # per-board indexes + files
    'REGISTRY_FILE': 'boards.nsv',                    # TSVZ board registry (null-separated)
    'SECRET_KEY': '',                                 # cookie signing key ('' = auto-generate)
    'MAX_SESSIONS': 7,                                # valid cookies kept per board
    'PREFER_SECURE_COOKIES': False,                   # set Secure flag on the session cookie
    'EMPTY_BOARD_LIFE': '31d',                        # an empty board nobody uses for this long goes (0 = never)
    'TOTP_BOARD_MAX_FAILURES': 10,                    # wrong codes per board in a day (try_code)
    'TRUSTED_PROXY_HOPS': 0,                          # # of trusted reverse proxies (0 = none); enables X-Forwarded-*
}

CONFIG_SEARCH_PATHS = [
    'wpaste.config.json',
    os.path.expanduser('~/.wpaste.config.json'),
    os.path.expanduser('~/.config/wpaste/wpaste.config.json'),
    '/etc/wpaste.config.json',
]

_SIZE_UNITS = {'B': 1, 'K': 1024, 'KB': 1024, 'M': 1024**2, 'MB': 1024**2,
               'G': 1024**3, 'GB': 1024**3, 'T': 1024**4, 'TB': 1024**4}
_TIME_UNITS = {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}
_TIME_NAMES = {'s': 'second', 'm': 'minute', 'h': 'hour', 'd': 'day'}

def _amount(number, value):
    '''Sizes and durations are finite and >= 0: a negative retention would
    purge every message at once (0, not -1, means "never").'''
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"expected 0 or more, got {value!r}")
    return int(number)

def parse_size(value):
    '''Accept an int/float of bytes or a string like "16GB"/"100MB"/"512K".'''
    if isinstance(value, (int, float)):
        return _amount(value, value)
    s = str(value).strip().upper()
    for unit in sorted(_SIZE_UNITS, key=len, reverse=True):
        if s.endswith(unit):
            return _amount(float(s[:-len(unit)].strip()) * _SIZE_UNITS[unit], value)
    return _amount(float(s), value)

def parse_duration(value):
    '''Accept an int/float of seconds or a string like "4h"/"30m"/"7d".'''
    if isinstance(value, (int, float)):
        return _amount(value, value)
    s = str(value).strip().lower()
    for unit, mult in _TIME_UNITS.items():
        if s.endswith(unit):
            return _amount(float(s[:-1].strip()) * mult, value)
    return _amount(float(s), value)

def say_duration(seconds):
    '''Seconds as a person says them, in the largest unit that divides them: `31 days`, `36 hours`.'''
    unit = max((unit for unit, size in _TIME_UNITS.items() if seconds % size == 0), key=_TIME_UNITS.get)
    count = seconds // _TIME_UNITS[unit]
    return f"{count} {_TIME_NAMES[unit]}{'' if count == 1 else 's'}"

def _number(least, read=int):
    def rule(value):
        number = read(value)
        if number < least:
            raise ValueError(f'expected {least} or more, got {value!r}')
        return number
    return rule

def _kind(kind, said):
    def rule(value):
        if not isinstance(value, kind):
            raise ValueError(f'expected {said}')        # never the value: SECRET_KEY comes here too
        return value
    return rule

_text, _switch = _kind(str, 'text in quotes'), _kind(bool, 'true or false, without quotes')
# Every key and how its value is read; a ValueError or TypeError refuses it.
CONFIG_RULES = {
    'BASE_DIR': _text, 'INDEX_FILE': _text, 'BOARDS_DIR': _text, 'REGISTRY_FILE': _text, 'HOST': _text,
    'SECRET_KEY': _text,
    'DEBUG': _switch, 'PREFER_SECURE_COOKIES': _switch,
    'RETENTION_TIME': parse_duration, 'INDEX_REWRITE_INTERVAL': parse_duration, 'EMPTY_BOARD_LIFE': parse_duration,
    'MAX_CONTENT_LENGTH': _number(1, parse_size),
    'MAX_SESSIONS': _number(1), 'TOTP_BOARD_MAX_FAILURES': _number(1),
    'TRUSTED_PROXY_HOPS': _number(0), 'PORT': _number(0),
}

def load_config():
    '''The defaults, with the first config file found over them, each value as its rule reads it. A file that is there
    but can't be loaded (a stray comma, a mode this account can't read), or that holds a value its key can't take, stops
    the start: the defaults in its place would delete posts it meant to keep, and end every login. An error, not
    sys.exit: gunicorn starts a worker that exits again without end.'''
    config = dict(DEFAULT_CONFIG)
    source = 'the defaults'
    for path in CONFIG_SEARCH_PATHS:
        if os.path.lexists(path):       # a link to nothing too (a disk that is not mounted): the open says so
            try:
                with open(path) as f:
                    user_config = json.load(f)
                # A key that begins with `_` is a comment, as in the example file.
                unknown = {key for key in user_config if not key.startswith('_')} - set(DEFAULT_CONFIG)
                if unknown:
                    print(f"Ignoring unknown config keys in {path}: {sorted(unknown)}")
                config.update({k: v for k, v in user_config.items() if k in DEFAULT_CONFIG})
                print(f"Loaded config from {path}")
            except (ValueError, TypeError, AttributeError, OSError) as e:
                raise RuntimeError(f"The config file {path} can't be loaded: {e}") from None
            source = path
            break
    for key, rule in CONFIG_RULES.items():
        try:
            config[key] = rule(config[key])
        except (ValueError, TypeError, OverflowError) as e:
            raise RuntimeError(f"{source}: {key}: {e}") from None
    # Deleting a board removes its folder, a folder of BOARDS_DIR: the main board's must not be one of those, nor
    # BOARDS_DIR itself. BOARDS_DIR inside BASE_DIR takes nothing with it.
    folders = [os.path.realpath(config[key]) for key in ('BASE_DIR', 'BOARDS_DIR')]
    if os.path.commonpath(folders) == folders[1]:
        raise RuntimeError(f"{source}: BASE_DIR and BOARDS_DIR must be two folders, BASE_DIR not inside BOARDS_DIR")
    return config

_config = load_config()
BASE_DIR = _config['BASE_DIR']
INDEX_FILE = _config['INDEX_FILE']
INDEX_REWRITE_INTERVAL = _config['INDEX_REWRITE_INTERVAL']
RETENTION_TIME = _config['RETENTION_TIME']      # purge entries older than this (0 = never)
MAX_CONTENT_LENGTH = _config['MAX_CONTENT_LENGTH']
BOARDS_DIR = _config['BOARDS_DIR']
REGISTRY_FILE = _config['REGISTRY_FILE']
MAX_SESSIONS = _config['MAX_SESSIONS']
PREFER_SECURE_COOKIES = _config['PREFER_SECURE_COOKIES']
# How long an empty board that nobody uses stays (sweep). 31 days, as a login lasts (Flask's own default).
EMPTY_BOARD_LIFE = _config['EMPTY_BOARD_LIFE']
TOTP_BOARD_MAX_FAILURES = _config['TOTP_BOARD_MAX_FAILURES']
TRUSTED_PROXY_HOPS = _config['TRUSTED_PROXY_HOPS']


def cannot_write(path, e):
    return RuntimeError(f"{os.path.abspath(path)} can't be written by the server's account ({e.strerror}): what it "
                        f"holds would be gone at the next restart")


def open_for_rows(path):
    '''Make sure TSVZ can write a file, before it opens it: where it can't, it says so once and keeps the rows in
    memory, and a restart forgets every board and every post. An empty file is as good to it as none.'''
    try:
        open(path, 'ab+').close()
    except OSError as e:
        raise cannot_write(path, e) from None
    return path


def _load_existing_secret(path):
    '''Return the stored cookie key, or None if absent/empty/unsafe. A key file
    readable or writable by group/other may already be exposed, so we refuse it
    (and a fresh one is generated, invalidating existing sessions). One that is
    there and can't be read stops the start.'''
    if not os.path.isfile(path):
        return None
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return None
    if mode & 0o077:
        print(f"Warning: {path} has insecure permissions {oct(mode & 0o777)}; "
              f"ignoring it and generating a fresh SECRET_KEY (existing sessions are invalidated).")
        return None
    try:
        with open(path) as f:
            data = f.read().strip()
        return data or None
    except OSError as e:
        raise RuntimeError(f"{os.path.abspath(path)} can't be read by the server's account ({e.strerror}): a new key "
                           f"in its place would end every login") from None

def _persist_secret(path, sk):
    '''Atomically write the key with mode 0o600, replacing any existing file
    (so there is no window where the key sits at the umask default).'''
    tmp = f"{path}.tmp.{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(sk)
            f.flush()
            os.fsync(f.fileno())    # on disk before the rename: a crash leaves the old key or the new, never none
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

def resolve_secret_key(config):
    '''Use the configured SECRET_KEY, or persist a generated one to .wpaste_secret
    so signed session cookies survive restarts; one that can't be written stops the start.'''
    sk = config.get('SECRET_KEY') or ''
    if sk:
        return sk
    secret_path = '.wpaste_secret'
    existing = _load_existing_secret(secret_path)
    if existing:
        return existing
    sk = secrets.token_urlsafe(48)
    try:
        _persist_secret(secret_path, sk)
    except OSError as e:
        raise cannot_write(secret_path, e) from None
    return sk


app = Flask(__name__)
# The most a text post may hold, in bytes of UTF-8: a pasted message or a `text` part over it is stored as a file (a
# paste as <id>.txt), whole, which the page shows by its name with Open and Download. /messages carries every text post
# in full on every change, so this bounds what one post adds to the list; PASTE_MAX (Request bodies) bounds what one
# paste may send, a different job. 64 KiB is the user's pick (2026-12-07, "Lower it (~64 KiB)"). Its twin: the wpaste
# command
# (its own repo) has TEXT_MAX, the same bound: it sends text over it as a file, named `stdin.txt` when it came from
# stdin. Change both together.
TEXT_POST_MAX = 64 * 1024
# The most a picture may have and be shown on the page, in bytes: every visitor's browser fetches and draws a picture that
# comes near the screen, with no tap. One over it is stored as a file, whole, which the page shows by its name with Open and
# Download. Nearly every picture is under it: a phone's photo has 6 to 21 MB, one in a phone's 200-megapixel mode 40 to 57,
# the finest JPEG of a 61-megapixel camera 35 to 52, and a screenshot of a 4K screen, as a PNG, can't have more than 25, or
# about 33 with an alpha channel (reviews' measurements, read 2026-12-26). And up to it the page still answers: while a noise
# picture of 50 MB came and was drawn, the longest that a tap waited was 1 s, of 100 MB 1.3 s and of 200 MB 3 s, against 0.1
# to 0.3 s with none (Chromium 160 and WebKit 27.2, 2026-12-26, a busy host). An SVG is a file whatever its size
# (validate_image).
PICTURE_MAX = 50 * 1024 * 1024
# C0, DEL and C1 control characters: replaced (safe_name) in the name a download is sent under.
CONTROL_CHARS = re.compile(r'[\x00-\x1f\x7f-\x9f]')


def safe_name(name):
    '''A stored name with every control character made `_`: gunicorn refuses a
    header value holding ESC, BEL or DEL.'''
    return CONTROL_CHARS.sub('_', name)


# The Unicode categories a terminal acts on, or that hide things on a line: Cc (controls: ESC, BEL, CR, NUL, DEL and
# the C1 controls, which include CSI), Cf (format characters, such as U+202E, which flips the text after it, and
# U+200B), Cs (a lone surrogate: not text, and print() or an encode to UTF-8 of it raises), Zl and Zp (the line and
# paragraph separators). The spaces (Zs) are not in it: a no-break space, a narrow no-break space (macOS puts
# one before AM/PM in a screenshot's name) and a full-width space are plain text. Co and Cn are not in it either, so a
# character assigned after this Python's Unicode data was made still shows. Three Cf characters are kept, see
# TEXT_SHAPING. A command-line client of this server keeps a copy of this rule (its printable()), and its tests compare
# the two over every code point: change both together.
TERMINAL_UNSAFE = frozenset({'Cc', 'Cf', 'Cs', 'Zl', 'Zp'})
# Cf characters that shape ordinary text and that no terminal acts on: the zero-width non-joiner (Persian, Indic), the
# zero-width joiner (emoji such as a woman technologist, a rainbow flag, a family) and the soft hyphen (web-copied text).
# Replacing them mangled such text. The bidi controls (U+202A-202E, U+2066-2069, U+200E, U+200F) and U+200B stay
# replaced: they reorder or hide what a line shows.
TEXT_SHAPING = frozenset({'\u200c', '\u200d', '\u00ad'})


@functools.lru_cache(maxsize=None)         # one for each `keep` this file uses: three
def terminal_unsafe(keep):
    '''The characters terminal_text replaces, as one compiled class of ranges: made on first use, by asking for every
    code point's category once (0.1 s). The curl view runs it over every text of its board (once for each kept list):
    a class reads a million characters in 13 ms, where asking for each one's category took 140 (2026-12-24).'''
    ranges, last = [], None
    for code in range(sys.maxunicode + 1):
        c = chr(code)
        if unicodedata.category(c) in TERMINAL_UNSAFE and c not in TEXT_SHAPING and c not in keep:
            if last == code - 1:
                ranges[-1][1] = c
            else:
                ranges.append([c, c])
            last = code
    return re.compile('[' + ''.join(f'{re.escape(a)}-{re.escape(b)}' for a, b in ranges) + ']')


def terminal_text(text, keep=''):
    '''Text for a terminal: each character of TERMINAL_UNSAFE made `_`, except
    those in `keep` and TEXT_SHAPING. The one rule for everything this server
    prints to a terminal (the curl view's names and text bodies, `admin list`);
    every call site uses it, so none can differ.'''
    return terminal_unsafe(keep).sub('_', text)


def terminal_name(name):
    '''A stored name for a terminal (the curl view, `admin list`), by the rule
    of terminal_text. safe_name, for a download header, only removes what
    gunicorn refuses: it keeps the name the user sent.'''
    return terminal_text(name)


# ---------------------------------------------------------------------------
# Request bodies
#
# What a client sends takes little memory whatever its size, its framing (a Content-Length or chunks) and its kind.
# Every route but /message reads its body whole, and refuses one over SMALL_BODY_MAX, so only a /message writes to the
# disk, and only one from a visitor who may post on that board (it is refused before its body is read). A /message is
# read a piece at a time into one temp file (PostForm), the pasted text too. A body over its bound is a 413, never cut;
# one that ends before its Content-Length, or before its last chunk, is a 400, never taken as whole.
# ---------------------------------------------------------------------------
# A form of any route but /message: a code, a secret, a setting, or, the largest, the value of a plugin's button, which
# may be a text post's text (TEXT_POST_MAX). Twice that leaves room for the form around it. Werkzeug's reading of a form
# can take 45 times its size in memory: 6 MB here.
SMALL_BODY_MAX = 2 * TEXT_POST_MAX
# The fields of such a form, of either kind: the widest of ours (setup) has three, and a plugin's page may send its own.
# Each costs time as the form is read: a hundred take under 1 ms of CPU (2026-12-25).
SMALL_FORM_FIELDS = 100
# The most one pasted text may hold, and an urlencoded /message as a whole (`curl -d`): the 64 MiB it was before this
# server read its forms itself. A pasted log is a few MB, and anything larger goes as a file.
PASTE_MAX = min(MAX_CONTENT_LENGTH, 64 * 1024**2)
# A body is read this much at a time: Werkzeug's own step.
BODY_PIECE = 64 * 1024
# The header lines of one part of a form, parsed in memory at up to 45 times their size. A browser sends a field's name,
# a file's name (255 characters are at most 1,020 bytes) and a type: under 2 KiB. (Lines that come within one piece of
# the body pass up to 64 KiB more: the bound is on what the decoder keeps from one piece to the next.)
PART_HEADERS_MAX = 16 * 1024
# The parts of one form, of either kind. The most we know of at once is a folder of a thousand files, beside the page's
# own fields; twice that leaves room. Each costs under 2 KB of memory until the request ends, and no file of its own.
FORM_PARTS_MAX = 2000
# A form stays in memory up to this size, then goes to the temp file: Werkzeug's own figure for one file of a form.
SPOOL_MEMORY = 500 * 1024
# What is read of a word that a post is sent with (PostForm.WORDS): a name is stored at most 256 bytes long
# (AUTHOR_MAX characters), and four times that leaves room for the blanks and signs that are taken out of it.
WORD_MAX = 1024


def body_is_left(environ):
    '''Whether the request names a body that was not read to its end.'''
    named = environ.get('CONTENT_LENGTH', '0') not in ('', '0') or 'HTTP_TRANSFER_ENCODING' in environ
    return named and 'wpaste.body_read' not in environ


def body_pieces(limit):
    '''This request's body, up to BODY_PIECE bytes at a time. Its thread waits on the client meanwhile (Transfers).'''
    environ = request.environ
    length = get_content_length(environ)
    if length is not None and length > limit:
        raise RequestEntityTooLarge()
    if length is None and 'wsgi.input_terminated' not in environ:
        return          # no length, and a server that can't tell where the body ends: empty, as Werkzeug reads it
    with waiting_on_client():
        total = 0
        while length is None or total < length:
            try:
                piece = environ['wsgi.input'].read(BODY_PIECE if length is None else min(BODY_PIECE, length - total))
            except Exception:           # the connection broke, or the chunks are malformed or end too soon
                raise ClientDisconnected() from None
            if not piece:
                if length is not None:
                    raise ClientDisconnected()
                break
            total += len(piece)
            if total > limit:
                raise RequestEntityTooLarge()
            yield piece
    environ['wpaste.body_read'] = True


class SmallBodyRequest(app.request_class):
    '''A request whose body, whatever reads it (form, files, data, JSON), is at most SMALL_BODY_MAX and in memory whole
    before any of it is used, and a form of at most SMALL_FORM_FIELDS. /message does not read its body through it
    (PostForm).'''
    max_form_parts = SMALL_FORM_FIELDS          # Werkzeug's bound for a multipart form; it has none for the other kind

    @cached_property
    def stream(self):
        body = b''.join(body_pieces(SMALL_BODY_MAX))
        if self.mimetype == 'application/x-www-form-urlencoded' and body.count(b'&') >= SMALL_FORM_FIELDS:
            raise RequestEntityTooLarge()
        return io.BytesIO(body)


app.request_class = SmallBodyRequest


class FormPart:
    '''One part of a PostForm as a file to read: `size` bytes of the form's temp file, from `start`.'''
    def __init__(self, spool, start, size):
        self.spool, self.start, self.size, self.at = spool, start, size, 0

    def read(self, size=-1):
        left = self.size - self.at
        self.spool.seek(self.start + self.at)
        data = self.spool.read(left if size < 0 else min(size, left))
        self.at += len(data)
        return data

    def seek(self, offset):
        self.at = offset

    def close(self):
        pass            # the temp file goes when the last part does


class PostForm:
    '''The form of a /message, read off the connection into one temp file, so neither its size, nor how many parts it
    has, nor what is in them costs memory or open files. `message` is the pasted text: a str, or a FormPart when it is
    over TEXT_POST_MAX (it will be a file). `files` holds the uploads by field, `words` what the post is sent with beside
    them, by field (WORDS), the first of each and its first WORD_MAX bytes. Every other part is read past, not kept. A
    form that can't be read as one (a part's header that isn't UTF-8, a multipart body that stops short) holds nothing, so
    the post answers "nothing to post". `spool` is that temp file, the caller's, who closes it.'''
    UPLOADS = ('text', 'image', 'video', 'file')
    WORDS = ('name', 'reply')

    def __init__(self, spool):
        self.message = ''
        self.files = MultiDict()
        self.words = {}
        self._pasted = False                    # the first `message` counts, any other is read past
        self._held, self._browser = b'', 'Origin' in request.headers
        self._spool = spool
        kind, options = parse_options_header(request.headers.get('Content-Type'))
        try:
            if kind == 'multipart/form-data':
                self._read_multipart(options.get('boundary', '').encode('ascii'))
            elif kind == 'application/x-www-form-urlencoded':
                self._read_urlencoded()
        except ValueError:
            self.message, self.files = '', MultiDict()
        self.words = {field: data.decode('utf-8', 'replace') for field, data in self.words.items()}

    def _read_multipart(self, boundary):
        decoder = MultipartDecoder(boundary, BODY_PIECE + PART_HEADERS_MAX, max_parts=FORM_PARTS_MAX)
        for piece in itertools.chain(body_pieces(MAX_CONTENT_LENGTH), (None,)):
            decoder.receive_data(piece)
            if piece is not None and decoder.buffer.endswith(b'--' + boundary + b'-'):
                # The form's end, cut between its last two dashes: Werkzeug (3.1.9) would now give the file before it a
                # CR too many. The rest is a few bytes: wait for them.
                continue
            while not isinstance(event := decoder.next_event(), (NeedData, Epilogue)):
                if isinstance(event, (Field, File)):
                    start, done = self._spool.tell(), None      # done: takes the part once whole; None: it is read past
                    field = isinstance(event, Field) and self._takes(event.name)
                    paste = field == 'message'
                    if paste:
                        done = self._take_paste
                    elif isinstance(event, File) and event.name in self.UPLOADS:
                        done = functools.partial(self._take_file, event.name, clean_name(event.filename))
                elif isinstance(event, Data) and field in self.words:
                    self._write(field, event.data)
                elif isinstance(event, Data) and done:
                    if paste:
                        self._write_paste(event.data, last=not event.more_data)
                        if self._spool.tell() - start > PASTE_MAX:
                            raise RequestEntityTooLarge()
                    else:
                        self._spool.write(event.data)
                    if not event.more_data:
                        done(FormPart(self._spool, start, self._spool.tell() - start))

    def _read_urlencoded(self):
        '''name=value&name=value..., `+` a space and %XX a byte. Only `message` and the WORDS mean anything here.'''
        name, ours, held = b'', None, b''       # ours: this pair's field when it counts (_takes); None until its `=` has come
        pairs = 0
        for piece in itertools.chain(body_pieces(PASTE_MAX), (b'&',)):
            for i, run in enumerate(piece.split(b'&')):
                if i:                           # an `&`: the pair before it is whole
                    pairs += 1
                    if pairs > FORM_PARTS_MAX:
                        raise RequestEntityTooLarge()
                    if ours:
                        self._write(ours, unquote_to_bytes(held), last=True)
                    if ours == 'message':
                        self._take_paste(FormPart(self._spool, 0, self._spool.tell()))
                    name, ours, held = b'', None, b''
                if ours is None:
                    before, equals, run = run.partition(b'=')
                    name = (name + before)[:64]         # `message` with every letter as %XX is 21 bytes
                    if not equals:
                        continue
                    ours = self._takes(unquote_plus(name.decode('latin-1')))
                if ours:
                    held += run.replace(b'+', b' ')
                    cut = held.find(b'%', max(0, len(held) - 2))        # an escape that the next piece finishes
                    cut = len(held) if cut < 0 else cut
                    self._write(ours, unquote_to_bytes(held[:cut]))
                    held = held[cut:]

    def _takes(self, field):
        '''The field's name when it counts: the paste or one of the WORDS, the first of each. Else ''.'''
        if field in self.WORDS and field not in self.words:
            self.words[field] = b''
            return field
        return field if field == 'message' and not self._pasted else ''

    def _write(self, field, data, last=False):
        if field == 'message':
            self._write_paste(data, last)
        else:
            self.words[field] += data[:WORD_MAX - len(self.words[field])]

    def _write_paste(self, data, last=False):
        '''A browser sends every line end of a form's field as CR LF, whatever was typed: LF again, before the text is
        measured or stored. (What curl and scripts send is what they mean.) A CR at the end waits for what follows it.'''
        data = self._held + data
        self._held = b'\r' if data.endswith(b'\r') and not last else b''
        self._spool.write(data[:len(data) - len(self._held)].replace(b'\r\n', b'\n' if self._browser else b'\r\n'))

    def _take_file(self, field, name, part):
        self.files.add(field, FileStorage(part, name, field))

    def _take_paste(self, part):
        self._pasted = True
        self.message = part if part.size > TEXT_POST_MAX else part.read().decode('utf-8', 'replace')


# ---------------------------------------------------------------------------
# Plugins: folders and the admin command
#
# A plugin is a folder plugins/<name>/ holding plugin.py, beside app.py (the real path, so a deploy that links app.py
# into another folder still finds the plugins shipped with the code). Present means on; plugins.disabled, in the
# server's working folder (where .wpaste_secret lives), lists the ones turned off, one name per line. `admin plugins`
# is handled here, before anything below opens a store, so it is safe while the server runs: it imports no plugin and
# only edits plugins.disabled, which the server watches.
# ---------------------------------------------------------------------------
PLUGIN_NAME = re.compile(r'[a-z0-9][a-z0-9_-]*')           # fullmatch; the name is the URL segment /p/<name>/
PLUGIN_NAME_RULE = 'a-z, 0-9, - and _, starting with a letter or digit'
PLUGINS_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), 'plugins')   # tests set their own
PLUGINS_DISABLED = 'plugins.disabled'                       # relative: the working folder
EDITOR_AUTOSAVE = re.compile(r'#.*#')                       # fullmatch: Emacs' autosave of a file being edited


def plugin_folders(plugins_dir):
    '''The folders under plugins_dir, sorted, valid names or not, minus those starting with `.` or `_` (a plugin
    being copied in as .name, a shared _lib, __pycache__). [] when plugins_dir is missing.'''
    try:
        entries = os.listdir(plugins_dir)
    except FileNotFoundError:
        return []
    return sorted(e for e in entries if e[:1] not in ('.', '_') and os.path.isdir(os.path.join(plugins_dir, e)))


def read_disabled(path):
    '''The names plugins.disabled lists: each line stripped, blank lines dropped; an empty set when the file is
    missing. Any other OSError is raised. Bytes that aren't UTF-8 read as os.listdir reads them, so a name still matches
    its folder exactly.'''
    try:
        with open(path, encoding='utf-8', errors='surrogateescape') as f:
            text = f.read()
    except FileNotFoundError:
        return set()
    return {line.strip() for line in text.splitlines() if line.strip()}


def write_disabled(path, names):
    '''Write plugins.disabled, sorted, one name per line, by a new file and a rename, so the server never reads half of
    it; the new file is on disk before the rename, so a crash leaves the old list or the new, never an empty one (which
    would turn every plugin on). 0644 whatever the umask: it names plugins, no secret, and the service's account must
    read a file root wrote (mkstemp makes 0600).'''
    fd, tmp = tempfile.mkstemp(prefix='.plugins.disabled.', dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', errors='surrogateescape') as f:
            os.fchmod(f.fileno(), 0o644)
            f.write(''.join(name + '\n' for name in sorted(names)))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


REQUIRES_RULE = 'REQUIRES is not a list of plugin names set at the top level'
REQUIRES_CHANGED = 'REQUIRES changed at import'


def read_requires(plugin_dir):
    '''A plugin's REQUIRES, read from its source, never run: the top-level `REQUIRES = [...]` (or a tuple) of plugin
    names as string literals; none means []. A top-level assignment of anything else raises ValueError (REQUIRES_RULE);
    a SyntaxError passes up. The server and `admin plugins` both read it here, so they can't disagree, and the server
    imports a plugin only after its requirements loaded. Whatever else the plugin does to the name when it runs (`+=`,
    `.append`, an assignment inside an `if`, a star import) only the import can tell: the server then compares the
    module's own REQUIRES with this, and leaves the plugin out when they differ (REQUIRES_CHANGED).'''
    with open(os.path.join(plugin_dir, 'plugin.py'), 'rb') as f:
        tree = ast.parse(f.read(), filename='plugin.py')
    requires = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        if not any(isinstance(t, ast.Name) and t.id == 'REQUIRES' for t in targets):
            continue
        value = node.value
        if not (isinstance(value, (ast.List, ast.Tuple)) and
                all(isinstance(e, ast.Constant) and isinstance(e.value, str) and PLUGIN_NAME.fullmatch(e.value)
                    for e in value.elts)):
            raise ValueError(REQUIRES_RULE)
        requires = [e.value for e in value.elts]
    return requires


def describe_failure(e, folder):
    '''Why a plugin failed to load: the exception and the innermost line of the plugin's own files in its traceback
    (for a SyntaxError, the file and line it names; a part it doesn't name is left out). Never raises: the exception
    is the plugin's own object, and any part of it may fail to say what it is.'''
    try:
        if isinstance(e, SyntaxError):
            name = e.filename if isinstance(e.filename, str) and e.filename else None
            name = os.path.relpath(name, folder) if name and os.path.isabs(name) else name
            where = ' '.join(part for part in (name, None if e.lineno is None else f'line {e.lineno}') if part)
            return f'{type(e).__name__}: {e.msg}' + (f' ({where})' if where else '')
        where = ''
        for frame in traceback.extract_tb(e.__traceback__):
            if frame.filename.startswith(folder + os.sep):
                where = f' ({os.path.relpath(frame.filename, folder)} line {frame.lineno})'
        try:
            message = str(e)
        except BaseException:
            message = '(its message could not be read)'
        return f'{type(e).__name__}: {message}{where}'
    except BaseException:
        return 'an exception that could not be described'


def plan_plugins(plugins_dir, names, disabled):
    '''What can be known of each folder in `names` without importing anything, decided here alone for the server's
    loads and for `admin plugins`, so the two give one answer wherever no import is needed: (fates, requires, order).
    `fates` holds, for each folder that will not be imported, why, as the server's log line and the listing both say
    it; `requires` holds each other one's REQUIRES (read_requires), and `order` names those, each after its
    requirements. A requirement's fate shows in its requirer's as one word: missing (no such plugin folder), off, a
    cycle (both on one), failed (its plugin.py can't be read) or left out (for a reason of its own); the server adds
    failed for a failed import.'''
    fates, words, requires = {}, {}, {}
    for name in names:
        folder = os.path.join(plugins_dir, name)
        if not PLUGIN_NAME.fullmatch(name):
            fates[name], words[name] = f'not a plugin name ({PLUGIN_NAME_RULE})', 'missing'
        elif not os.path.isfile(os.path.join(folder, 'plugin.py')):
            fates[name], words[name] = 'no plugin.py', 'missing'
        elif name in disabled:
            fates[name], words[name] = 'off', 'off'
        else:
            try:
                requires[name] = tuple(read_requires(folder))
            except Exception as e:      # a SyntaxError, REQUIRES_RULE, an unreadable file
                fates[name], words[name] = describe_failure(e, folder), 'failed'
    order, ready, cycle = [], set(), set()

    def settle(name, path):
        '''Whether `name` will be imported; when not, its fate is set (by the caller, when it is on a cycle).'''
        if name in ready:
            return True
        if name in fates:
            return False
        if name in path:
            cycle.update(path[path.index(name):])       # each plugin on the cycle says so
            return False
        for req in requires[name]:
            if not (req in requires and settle(req, path + (name,))):
                word = 'a cycle' if name in cycle else words.get(req, 'missing')
                fates[name], words[name] = f'requires {req}: {word}', 'left out'
                return False
        ready.add(name)
        order.append(name)
        return True

    for name in names:
        if name in requires:
            settle(name, ())
    return fates, requires, order


def is_plugin_folder(plugins_dir, name):
    '''A folder the server would try to load: a valid name, holding plugin.py.'''
    return bool(PLUGIN_NAME.fullmatch(name)) and os.path.isfile(os.path.join(plugins_dir, name, 'plugin.py'))


def run_admin_plugins(argv):
    '''`python app.py admin plugins [list | enable NAME | disable NAME]`. The listing shows what can be seen without
    importing anything; whether a plugin loaded is the server's answer alone, in its log: a trial import here (another
    process, maybe another user and Python) would be a second answer that can disagree.'''
    import argparse
    parser = argparse.ArgumentParser(
        prog='app.py admin plugins',
        description='List plugins, or turn one on or off in plugins.disabled. Safe while the server runs: it picks '
                    'the change up at its next board poll, list or plugin request.')
    sub = parser.add_subparsers(dest='cmd')
    sub.add_parser('list', help='list every plugin folder, on or off, and what is wrong with it that shows without '
                                'running it (the default); an error on import shows only in the server log')
    sub.add_parser('enable', help='turn a plugin on').add_argument('name')
    sub.add_parser('disable', help='turn a plugin off').add_argument('name')
    args = parser.parse_args(argv)

    def say(line, file=sys.stdout):
        print(terminal_text(line, keep='\t'), file=file)

    path = os.path.abspath(PLUGINS_DISABLED)        # named in each reply but a refusal (which names the folder)
    try:
        disabled = read_disabled(path)
    except OSError as e:
        say(f'{path} is unreadable: {e}', file=sys.stderr)
        return 1
    folders = plugin_folders(PLUGINS_DIR)
    plugins = {name for name in folders if is_plugin_folder(PLUGINS_DIR, name)}

    if args.cmd in (None, 'list'):
        fates, _, _ = plan_plugins(PLUGINS_DIR, folders, disabled)     # the reasons the server's log gives
        for name in folders:
            state = '-' if name not in plugins else 'off' if name in disabled else 'on'
            fate = fates.get(name)
            if state == 'off':      # what turning it on would give: the same plan with this one turned on
                fate = plan_plugins(PLUGINS_DIR, folders, disabled - {name})[0].get(name)
                fate = fate and f'if turned on: {fate}'
            say('\t'.join([name, state] + ([fate] if fate else [])))
        for name in sorted(disabled - set(folders)):
            say(f'{name}\t-\tlisted in plugins.disabled, but no such plugin folder')
        say(f"Plugin folders in {PLUGINS_DIR}, turned off in {path}. Whether each plugin loaded is in the server's "
            f"log: one line per reload.")
        return 0

    name, off = args.name, args.cmd == 'disable'
    if name not in plugins and (off or name not in disabled):
        say(f'No plugin folder named {name} in {PLUGINS_DIR}; admin plugins lists them.', file=sys.stderr)
        return 1
    if (name in disabled) == off:
        say(f"{name} is already {'off' if off else 'on'} in {path}")
        return 0
    try:
        write_disabled(path, disabled | {name} if off else disabled - {name})
    except OSError as e:
        say(f'{path} could not be written: {e}', file=sys.stderr)
        return 1
    say(f"{name} is now {'off' if off else 'on'} in {path}; a running server picks it up at its next board poll, "
        f"list or plugin request.")
    return 0


if __name__ == '__main__' and sys.argv[1:3] == ['admin', 'plugins']:
    sys.exit(run_admin_plugins(sys.argv[3:]))

# get_file has several default-board rules (/image, /video, /file, /text); by
# default Werkzeug 308-redirects all but one of them to that one.
app.url_map.redirect_defaults = False
app.config['SECRET_KEY'] = resolve_secret_key(_config)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = PREFER_SECURE_COOKIES
# Only a request that changes the session sends its cookie (a login, a logout; index() marks a logged-in page load, so
# the expiry still counts from the last visit). A browser's tabs share one cookie: with Flask's default, every answer
# re-sent the cookie its request carried, and a poll sent before another tab's login and answered after it wrote the
# old cookie back over the login's.
app.config['SESSION_REFRESH_EACH_REQUEST'] = False

# Behind N trusted reverse proxies, let Werkzeug read from the proxy-appended end
# of the X-Forwarded-* headers how the visitor asked: request.host_url is then the
# site's own address (https, its name), which the curl view prints before each
# file, and request.remote_addr the visitor's. This is the ONLY safe way to read
# either: a raw `XFF.split(',')[0]` returns the client-supplied (spoofable) left
# end. With 0 hops both are as the direct peer asked. The core asks request.remote_addr nowhere; a plugin may.
if TRUSTED_PROXY_HOPS > 0:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=TRUSTED_PROXY_HOPS,
                            x_proto=TRUSTED_PROXY_HOPS, x_host=TRUSTED_PROXY_HOPS)

if not os.path.exists(BASE_DIR):
    os.makedirs(BASE_DIR)
os.makedirs(BOARDS_DIR, exist_ok=True)      # before the registry is opened below: it may lie in this folder


# A post's id, in every version there was; path_in_board leans on its length.
ID_LENGTH, ID_LETTERS = 8, 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz123456789'
POST_ID = re.compile(f'[{ID_LETTERS}]{{{ID_LENGTH}}}')       # fullmatch

def generate_random_id(index, length=ID_LENGTH):
    randStr = ''.join(random.choice(ID_LETTERS) for i in range(length))
    while randStr in index:
        randStr = ''.join(random.choice(ID_LETTERS) for i in range(length))
    return randStr

# Function to validate if file is an image
def validate_image(stream):
    header = stream.read(512)  # 512 bytes should be enough for a header check
    stream.seek(0)  # Reset stream pointer
    # imghdr had been deprecated, use filetype instead
    kind = filetype.guess(header)
    if kind is not None and kind.mime.startswith('image/'):
        return kind.extension
    # filetype (1.2.0) doesn't recognize JPEG XL; sniff its two signatures:
    # naked codestream (FF 0A) and the ISOBMFF container box ('JXL ').
    if header[:2] == b'\xff\x0a' or header[:12] == b'\x00\x00\x00\x0cJXL \x0d\x0a\x87\x0a':
        return 'jxl'
    return None

# The boxes an ISO media file (MP4, MOV, 3GP; `jP  ` is Motion JPEG 2000) may start with, in its bytes 4 to 8.
ISO_MEDIA_BOXES = frozenset({b'ftyp', b'moov', b'mdat', b'wide', b'free', b'skip', b'jP  '})

def looks_like_video(stream):
    '''Whether an upload is a video or a sound by its first bytes: only one that starts as one is kept as a video.
    filetype (1.2.0) misses much of what phones and recorders make: the 3GP, HEVC, AV1 and DASH brands of ISO media, a
    MOV with no `ftyp`, and an MPEG transport stream (a sync byte `G` every 188 bytes, or every 192, four bytes in).'''
    head = stream.read(512)
    stream.seek(0)
    kind = filetype.guess(head)
    return bool(kind is not None and kind.mime.startswith(('video/', 'audio/')) or head[4:8] in ISO_MEDIA_BOXES or
                head[:1] == head[188:189] == b'G' or head[4:5] == head[196:197] == b'G')

def _is_utf8(data):
    try:
        data.decode('utf-8')
        return True
    except UnicodeDecodeError:
        return False

def read_text(path):
    '''A text post's content for display: UTF-8 whatever the locale (bad bytes
    become U+FFFD, so one bad old file can't break the listing), minus one
    leading BOM, which markdown-it doesn't strip and so would show `# Title`
    literally. /text/<id> sends the stored bytes as they are.'''
    with open(path, 'r', encoding='utf-8', errors='replace') as file:
        content = file.read()
    return content[1:] if content.startswith('\ufeff') else content

def delete_file_on_disk(state, message_id):
    '''Remove a message's file from disk. Delete (and retention expiry) means
    the content is gone and the space is back; there is no undo. Only the post's own file is removed (path_in_board):
    where a row names any other path, as a garbled line of an index can, no file is touched. The row is
    read once: the sweep, a list's build and a delete can each remove the same expired row, and a membership check
    followed by a read let the second one raise KeyError (a 500 for a request, a failed sweep of the board); a row
    already gone is not an error.
    True when the row may go: its file is gone, or it names none of its own. False when the file could not be
    removed, and the caller then keeps the row, so that nothing is left on the disk that no board shows.'''
    row = state.index.get(message_id)
    if row is None:
        return True
    file_path = path_in_board(state, row)
    if file_path is None:
        print(f"Message {message_id} names {row[2]!r}, which is no file of its own: no file is removed")
        return True
    try:
        os.remove(file_path)
    except FileNotFoundError:
        print(f"File not found: {file_path}")
    except OSError as e:
        print(f"Could not delete {file_path}, so message {message_id} stays: {e}")
        return False
    return True

def file_is_gone(path):
    '''Whether a post's file is really not there. Any other error (a disk that fails for a moment) says nothing about
    the file: os.path.exists takes it for "gone", which cost healthy posts their rows.'''
    try:
        os.stat(path)
    except (FileNotFoundError, NotADirectoryError, ValueError):     # ValueError: a NUL in it, which no file's path has
        return True
    except OSError:
        pass
    return False


# Default/root board: the original global, public, unowned board.
mainIndex = TSVZ.TSVZed(open_for_rows(INDEX_FILE), header=['id', 'unix_time', 'path', 'type', 'filename'],
                        verbose=False)
# Every move of a board's clock queues its lists for a rebuild (BoardLists.changed); the name is looked up at the
# call, as plugins' on_swap is, since board_lists is made further down (and tests put their own in its place).
default_board = BoardState(None, mainIndex, BASE_DIR, on_bump=lambda state: board_lists.changed(state))

boards = Boards(boards_dir=BOARDS_DIR, registry_file=open_for_rows(REGISTRY_FILE),
                max_sessions=MAX_SESSIONS, on_bump=lambda state: board_lists.changed(state))


# ---------------------------------------------------------------------------
# Plugins: the host
#
# The loaded plugins live in one Registry. A request that uses plugins or polls for them takes it once, through
# plugins.take(), and uses that one throughout. take() first compares a signature of the plugin folders (and of
# plugins.disabled) with the one the registry was loaded from; when they differ, one thread loads every enabled plugin
# afresh into a new Registry and swaps it in with one assignment; the request that won the reload runs the imports
# itself. A thread that finds a reload under way goes on with the registry in place and never waits for an import.
# Each load imports each plugin as a new package (a name unique to that load), through a loader that neither reads nor
# writes bytecode, so nothing from an old version survives, and reads the plugin's functions once, into the Plugin's
# `hooks`: no request reads a plugin module. Every call into plugin code, the import too, goes through guarded().
# ---------------------------------------------------------------------------
PLUGIN_PACKAGE = '_wpaste_plugin_'
# One counter for the process, whichever host loads (the tests make several): a package name is never used twice, so
# a helper a former load left in sys.modules can never answer for a new one.
_plugin_load_ids = itertools.count(1)


class _SourceOnlyLoader(importlib.abc.SourceLoader):
    '''Loads a plugin's .py file from source every time. With no path_stats, SourceLoader.get_code never looks for
    bytecode, so no stale .pyc can stand in for a changed file; and it writes none (with no source mtime it doesn't
    try, and SourceLoader's own set_data writes nothing), so no __pycache__ appears in a plugin folder.'''
    def __init__(self, path):
        self.path = path

    def get_filename(self, fullname):
        return self.path

    def get_data(self, path):
        with open(path, 'rb') as f:
            return f.read()


class _PluginFinder(importlib.abc.MetaPathFinder):
    '''Finds the modules under a plugin's package (`from . import helper`, `from .lib import x`): <folder>/<name>.py
    or <folder>/<name>/__init__.py, through _SourceOnlyLoader. It claims every name under the plugin packages, so no
    other finder can hand a plugin a compiled or cached module instead.'''
    def find_spec(self, fullname, path, target=None):
        if not fullname.startswith(PLUGIN_PACKAGE) or '.' not in fullname or not path:
            return None
        last = fullname.rpartition('.')[2]
        module = os.path.join(path[0], last + '.py')
        if os.path.isfile(module):
            return importlib.util.spec_from_file_location(fullname, module, loader=_SourceOnlyLoader(module))
        package = os.path.join(path[0], last, '__init__.py')
        if os.path.isfile(package):
            return importlib.util.spec_from_file_location(fullname, package, loader=_SourceOnlyLoader(package),
                                                          submodule_search_locations=[os.path.dirname(package)])
        raise ModuleNotFoundError(f'No module named {fullname!r}', name=fullname)


sys.meta_path.insert(0, _PluginFinder())


@dataclasses.dataclass(frozen=True)
class Plugin:
    name: str
    requires: tuple       # as read from the source (read_requires); the module's own, if any, equals it
    hooks: dict           # every callable plugin.py holds once imported, by name: what requests read
    module: object        # the module itself, for the tests and a debugger: no request reads it
    dir: str
    jinja: object         # this plugin's templates/, autoescaped whatever a template's name; Jinja re-reads a change
    switch: str | None    # what Settings calls it, where an owner can turn it off on their board; None: it has no switch


class Registry:
    '''One load of the plugins: never changed once swapped in. `logged` holds the failures already printed in this
    load (log_plugin_failure), so a hook that fails on every post prints one traceback, not one per post.'''
    def __init__(self, load_id, signature, plugins):
        self.load_id = load_id
        self.signature = signature
        self.plugins = plugins        # name -> Plugin, in name order
        self.logged = set()

    def on_board(self, slug):
        '''These plugins as a board has them: without the ones its owner has turned off there. Such a plugin isn't there
        for that board: none of its hooks is asked, for a button, a page or an action.'''
        on = switches_of(slug)
        here = {name: plugin for name, plugin in self.plugins.items() if plugin.switch is None or on(name)}
        if len(here) == len(self.plugins):
            return self
        view = Registry(self.load_id, self.signature, here)
        view.logged = self.logged
        view.load = self              # who holds these holds the load too, which is taken apart once nobody does (_drop_load)
        return view


def _drop_load(prefix, plugins):
    '''A load's finalizer (load() ties it to the Registry): once no request holds that registry any more, the load's
    plugins and modules (every name under `prefix`) are let go, and the collector frees them. `plugins` is the
    registry's own dict: a finalizer runs before the object it watches lets go of what it holds, so the dict is emptied
    here, or this collect would find the load still held and free it only at the next one. A module's functions and its
    namespace hold each other, so only the cycle collector can free a module, and left to its own thresholds it ran no
    full collection in ten reloads of a plugin holding 8 MiB, with an open tab's 12 polls and one list between each:
    the process grew by 8 MiB a reload. With this collect it stayed flat over 30 such reloads, at 2.7 ms a reload
    (median, Python 3.13, 2026-12-07), on a small heap: medians of 2.4 to 2.5 ms in three runs of 60 reloads of the
    shipped plugins, each with 12 polls and one list, in a freshly started app (Python 3.13.18 in a Debian 13
    container: about 35,500 objects tracked by the collector, 40 MiB resident; 2026-12-08). A full collection's time
    grows with the objects the process holds.
    The names are copied by list(), one C call, before they are read: an import on another thread may add a module
    while they are, and a scan of the dict itself then raises RuntimeError, which ended this finalizer before it popped
    anything, so that load stayed for good.'''
    plugins.clear()
    for name in [name for name in list(sys.modules) if name.startswith(prefix)]:
        sys.modules.pop(name, None)
    gc.collect()


def guarded(work, failed):
    '''The one door every call into plugin code goes through: an import, a hook, a viewer's answer, the reading of what
    a hook returned. Gives what work() returns. When it raises anything at all (BaseException: sys.exit() and
    KeyboardInterrupt too), calls failed(e) inside the except clause, so it may format the traceback, and gives None.
    Nothing a plugin raises gets out, nor anything failed() raises: a request goes on whatever a plugin does.'''
    try:
        return work()
    except BaseException as e:
        try:
            failed(e)
        except BaseException:       # a log line that can't be written is no reason to fail the request
            pass
        return None


class PluginHost:
    def __init__(self, plugins_dir, disabled_path, on_swap):
        self.plugins_dir = plugins_dir
        self.disabled_path = disabled_path
        self.on_swap = on_swap
        self._registry = Registry(0, None, {})        # the first check loads
        self._lock = threading.Lock()                  # one reload at a time; only ever tried, never waited for

    def take(self):
        '''The registry in place, after a check for changed plugin files. A request calls it once and uses what it
        returns throughout, so a list build never mixes two versions.'''
        self.check()
        return self._registry

    def current(self):
        '''The registry in place, with no check: what a list build reads (the board's lists are built by a request that
        has just called take(), and by the background rebuild, which never reloads: a plugin whose `buttons` hook
        writes into its own folder would otherwise reload at every rebuild, and its reload would queue the next).'''
        return self._registry

    def signature(self):
        '''(plugins.disabled's stat, the name of every plugin folder, the stat of every file in each validly named
        one, on or off). Every plugin folder's name counts (plugin_folders: not one starting with `.` or `_`), a bad
        one too: the load's log line names it, so one dropped in or renamed reloads, and an operator reads why it is
        left out at once; the files of a bad one don't, since it never loads. Every file counts, not only .py (a plugin
        may read a data file at import), but those in the plugin's own top-level static/ and templates/, which are read
        fresh on every use, so they need no reload, and whose folders are not walked (a reader's library there may
        hold many files, and this runs on every poll); those in __pycache__; and any file or folder whose name starts
        with a dot, as a plugin folder being copied in does, and any file named #...#: an editor's swap or autosave
        file (by default vim writes .plugin.py.swp after 200 typed characters or 4 s idle, Emacs #plugin.py# after 300
        keystrokes or 30 s idle) would otherwise reload the plugins, and move every open board's clock, while someone
        edits.'''
        def stat(path):
            st = os.stat(path)
            return (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        try:
            disabled = stat(self.disabled_path)
        except OSError:
            disabled = None
        files = []
        try:
            names = plugin_folders(self.plugins_dir)
        except OSError:
            names = []
        for name in names:
            if not PLUGIN_NAME.fullmatch(name):
                continue
            folder = os.path.join(self.plugins_dir, name)
            for root, dirs, entries in os.walk(folder):
                dirs[:] = sorted(d for d in dirs if d[:1] != '.' and d != '__pycache__' and
                                 not (root == folder and d in ('static', 'templates')))
                for entry in sorted(e for e in entries if e[:1] != '.' and not EDITOR_AUTOSAVE.fullmatch(e)):
                    path = os.path.join(root, entry)
                    try:
                        files.append((os.path.relpath(path, self.plugins_dir),) + stat(path))
                    except OSError:       # removed since the listing: the next check sees the new state
                        pass
        return (disabled, tuple(names), tuple(files))

    def check(self):
        if self.signature() == self._registry.signature:
            return
        if not self._lock.acquire(blocking=False):     # a reload is under way: go on with the registry in place
            return
        try:
            signature = self.signature()               # another thread may have swapped while this one compared
            if signature == self._registry.signature:
                return
            # The signature taken before the load is the one recorded: a file that changes while the imports run then
            # differs from it, and the next check loads again. The registry replaced here is freed by its finalizer
            # (_drop_load) once no request holds it, here when none does: a request that took it may still be
            # running, and may still import a helper.
            self._registry = self.load(signature)
            # After the swap, never before: a poll that sees the clock move must find the new registry in place.
            self.on_swap()
        finally:
            self._lock.release()

    def load(self, signature):
        '''Load every enabled plugin, requirements first, into a new Registry, and print one line naming what loaded
        and what was skipped, with the reason. The signature is recorded even when a plugin fails, so a broken plugin
        is tried again only after its files change.'''
        load_id = next(_plugin_load_ids)
        try:
            disabled = read_disabled(self.disabled_path)
        except OSError as e:
            print(terminal_text(f'plugins: loaded (none); {PLUGINS_DISABLED} unreadable ({type(e).__name__}: {e})'))
            return Registry(load_id, signature, {})
        try:
            names = plugin_folders(self.plugins_dir)      # a bad name too: plan_plugins says so, as the listing does
        except OSError as e:
            print(terminal_text(f'plugins: loaded (none); {self.plugins_dir} unreadable ({type(e).__name__}: {e})'))
            return Registry(load_id, signature, {})
        position = {name: i for i, name in enumerate(names)}   # keeps package names unique whatever a name holds
        fates, requires, order = plan_plugins(self.plugins_dir, names, disabled)
        loaded, failed = {}, set()
        for name in order:          # each after its requirements
            req = next((req for req in requires[name] if req not in loaded), None)
            if req is not None:     # its import failed, or it was left out for one that failed
                fates[name] = f"requires {req}: {'failed' if req in failed else 'left out'}"
                continue

            def import_failed(e):   # sys.exit() at import, or any other BaseException, leaves the plugin out
                fates[name] = describe_failure(e, os.path.join(self.plugins_dir, name))
                failed.add(name)
            plugin = guarded(lambda: self._import(name, f'{PLUGIN_PACKAGE}{load_id}_{position[name]}', requires[name]),
                             import_failed)
            if plugin is not None:
                loaded[name] = plugin
        plugins = {name: loaded[name] for name in names if name in loaded}
        line = 'plugins: loaded ' + (', '.join(plugins) or '(none)')
        skipped = [f'{name} ({fates[name]})' for name in names if name not in plugins]
        if skipped:
            line += '; skipped ' + ', '.join(skipped)
        print(terminal_text(line))      # one line, whatever an exception's message holds
        registry = Registry(load_id, signature, plugins)
        # Frees this load once no request holds the registry (_drop_load). Not at exit: the process's end frees it.
        weakref.finalize(registry, _drop_load, f'{PLUGIN_PACKAGE}{load_id}_', plugins).atexit = False
        return registry

    def _import(self, name, package, requires):
        '''Import one plugin as `package` and read it once: everything here runs inside load()'s guard, since the
        module, its REQUIRES and its namespace are the plugin's own objects. Like any import, a failed one leaves what
        it imported in sys.modules, under this load's names: nothing reads it again, and it goes with the load
        (_drop_load).'''
        folder = os.path.join(self.plugins_dir, name)
        path = os.path.join(folder, 'plugin.py')
        spec = importlib.util.spec_from_file_location(package, path, loader=_SourceOnlyLoader(path),
                                                      submodule_search_locations=[folder])
        module = importlib.util.module_from_spec(spec)
        sys.modules[package] = module
        spec.loader.exec_module(module)
        namespace = vars(module)        # the module's dict itself: a module-level __getattr__ never runs here
        # The source said `requires` (read_requires), and the server loaded those first; whatever the module did to
        # the name as it ran (`+=`, `.append`, an `if`, a star import) only shows now. A list or tuple equal to it, or
        # no REQUIRES at all, keeps it; anything else leaves the plugin out, never loaded with requirements it lacks.
        if 'REQUIRES' in namespace:
            held = namespace['REQUIRES']
            if type(held) not in (list, tuple) or tuple(held) != requires:
                raise ValueError(REQUIRES_CHANGED)
        hooks = {key: value for key, value in namespace.items() if callable(value)}
        # Made per load, so a template a former version left in Jinja's cache is never used; Flask's own environment
        # never re-reads a template outside debug. Made even with no templates/ yet: render() then raises
        # TemplateNotFound, as for a missing template, and a templates/ added later is found.
        jinja = jinja2.Environment(loader=jinja2.FileSystemLoader(os.path.join(folder, 'templates')), autoescape=True)
        # What puts buttons on posts can be turned off on a board, by the words its SWITCH gives, else by its name. A viewer
        # puts none there itself: its board turns off the plugin that asks it (preview). A feature's name is the feature's.
        switch, said = None, namespace.get('SWITCH')
        if 'buttons' in hooks and name not in FEATURES:
            switch = said if isinstance(said, str) and said.strip() else name
        return Plugin(name, requires, hooks, module, folder, jinja, switch)


plugins = PluginHost(PLUGINS_DIR, PLUGINS_DISABLED, on_swap=lambda: bump_loaded_boards())


# ---------------------------------------------------------------------------
# Auth / permission helpers
# ---------------------------------------------------------------------------
@app.before_request
def only_our_script_writes():
    '''A POST acts with the visitor's logins and address, so in a browser it must come from this site's own script. One
    that carries a cookie or an Origin comes from a browser, and there only a script of this site can add a header: a
    form can't, nor anything a browser sends by itself, and another site's script is not allowed to (the browser asks
    first, and this server doesn't say yes). curl and scripts send neither.'''
    headers = request.headers
    if request.method == 'POST' and ('Cookie' in headers or 'Origin' in headers) and 'X-Wpaste' not in headers:
        return jsonify({"success": False,
                        "error": "Refused: not sent by the board's own page. If it was, reload the page."}), 403


def _set_session(slug, token):
    b = dict(session.get('b') or {})
    b[slug] = token
    session['b'] = b
    session.permanent = True

def _clear_session(slug):
    b = dict(session.get('b') or {})
    if slug in b:
        del b[slug]
        session['b'] = b

def session_authed(slug):
    '''Does this request carry a valid session token for `slug` (a login made on the page)?'''
    token = (session.get('b') or {}).get(slug)
    return bool(token and boards.valid_token(slug, token))

def board_authed(slug, anew=False):
    '''Cached per-request: is this request authenticated for `slug`?
    True if it carries a valid session token OR a valid live TOTP code in X-TOTP
    (the stateless headless path, which does not consume a session slot).
    With `anew` the session is looked at again: it may have ended since. A code is tried once a request, whoever asks: a
    second try would count a wrong one twice, and one that has run out since as wrong.'''
    cache, codes = g.setdefault('_authed', {}), g.setdefault('_codes', {})
    if anew or slug not in cache:
        authed = session_authed(slug)
        # A code is read from the header or the form only, and here from the header alone: who may post is judged without
        # the body.
        code = request.headers.get('X-TOTP')
        if not authed and code:
            if slug not in codes:
                codes[slug] = boards.try_code(slug, code, TOTP_BOARD_MAX_FAILURES)[0] is True
            authed = codes[slug]
        cache[slug] = authed
    return cache[slug]

def _deny(perm):
    '''Abort with a machine-readable 401 so the client knows to prompt for TOTP.'''
    abort(make_response(jsonify({'success': False, 'auth_required': True, 'perm': perm}), 401))

def resolve(slug, action, anew=False):
    '''Resolve a board and enforce `action` permission. Returns
    (BoardState, perm, authed). Aborts 404/401 on failure.

    slug is None for the default/root board (public, unowned, no admin actions).
    `anew`: the session is looked at again (board_authed), for a request that has waited since it was.
    '''
    if slug is None:
        if action == 'admin':
            abort(404)
        return default_board, PUBLIC_PERM, False
    cslug = canonical_slug(slug)
    m = boards.meta(cslug) if cslug else None
    if m is None:
        abort(404)
    perm = m['perm']
    authed = board_authed(cslug, anew)
    if not can(perm, action, authed):
        _deny(perm)
    # What counts as a use of the board (sweep): whatever is logged in, an open page's poll too, and whatever does more
    # than read. So a post counts from the start of its upload; a stranger's look never does, nor does /access, which
    # the page asks for every board of its list. Noted before the board is loaded: from here on the sweep leaves it.
    if authed or action != 'read':
        boards.note_use(cslug)
    state = boards.state(cslug)
    if state is None:                 # deleted while this request was in flight
        abort(404)
    return state, perm, authed

def switches_of(slug):
    '''A board's switches as a function: whether the feature or plugin of a name is on there (is_on). The public board has
    no owner: every feature is off and every plugin on.'''
    meta = boards.meta(slug) if slug else None
    return functools.partial(is_on, meta['switches'] if meta else '')

def board_retention(slug):
    '''Resolve a board's retention (seconds; 0 = never purge).'''
    if slug is None:
        return RETENTION_TIME
    m = boards.meta(slug)
    if not m or m['retention'] in ('', None):
        return RETENTION_TIME
    try:
        return parse_duration(m['retention'])
    except (ValueError, TypeError):
        return RETENTION_TIME

def _purge(state, message_id):
    '''Delete one post, its file and then its row (no permission check). False when the file could not be removed: then
    the row stays and no clock moves (each rebuild would purge, and move the clock, again). The `in` before the `del`,
    here and in the delete route, does no harm: TSVZ's `del` of a key already gone is quiet (read in 5.21, the floor
    requirements.txt sets: quiet too when the key goes between its own look and its delete).'''
    if message_id in state.index:
        if not delete_file_on_disk(state, message_id):
            return False
        del state.index[message_id]
        state.bump()
    return True

def _stale(row, retention, now):
    '''True if a message row is due for purging: older than `retention`
    (0 = never), or blank — a tombstone written by TSVZ < 3.39 (`<sep>`
    fillers) reloads as an empty row, and purging it writes a proper one.'''
    try:
        unix_time = float(row[1])
    except (ValueError, TypeError, IndexError):
        return True
    return bool(retention) and now - unix_time > retention

def live_rows(state):
    '''Return a board's live messages as [(unix_time, id, row)], newest first,
    purging the stale ones and any whose file is gone.'''
    retention = board_retention(state.slug)
    now = time.time()
    rows, stale = [], []
    # Iterate over a snapshot of the keys so a concurrent POST/delete cannot mutate the index mid-iteration. A row is
    # read once, by `get`, never checked and then read: a delete or a purge by another thread between the two raised
    # KeyError (a 500 for a list, a failed sweep of the board, which skipped its other rows).
    for mid in list(state.index):
        row = state.index.get(mid)
        if row is None:
            continue
        if _stale(row, retention, now) or file_is_gone(row[2]):
            stale.append(mid)
            continue
        rows.append((float(row[1]), mid, row))
    for mid in stale:
        _purge(state, mid)
    rows.sort(reverse=True)
    return rows


# ---------------------------------------------------------------------------
# Background sweep: retention holds even on boards nobody opens.
# ---------------------------------------------------------------------------
SWEEP_INTERVAL = 60   # seconds

def remove_old_days(state):
    '''Remove the folders of days whose every post has expired: what is left in one has no row (the server was killed in
    the middle of an upload). A day more than the retention, as a post copied across midnight lies in the folder of the
    day before. Decided by the folder's name alone: an index that can't be read must cost no file. BOARDS_DIR may lie in
    the main board's folder: a folder that is it, or holds it, is no day's, whatever its name.'''
    retention = board_retention(state.slug)
    for day in os.listdir(state.base_dir) if retention else ():
        with contextlib.suppress(ValueError):           # not a day's folder
            if time.time() - datetime.strptime(day, '%Y-%m-%d').timestamp() > retention + 2 * DAY:
                folder = os.path.join(os.path.realpath(state.base_dir), day)
                if os.path.commonpath([folder, os.path.realpath(BOARDS_DIR)]) != folder:
                    shutil.rmtree(folder, ignore_errors=True)


def compact(index):
    '''Write a board's index file anew without the lines of deleted posts, when it holds any. Its rows can be read, set
    and deleted meanwhile; what is set or deleted goes into the file after it. Where the file can't be written, TSVZ
    says so, holds every row and tries again by itself. Never the registry's file: a rewrite goes over a file in place,
    and a crash in it can lose a line; a board's posts live for hours, a board's secret for good.'''
    if index.dirty:
        index.rewrite(force=True)

USES = '.used'      # in BOARDS_DIR. No board's name holds a dot.

def last_uses(now, listed):
    '''When each of the `listed` boards was last used, in ns: by what the last sweep wrote down and what is known since
    (Boards.used). It is all written down anew here, as [now, {board: last use}], in a file that takes the old one's
    place, so it outlives a restart, whoever owns the old one. A board that the file doesn't name counts as used now,
    and so does every board when the file can't be gone by: missing, unreadable, or written more than a day from now in
    either direction (the first start with this rule, a server that was off for weeks, an old backup, a clock that was
    or is wrong). {} when it can't be written: no board goes, and the old file is taken away, as a restart would go by
    it without the uses noted since; a missing one counts every board from then.'''
    path, told = os.path.join(BOARDS_DIR, USES), {}
    with contextlib.suppress(Exception):        # whatever is wrong with it, it says nothing
        with open(path) as f:
            written, saved = json.load(f)
        if abs(now - written) < DAY * 10**9:
            told = {m['slug']: int(saved[m['slug']]) for m in listed if m['slug'] in saved}
    try:
        uses = {m['slug']: max(told.get(m['slug'], now), boards.used(m)) for m in listed}
        with open(f'{path}.new', 'w') as f:
            json.dump([now, uses], f)
        os.replace(f'{path}.new', path)
    except Exception as e:      # caught whole: whatever stops this, the sweep goes on to every board's retention
        # Never the error's own text: it may quote a cell of the registry, whose rows hold secrets.
        why = getattr(e, 'strerror', None) or type(e).__name__
        print(f"No empty board is removed while {path} can't be written: {why}")
        with contextlib.suppress(OSError):
            os.remove(path)
        return {}
    return uses

def sweep(compacting=False):
    '''Purge what has expired on every board. A board that nobody has opened since the start is loaded (for good: a
    thread, and its index in memory) only when it may have something to purge: a retention, and a post's file in its
    folder. So a board that was made and never used costs its row in the registry and its entry in the file of uses,
    until it goes. Each board is on its own: one that can't be loaded or read stops no other's retention. With
    `compacting`, the index of each of these boards is compacted too (compact).
    Then a named board that holds no post's file and that nobody has used for EMPTY_BOARD_LIFE is removed, for good:
    never on a doubt (last_uses).'''
    # One reading of the clock, which everything is judged and written by: a clock that is put right while a sweep runs
    # removes no board.
    now, listed, removed = time.time_ns(), boards.list_boards(), 0
    uses = last_uses(now, listed) if EMPTY_BOARD_LIFE else {}
    unused_since = now - EMPTY_BOARD_LIFE * 10**9
    for slug in [None] + [m['slug'] for m in listed]:
        try:
            state = default_board if slug is None else boards.loaded_state(slug)
            if state is None and board_retention(slug) and boards.holds_files(slug):
                state = boards.state(slug)
            if state is not None:           # None: nothing to purge, or deleted since the listing
                live_rows(state)
                remove_old_days(state)
                if compacting:
                    with state.rows:        # against Boards.delete: a deleted board's index is not written again
                        if not state.deleted:
                            compact(state.index)
            if uses.get(slug, now) < unused_since and not boards.holds_files(slug):
                state = boards.loaded_state(slug)
                try:
                    removed += boards.delete(slug, unused_since)
                finally:
                    if state is not None and state.deleted:
                        state.bump()            # a poll held on it answers now
        except Exception as e:
            print(f"Sweep of board {slug or '(default)'} failed: {e}")
    if removed:
        print(f"Removed {'1 board that was' if removed == 1 else f'{removed} boards that were'} empty and unused for "
              f"{say_duration(EMPTY_BOARD_LIFE)}")

def _sweep_loop():
    '''A sweep every minute. The first one compacts, and then one every INDEX_REWRITE_INTERVAL (0: none does), by a
    clock of its own: counted from an index's last change, one that changes all the time would never be compacted. Here
    and not where a board is opened: a request that opens one holds the registry's lock, and every other waits for it
    (3,000 posts and 10,000 deleted ones: 100 ms to open, 60 to 80 to compact, 2026-12-26).'''
    due = time.monotonic()
    while True:
        compacting = INDEX_REWRITE_INTERVAL > 0 and time.monotonic() >= due
        if compacting:
            due = time.monotonic() + INDEX_REWRITE_INTERVAL
        try:
            sweep(compacting)
        except Exception as e:
            print(f"Sweep failed: {e}")
        time.sleep(SWEEP_INTERVAL)

_background_started = threading.Lock()   # acquired once, by whoever starts the background threads

@app.before_request
def start_background():
    # Started with the server by gunicorn.conf.py's hook, so retention holds from the start on; under flask run and
    # python app.py by the first request, so that only the serving process sweeps and rebuilds lists (never the debug
    # reloader's parent or the admin CLI).
    if _background_started.acquire(blocking=False):
        threading.Thread(target=_sweep_loop, name='wpaste-sweep', daemon=True).start()
        threading.Thread(target=board_lists.run, name='wpaste-lists', daemon=True).start()


# ---------------------------------------------------------------------------
# curl / plaintext
# ---------------------------------------------------------------------------
def wants_plaintext(req):
    ua = (req.headers.get('User-Agent') or '').lower()
    return any(tok in ua for tok in ('curl', 'wget', 'libcurl', 'httpie'))

def render_plaintext(slug):
    '''Terminal-friendly board dump for curl/wget on the front page, printed from the board's kept list (BoardLists).'''
    base = request.host_url.rstrip('/')
    if len(base) > 267:     # `https://`, a host name (253 characters at most) and a port. It is the request's own word,
        abort(400)          # and is printed beside every file of the board
    if slug is not None:
        if not boards.exists(slug):
            return (f"Board '{slug}' does not exist.\n"
                    f"Create it: POST to {base}/b/{slug}/setup with the form fields secret (32 characters of A-Z and 2-7)\n"
                    f"and code (that secret's current 6-digit TOTP code).\n")
        m = boards.meta(slug)
        if not can(m['perm'], 'read', board_authed(slug)):
            return (f"Board '{terminal_name(m['display'])}' is private.\n"
                    f"Read it: curl -H 'X-TOTP: <code>' {base}/b/{slug}\n")
    state, _, authed = resolve(slug, 'read')
    pieces, address = list_for_visitor(slug, state, authed).plain(), base.encode()
    if sum(map(len, pieces)) + len(address) * (len(pieces) - 1) <= ANSWER_IN_MEMORY:
        return address.join(pieces)
    # A long view is not joined in memory for each request: count_a_long_answer writes its pieces to the file it goes from.
    view = [address] * (2 * len(pieces) - 1)
    view[::2] = pieces
    return view


def board_fields(slug, perm, authed):
    '''A board's state as the page draws it (the strip, the compose box, Delete all, Settings): what /messages
    answers beside the messages, and what a named board's page carries for scripts.js. The retention, and the features its
    owner has turned on (there only when there is one), go only to a visitor who can read the board, as /messages would
    answer them; anyone else learns no more than /access tells.'''
    meta = boards.meta(slug) if slug else None
    fields = {"board": slug, "perm": perm, "authed": authed,
              "display": (meta['display'] if meta else None),
              "retention": (meta['retention'] if meta and can(perm, 'read', authed) else None)}
    features = [name for name in FEATURES if meta and is_on(meta['switches'], name)]
    if features and can(perm, 'read', authed):
        fields["features"] = features
    return fields


# ---------------------------------------------------------------------------
# Routes — front page + favicon
# ---------------------------------------------------------------------------
# What the page takes away from every post drawn in it, whatever render.js's `sanitize` let through (each is enough
# without the other):
#   script-src 'self'       only a script file of this site runs: none written into the page, no `on...=` attribute, no
#                           `javascript:` address. No post is sent as one (JAVASCRIPT_TYPES). The page's own are files
#                           too (static/js), and its buttons get what they do there.
#   form-action 'none'      the browser sends no form, to the board or anywhere else. The page's own forms are read by
#                           scripts.js, which stops the browser's send and sends by fetch.
#   base-uri 'none'         no <base> turns the page's relative addresses to another site.
#   frame-ancestors 'self'  no other site shows the board in a frame, unseen over a page of its own, to take the clicks.
# The template's two forms are `method="dialog"`, which outside a <dialog> sends nothing and starts no navigation: a
# Send or Enter before scripts.js has run keeps what was typed (a send the policy refuses had Chromium cancel the
# script's load, and the page stayed without it until a reload).
PAGE_CSP = "script-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'"


@app.route('/', defaults={'slug': None})
@app.route('/b/<slug>')
def index(slug):
    cslug = canonical_slug(slug) if slug else None
    if slug and cslug is None:
        abort(404)
    if session.get('b'):
        # A logged-in page load sends the cookie again, so its expiry counts from the last visit (a logged-in board's tab
        # left open asks for its page once a day: scripts.js). Polls never send it (SESSION_REFRESH_EACH_REQUEST): one
        # is often in flight across a login, and would write the old cookie over the login's. A page load seldom is (that
        # daily one can be, rarely), and the navigation after a setup or a login elsewhere goes out after its answer.
        # Without the logins that have ended: a browser takes 4 KB of cookie, some 60 of them.
        session['b'] = {board: token for board, token in session['b'].items() if boards.valid_token(board, token)}
    if wants_plaintext(request):
        response = Response(render_plaintext(cslug), mimetype='text/plain')     # Werkzeug adds the charset
        response.content_length = response.calculate_content_length()
        return response
    m = boards.meta(cslug) if cslug else None
    if cslug is None:
        perm, authed = PUBLIC_PERM, False
    elif m:
        # Logged in by the session alone: the page's polls carry only its cookie, so that is what they will answer.
        perm, authed = m['perm'], session_authed(cslug)
    else:
        # A board that doesn't exist is drawn as private and logged out, as scripts.js starts without a state, and
        # with no locked panel: its poll answers 404, not 401.
        perm, authed = 'private', False
    # The template draws the board's strip, compose box, Delete all and locked panel from these, by the server's own
    # matrix, so the first frame is already right; scripts.js then draws the same from data-board-state, a named
    # board's fields as /messages answers them.
    board_state = board_fields(cslug, perm, authed) if m else None
    page = render_template('index.html', board=(cslug or ''), version=version, secure_cookies=PREFER_SECURE_COOKIES,
                           board_state=board_state, features=(board_state or {}).get('features', ()),
                           author_max=AUTHOR_MAX, reactions=REACTIONS,
                           empty_board_life=EMPTY_BOARD_LIFE and say_duration(EMPTY_BOARD_LIFE),
                           display=((m and m['display']) or cslug), perm=perm, authed=authed,
                           can_post=can(perm, 'post', authed), can_delete=can(perm, 'delete', authed),
                           locked=bool(m) and not can(perm, 'read', authed),
                           wait=(WAIT_MAX if held_polls.slots else 0))
    return Response(page, headers={'Content-Security-Policy': PAGE_CSP})

@app.route('/favicon.ico')
def favicon():
    return app.send_static_file('favicon.ico')


# ---------------------------------------------------------------------------
# The page's static files: named by their content, kept while it holds
# ---------------------------------------------------------------------------
# A static file's version is the first 12 hex digits of the SHA-256 of its bytes: 48 bits, so the chance that a change
# leaves a file its version (and browsers their old copy) is 1 in 2.8e14. Made each time a URL is built, never kept:
# the ten files the page links take 0.16 ms together (measured 2026-12-12), so no URL goes stale when a deploy
# changes a file. A request is judged by the bytes it sends, in one read (cache_versioned_static, in Compression
# below: its answer runs before the gzip).
STATIC_VERSION_LENGTH = 12
# A year: the bytes under a versioned URL never change, so a copy may live as long as a browser keeps anything; a year
# is the furthest ahead RFC 2616 let a server date a response's expiry (14.21), and what such files are commonly given.
STATIC_MAX_AGE = 365 * 24 * 3600


def static_version(filename):
    '''The version of a file of wpaste's own static/ folder, from its bytes; None when the name is no file there (or
    it can't be read), so its URL goes without one and is served as before.'''
    path = safe_join(app.static_folder, filename)
    if path is None or not os.path.isfile(path):
        return None
    try:
        with open(path, 'rb') as f:
            return hashlib.sha256(f.read()).hexdigest()[:STATIC_VERSION_LENGTH]
    except OSError:
        return None


@app.url_defaults
def version_static_urls(endpoint, values):
    '''url_for('static', filename=...) names the file by its version (?v=): the page asks for each version once, and a
    changed file gets a new URL. Only wpaste's own static/ (a plugin's files are named by path alone: the EPUB reader's
    modules import each other by relative paths).'''
    if endpoint == 'static' and 'v' not in values:
        version = static_version(values.get('filename', ''))
        if version:
            values['v'] = version


# ---------------------------------------------------------------------------
# The board's list, kept until it changes
#
# A board's /messages answer is built after a change of the board (changes made before the rebuild runs are one build; a
# request that finds its list missing or out of date builds it) and kept, with its compressed copies, in state.lists,
# one for each kind of viewer the board has (logged in or not): beside the board, the answer depends only on the
# viewer's login and on the board's permission and retention (board_fields; action buttons by can(perm, 'post',
# authed)), and those are the board's, which the clock covers (a settings change moves it). The curl view is printed
# from the same list (render_plaintext).
#
# One rule holds a list together: the clock is read first. A build reads the board's clock, then everything the list
# depends on: the permission, the plugins, the posts (build_list). Every change writes first and moves the clock after
# (a post, a delete, settings, a login or the logout of a live session, a plugin reload, a plugin action, a purge). So a
# list never carries a clock newer than anything in it: one that holds something from before a change carries a clock
# from before it too, and a page that draws it fetches again at its next poll. A kept list is current while its clock is
# the board's and none of its posts has expired (list_is_current). Nothing is ever invalidated by hand, and nothing
# remembers who asked: every change rebuilds the list of every kind of viewer that may read the board (BoardLists).
#
# One build serves everyone who waits for it. A build takes nothing from who asked: it is made for its place, whoever
# makes it, one at a time (the build lock of its place, state.build_locks). So a request that finds its list out of date
# takes any that was begun after it came, whatever has changed since: it holds all that a list of the request's own
# would. The request waits for the build in flight and, as a rule, for one more, however many wait and however often the
# board changes (what was seen, not a promise: the lock is not fair, and one that loses it to a later request waits
# again); and never for another viewer's list. What a request may see can change while it waits, so it asks resolve
# again once it has its list, and its answer is what that allows (list_for_visitor).
#
# A list is built with an app context and no request, wherever it is built, so a plugin's buttons can't depend on who
# asked (README, the plugin contract), and it is built with the plugins in place: a request that shows buttons has taken
# them just before (get_messages); the curl view, which shows none, and the background rebuild never reload them.
# ---------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class BoardList:
    '''One finished /messages answer of a board, for one kind of viewer, as built: never changed.'''
    begun: float                  # time.monotonic() before anything it was built from was read, its clock too
    clock: int                    # the board's clock, read before anything the list was built from (its last_update)
    fresh_until: float            # time.time() past which a post in it may have expired (math.inf: none can)
    answer: dict                  # the whole answer, as it goes out as JSON
    body: bytes                   # the answer as JSON (list_json)
    ends: tuple                   # ends[n]: where in body its first n posts end (list_body)
    br: bytes | None              # body as brotli (BROTLI_QUALITY), or None under COMPRESS_MIN
    lock: threading.Lock = dataclasses.field(default_factory=threading.Lock)     # for what is made when first asked for

    def gz(self):
        '''body gzipped: made when a request first asks for it, once however many ask at once. Browsers take the brotli
        over HTTPS, and the gzip was a sixth to a fifth of a build's CPU time (measured 2026-12-25).'''
        with self.lock:
            return self._gz

    @cached_property
    def _gz(self):
        return gzip_body(self.body)

    def plain(self):
        '''The curl view of this list, made as the gzip is: cut where the server's address stands, which is each
        request's own (address.join(pieces)). Bytes, so that a request copies the view once.'''
        with self.lock:
            return self._plain

    @cached_property
    def _plain(self):
        slug, perm = self.answer['board'], self.answer['perm']
        title = 'wpaste — public board'
        if slug:
            title = f"wpaste — board '{terminal_name(self.answer['display'])}' ({perm})"
        pieces, lines = [], [title, '=' * len(title)]
        if not self.answer['messages'] and self.fresh_until:        # 0: it has posts, and none of them could be read
            lines.append('(empty)')
        for post in self.answer['messages']:
            ts = datetime.fromtimestamp(post['timestamp']).strftime('%Y-%m-%d %H:%M:%S')
            if post['type'] == 'text':
                # read_text has read CR and CRLF as newlines; newline and tab stay, and the rest is held to the same
                # rule as a name. /text/<id> still sends the stored bytes.
                lines += [f"[{ts}] {post['id']} text", terminal_text(post['content'], keep='\n\t').rstrip('\n')]
            else:
                pieces.append('\n'.join([*lines, f"[{ts}] {post['id']} {post['type']}  "]))     # the address is next
                lines = [f"{post['content']}  ({terminal_name(post['filename'])})"]
            lines.append('-' * 60)
        auth_hint = "  -H 'X-TOTP: <code>'" if slug else ''
        pieces.append('\n'.join([*lines, '', f'post: curl -d "message=hello"{auth_hint} ']))     # and here
        pieces.append(f'/b/{slug}/message\n' if slug else '/message\n')
        return [piece.encode() for piece in pieces]


# Quality 9: on a copy of the largest live board's list (UTF-8 JSON, 716 KB) it gave 215,774 bytes in 23 ms, against
# quality 11's 199,013 in 686 ms and gzip-6's 257,304 in 16 ms (in memory, host load average 9 to 14, 2026-12-12):
# 8% more bytes than 11 for a thirtieth of the time, which a request that builds its list itself would wait for, so it
# is made in the build, and every kept list has it at once. It is 16% fewer bytes than the gzip of the same list, and
# 26% fewer than the gzip of the ASCII JSON the list went out as before (290,583). Only the whole list: a short one
# (?limit) and every other answer stay gzip.
BROTLI_QUALITY = 9


# A surrogate code point (U+D800 to U+DFFF: a Python string holds a character past U+FFFF as one code point, so a
# surrogate in it is a lone one) can't be written as UTF-8, and a plugin's button label or a file name may hold one:
# list_json writes each as the \uXXXX escape ensure_ascii writes (lowercase hex), so one odd string never fails the
# whole list and the JSON value is the same.
LONE_SURROGATE = re.compile('[\ud800-\udfff]')


def list_json(answer):
    '''The list's JSON as UTF-8: jsonify's JSON value (sorted keys, compact, a newline at the end), with every
    character past ASCII written as itself, not as an escape, but a lone surrogate (LONE_SURROGATE). The largest live
    board's list was 43% smaller so, and its gzip 11% smaller and 10 ms faster to make (measured 2026-12-12 on a copy of
    that list: 1,251,948 to 715,926 bytes; gzip-6 290,583 bytes in 26 ms to 257,304 in 16). Every other JSON answer
    keeps jsonify's ASCII.'''
    text = json.dumps(answer, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n'
    return LONE_SURROGATE.sub(lambda m: f'\\u{ord(m.group()):04x}', text).encode('utf-8')


def list_body(answer):
    '''list_json(answer), made a post at a time, and where in it the first 0, 1, 2... posts end: a short list is cut
    out of it (short_list_response).'''
    # This key stands nowhere else in the text: inside a string, JSON writes a quote as \\".
    head, key, tail = list_json({**answer, 'messages': []}).partition(b'"messages":[')
    posts, ends = [list_json(post)[:-1] for post in answer['messages']], [len(head) + len(key)]
    for i, post in enumerate(posts):
        ends.append(ends[-1] + bool(i) + len(post))         # a comma before each but the first
    return head + key + b','.join(posts) + tail, tuple(ends)


def gzip_body(data):
    '''data gzipped as every compressed answer is: COMPRESS_LEVEL, and no time in the header (the same bytes for the
    same data).'''
    return gzip.compress(data, COMPRESS_LEVEL, mtime=0)


def accepts_gzip():
    '''Whether this request accepts gzip, as Werkzeug reads Accept-Encoding (a test pins the forms).'''
    return request.accept_encodings.quality('gzip') > 0


def build_list(state, authed):
    '''The board's list for its viewers who are logged in (`authed`), or not, built now. None when they may not read the
    board, or it is deleted (its name may be another board's by now). In a context of its own with an app context and no
    request, the same in a request's thread and in the background: a plugin hook that reads flask.request fails (no
    buttons, logged once per load) whoever built the list, and never gives buttons that depend on who asked.'''
    def build():
        with app.app_context():
            return _build_list(state, authed)
    return contextvars.Context().run(build)


def _build_list(state, authed):
    # The clock before anything the list is built from: the permission, the plugins, the posts and the board's other
    # fields. A change made after that read moves the clock off this one (each bump sets it to the server's time in
    # nanoseconds), so the list is out of date as it is made and the page's next poll fetches it again; the page takes
    # it as the clock of the list it draws. Read after any of them (the registry: a reload's bump follows its swap; the
    # permission: a settings change's bump follows its write), a change landing between the two would stamp a list built
    # from the old with the new clock, which the page would keep until the next change.
    begun, clock = time.monotonic(), state.last_update
    perm = PUBLIC_PERM
    if state.slug is not None:
        meta = boards.meta(state.slug) if boards.loaded_state(state.slug) is state else None
        perm = meta and meta['perm']
    if perm is None or not can(perm, 'read', authed):
        return None
    registry = plugins.current().on_board(state.slug)   # once: the whole list is built with one version of the plugins
    on, can_post = switches_of(state.slug), can(perm, 'post', authed)
    with_buttons = any('buttons' in p.hooks for p in registry.plugins.values())
    prefix = f'/b/{state.slug}' if state.slug else ''
    messages, oldest, unread = [], None, False
    for unix_time, id, row in live_rows(state):
        file_path, msg_type = row[2], row[3]
        if msg_type == 'text':
            try:                          # a row that names no file of its own: an empty card, there to be deleted
                content = read_text(file_path) if path_in_board(state, row) else ''
            except OSError:               # purged since live_rows() looked, or the disk fails for a moment
                unread |= not file_is_gone(file_path)
                continue
        elif msg_type in ('image', 'video', 'file'):
            content = f'{prefix}/{msg_type}/{id}'
        else:
            content = "Content type not supported."
        # A text post's Post carries the text already read, so a plugin's post.text() reads nothing again.
        post = (make_post(state, id, row, text=content if msg_type == 'text' else None) if with_buttons else None)
        message = {"id": id, "content": content, "timestamp": int(unix_time), "type": msg_type, "filename": row[4],
                   "buttons": message_buttons(registry, state, row, post, can_post)}
        author, reply, reactions = said_cells(row)
        if author and on('names'):
            message["name"] = author
        if reply and on('replies'):
            message["reply"] = {"id": reply}
        if reactions and on('reactions'):
            message["reactions"] = list_reactions(reactions)
        messages.append(message)
        oldest = unix_time              # newest first: the last listed is the oldest
    listed, quotes = {message["id"]: message for message in messages}, {}
    for message in messages:            # here, where every post of the board is at hand: a short list has not all of them
        if "reply" in message:
            answered = message["reply"]["id"]
            if answered not in quotes:      # worked out once, however many answer it
                quotes[answered] = quote(listed.get(answered))
            message["reply"].update(quotes[answered])
    answer = {"messages": messages, "last_update": clock, **board_fields(state.slug, perm, authed)}
    body, ends = list_body(answer)
    # A post expires by time without moving the clock: past the oldest listed post's expiry the list is built again,
    # and live_rows purges (and bumps) as it always has. 0 for a list that lacks a post whose file is there but could
    # not be read: it is never current, so only those who waited for this build get it (BoardLists.get).
    retention = board_retention(state.slug)
    fresh_until = 0 if unread else oldest + retention if retention and oldest is not None else math.inf
    return BoardList(begun=begun, clock=clock, fresh_until=fresh_until, answer=answer, body=body, ends=ends,
                     br=None if len(body) < COMPRESS_MIN else brotli.compress(body, quality=BROTLI_QUALITY))


# What a reply shows of the post it answers is one line: at most this many characters, about what the widest card has room
# for. They are looked for in this much of a text: far more than what may stand before its first words (blank lines, a rule).
QUOTE_MAX, QUOTE_LOOKED_AT = 100, 1000
# A line with no words of its own: blank, a fence's, or signs alone, as a rule is, or the ruled line of a table.
NO_WORDS = re.compile(r'`{3,}[^`]*|~{3,}.*|[#>*+_~\-=|`: ]*')                          # fullmatch
# The marks a line may begin with, each with its blank: a heading's, a quote's, a list item's, several in a row.
LINE_MARKS = re.compile(r'^(?:(?:#+|>+|[-*+]) )+')
# A closed pair of backticks, or of ** with no other between them and no blank just inside, nor a ( or a / before the
# second, as in `f(**a, **b)` and `src/**/x/**`. What backticks hold is as typed, so it is taken first.
PAIR = re.compile(r'(?<!`)(`+)([^`]+)\1(?!`)|\*\*(?! )((?:[^*]|\*(?!\*))+)(?<![ (/])\*\*')


def unpaired(line):
    '''`line` without the marks of its closed pairs of backticks and of **, which Markdown does not show.'''
    return PAIR.sub(lambda pair: pair[2] if pair[1] else unpaired(pair[3]), line)


def quote(message):
    '''What a reply shows of the post it answers (`message`, as the list has it): `name`, its writer's, when it has one,
    and `text`: of a pasted text its first words, of anything else its file's name, as its card shows; None when the post
    is gone. A text's first words are its first line that is not blank, no fence and not made of signs alone, without the
    marks it begins with where a blank follows each, and without those of its closed pairs of ** and of backticks; all
    else stays as typed. Every post that answers one gets these words, so they are worked out here alone.'''
    if message is None:
        return {"text": None}
    words = message["filename"]
    if message["type"] == 'text' and words == f"{message['id']}.txt":
        lines = [' '.join(line.split()) for line in message["content"][:QUOTE_LOOKED_AT].split('\n')]
        line = next((line for line in lines if not NO_WORDS.fullmatch(line)), None)
        words = next(filter(None, lines), '…') if line is None else unpaired(LINE_MARKS.sub('', line))
        if len(words) > QUOTE_MAX:
            words = words[:QUOTE_MAX - 1] + '…'
    return {"text": words, **({"name": message["name"]} if "name" in message else {})}


def list_is_current(entry, state):
    '''Whether a kept list is the board's as of now: no change since it was begun, and none of its posts expired.'''
    return entry is not None and entry.clock == state.last_update and time.time() <= entry.fresh_until


class BoardLists:
    '''Serves each board's kept lists, building one when it is missing or out of date, and rebuilds a changed board's
    lists in the background (one thread, wpaste-lists, started with the sweep): every open page fetches the list on
    each change, and a fetch that comes after the rebuild has run finds its list kept (one that comes sooner builds it,
    or waits for the build in flight). Every change queues its board, and a round builds the list of every kind of
    viewer that may read it, whether or not anyone has asked: no memory of who asked that a race could lose, at the
    price of a list nobody may come for (at most one build per change, kept).'''
    def __init__(self):
        self._pending = {}                      # boards queued for a rebuild, in order (a dict as an ordered set)
        self._wake = threading.Condition()

    def get(self, state, authed):
        '''The board's list for a viewer who is logged in (`authed`), or not: the kept one when it is current, or when
        it was begun after this call (it holds all that one built now would, so those who wait share one build), else
        one built now. None when that viewer may not read the board, or it is deleted (build_list).'''
        entry = state.lists[authed]
        if list_is_current(entry, state):
            return entry
        came = time.monotonic()
        with state.build_locks[authed]:     # one build of this list at a time: wait for the one in flight, look again
            entry = state.lists[authed]
            if entry is None or not (entry.begun > came or list_is_current(entry, state)):
                # Kept whatever landed during its build, and though it may lack a post (fresh_until 0): for those who
                # came before it was begun. Who comes later is served it only while it is current, and a change that
                # landed has queued the board, whose round builds this list anew.
                entry = state.lists[authed] = build_list(state, authed)
            return entry

    def changed(self, state):
        '''A board's clock moved (BoardState.on_bump): queue it for a rebuild. Several changes before the rebuild runs
        are one rebuild.'''
        with self._wake:
            self._pending[state] = None
            self._wake.notify()

    def run_pending(self):
        '''Rebuild every queued board, in order, until none is queued (what the thread runs each time it wakes; tests
        call it). A board's failure is printed, as the sweep prints, and the round goes on.'''
        while True:
            with self._wake:
                if not self._pending:
                    return
                state = next(iter(self._pending))
                del self._pending[state]
            try:
                self._refresh(state)
            except Exception as e:
                print(f"List rebuild of board {state.slug or '(default)'} failed: {e}")

    def _refresh(self, state):
        '''Rebuild the board's list for each kind of viewer that may read it now, unless it is current. One that may not
        keeps none (a board made private keeps no list for visitors), and a deleted board is left (build_list).'''
        # Logged in first: the owner, who may post on any board, is the likelier poster, and their page's fetch right
        # after their own post then waits for one build, not for the anonymous list's too.
        for authed in sorted(state.lists, reverse=True):
            self.get(state, authed)

    def run(self):
        '''The wpaste-lists thread: waits for a queued board, then rebuilds. No interval and no debounce: a change
        wakes it, and changes that come while it builds are one more round.'''
        while True:
            with self._wake:
                while not self._pending:
                    self._wake.wait()
            try:
                self.run_pending()
            except Exception as e:              # as the sweep's loop: the thread goes on
                print(f"List rebuild failed: {e}")


board_lists = BoardLists()


def list_for_visitor(slug, state, authed):
    '''The kept list (BoardLists.get) for a request whose resolve gave `state` and `authed`, with who asks looked at
    again once the list is there. While the request waited for it, its login may have ended, or the board been closed or
    deleted: resolve says again who asks, after the list's clock was read, so the list never goes to one who may not see
    it now, and an answer that says logged in never carries the clock of a logout. Ends: a session that has ended
    doesn't come back, so `authed` changes once; no list, with the board open to this visitor again, takes an owner who
    closed it and opened it within the round, for every round.'''
    while True:
        entry = board_lists.get(state, authed)
        now, _, still = resolve(slug, 'read', anew=True)
        if now is not state:            # deleted, and set up again: another board
            abort(404)
        if entry is not None and still == authed:
            return entry
        authed = still


def list_response(entry):
    '''A kept list as the answer: its brotli when the request accepts br, else its gzip when it accepts gzip, else the
    plain JSON (none under COMPRESS_MIN). A coding the request lists with a weight above 0 is acceptable (RFC 9110
    12.5.3), and any acceptable one may be sent; the RFC prefers the highest weight among acceptable codings of one
    purpose, which is not weighed here (browsers send no weights, and every acceptable coding decodes). Chromium and
    WebKit send br over HTTPS only (measured 2026-12-15 in Chromium 160 and WebKit 27.2: plain HTTP "gzip, deflate";
    HTTPS adds br, and in Chromium zstd), so a page over plain HTTP gets the gzip there. The Content-Encoding set here
    tells compress_answer that the body is already encoded; it still adds Vary.'''
    if entry.br is not None and request.accept_encodings.quality('br') > 0:
        data, coding = entry.br, 'br'
    elif entry.br is not None and accepts_gzip():
        data, coding = entry.gz(), 'gzip'
    else:
        return app.response_class(entry.body, mimetype='application/json')
    response = app.response_class(data, mimetype='application/json')
    response.headers['Content-Encoding'] = coding
    return response


def short_list_response(entry, limit):
    '''The newest `limit` posts of a kept list as the answer, with `truncated`: cut out of its finished body, so no post
    is written as JSON again. compress_answer gzips it, up to LIST_GZIP_MAX.'''
    count = len(entry.ends) - 1
    end = entry.ends[min(limit, count)]
    tail = entry.body[entry.ends[-1]:-2] + (b',"truncated":true}\n' if limit < count else b',"truncated":false}\n')
    return app.response_class(entry.body[:end] + tail, mimetype='application/json')


# ---------------------------------------------------------------------------
# Routes — messages (default board: bare paths; named boards: /b/<slug>/...)
# ---------------------------------------------------------------------------
# A file post's name is stored at most this many bytes of UTF-8: what ext4, XFS and btrfs allow for one file name
# (NAME_MAX), so a download saves under the name as stored. Bytes and not characters: it also bounds the page's cost,
# as one post's name is drawn in every visitor's tab (anyone may post on an open board): a name of letters that
# alternate between a left-to-right and a right-to-left script holds WebKit about cubically in its length (16,000
# characters 5.1 s, 2026-12-13), a right-to-left letter takes 2 bytes, so 255 bytes hold at most 170 characters of
# alternating letters (85 pairs of a 1-byte and a 2-byte letter), under the 200 characters that drew at WebKit's floor.
NAME_MAX_BYTES = 255
# An extension, kept when a name is cut and used for the stored file `<id><ext>`: a dot and 1 to 25 ASCII letters,
# digits, `_`, `+` or `-`. 25 is the longest dot part of an extension in the media-types list (Debian's /etc/mime.types,
# from IANA's registry: `.sarif-external-properties`); shared-mime-info's longest is 14 (`.raw-disk-image`), and the
# longer ones a tool of ours may be sent, `.sublime-workspace` (17) and `.sublime-color-scheme` (20), fit under it.
# Anything else is part of the name: an extension past 255 bytes made the file's own name too long (a 500), and one with
# a NUL or a lone surrogate can't be a path at all. Nothing reads the stored file's extension: the page, the plugins and
# a download read the type from the row and the name.
EXTENSION = re.compile(r'\.[A-Za-z0-9_+-]{1,25}')


def name_extension(name):
    '''The name's extension, as EXTENSION allows one, else ''. The stored file takes this one (the last dot part).'''
    ext = os.path.splitext(name)[1]
    return ext if EXTENSION.fullmatch(ext) else ''


def cut_extension(name):
    '''The tail a cut keeps: the last one or two dot parts that each are an extension (`.tar.gz`, `.d.ts`; `.final.md` of
    `report.final.md`), with at least one character of the stem before them (a dot file keeps its start).'''
    ext = name_extension(name)
    return name_extension(name[:len(name) - len(ext)]) + ext if ext else ''


def cut_utf8(text, limit):
    '''The longest start of `text` that is at most `limit` bytes of UTF-8, cut between characters (a lone surrogate,
    which no request delivers but a name made in code may hold, counts as the 3 bytes surrogatepass gives it).'''
    data = text[:limit].encode('utf-8', 'surrogatepass')    # a character is 1 byte or more: limit of them is enough
    if len(data) <= limit:
        return text[:limit]
    cut = limit
    while data[cut] & 0xC0 == 0x80:                         # a continuation byte: back to its character's first byte
        cut -= 1
    return data[:cut].decode('utf-8', 'surrogatepass')


def clean_name(name):
    '''A file post's name as stored: at most NAME_MAX_BYTES of UTF-8, cut from the end of its stem so the extension
    (cut_extension) stays, as the page reads `.md`, `.html` and `.svg` from the name and a download unpacks as
    `.tar.gz`; a name with no such extension keeps its start. Existing posts keep the names they were stored with.'''
    if len(name.encode('utf-8', 'surrogatepass')) <= NAME_MAX_BYTES:
        return name
    ext = cut_extension(name)
    stem = name[:len(name) - len(ext)]
    return cut_utf8(stem, NAME_MAX_BYTES - len(ext)) + ext


# A writer's name is stored at most this many characters long: a display name's bound (boards.DISPLAY_MAX).
AUTHOR_MAX = 64


def clean_author(name):
    '''The name somebody typed for themselves, as stored: without the characters that act on a terminal or hide things on
    a line (terminal_unsafe), each run of blanks one space, none at its ends, cut to AUTHOR_MAX characters.'''
    return ' '.join(terminal_unsafe('\n\t').sub('', name).split())[:AUTHOR_MAX].rstrip()


def carried(state, name, reply):
    '''What a new post carries of what it was sent with, as store_post takes it: its writer's name and the id of the post
    it answers, each only where its board has that feature on. Whether the answered post is still there is not asked: it
    may go while the answer is typed. What can't be an id is refused before anything is stored.'''
    on, said = switches_of(state.slug), {}
    if on('names'):
        said['author'] = clean_author(name)
    if on('replies'):
        said['reply'] = reply.strip()
        if said['reply'] and not POST_ID.fullmatch(said['reply']):
            abort(make_response(jsonify({"success": False,
                                         "error": "reply takes the id of a post, eight letters and digits"}), 400))
    return said


def said_cells(row):
    '''The cells a post's row may have after its file's name: its writer's name, the id of the post it answers, and its
    reactions (read_reactions). A row that ends before one of them has it empty, as TSVZ leaves out the empty cells at a
    row's end.'''
    return (list(row) + ['', '', ''])[5:8]


def store_post(state, msg_type, extension, name, save, author='', reply=''):
    '''Store one post on a board and move its clock; its id. The one way anything is stored: `save(path)` writes its
    file (<id><extension>, under today's folder), and then it gets its row, under `name`, or <id><extension> for None,
    with what it carries (said_cells; no reaction yet).
    When the file can't be written (a full disk), or the board was deleted meanwhile, nothing of it stays.'''
    folder = os.path.join(state.base_dir, datetime.now().strftime("%Y-%m-%d"))
    with state.rows:                    # against Boards.delete: a deleted board's folder is not made again
        if state.deleted:
            abort(404)
        os.makedirs(folder, exist_ok=True)
    file_id = generate_random_id(state.index)
    path = os.path.join(folder, f"{file_id}{extension}")
    try:
        save(path)
        with state.rows:                # and its row comes before the deletion, or not at all
            if state.deleted:
                abort(404)
            state.index[file_id] = [str(datetime.now().timestamp()), path, msg_type, name or f"{file_id}{extension}",
                                    author, reply]
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(path)
        if state.deleted:
            abort(404)
        raise
    state.bump()
    return file_id


def store_paste(state, text, **said):
    '''Store a pasted text on a board (store_post), with what it carries (`said`: carried). The one way a paste is stored:
    /message and a plugin action's ctx.post_text both come here. A text over TEXT_POST_MAX bytes of UTF-8 is stored as a file post (named `<id>.txt`
    too), else as a text post. /message gives one that long as the FormPart it came in, which is never in memory whole.
    Returns the new post's id, or None (and stores nothing) when the text is blank.'''
    if isinstance(text, FormPart):
        if not any(piece.strip() for piece in iter(functools.partial(text.read, BODY_PIECE), b'')):
            return None
        text.seek(0)
        return store_post(state, 'file', '.txt', None, FileStorage(text).save, **said)
    if not text.strip():
        return None
    # Text is stored and read as UTF-8 whatever the server's locale, and measured in those bytes.
    data = text.encode('utf-8')
    return store_post(state, 'text' if len(data) <= TEXT_POST_MAX else 'file', '.txt', None,
                      FileStorage(io.BytesIO(data)).save, **said)


@app.errorhandler(OSError)
def disk_is_full(e):
    '''A post that doesn't fit on the disk is answered as that, so that the sender knows what would help; store_post has
    removed what was written of it. Any other error is a 500 as before.'''
    if e.errno not in (errno.ENOSPC, errno.EDQUOT):
        raise e
    print(f"The disk is full: {e}")
    return jsonify({"success": False, "error": "The server's disk is full."}), 507


@app.route('/message', methods=['POST'], defaults={'slug': None})
@app.route('/b/<slug>/message', methods=['POST'])
def post_message(slug):
    state, perm, authed = resolve(slug, 'post')
    # The form's temp file (it has no name) lies on the disk of the boards, which needs the room for the posts anyway,
    # never in the system's temp folder. It is closed however the request ends: an error's traceback would keep it
    # open, and its disk space used, until Python's cycle collector came by.
    with tempfile.SpooledTemporaryFile(max_size=SPOOL_MEMORY, dir=BASE_DIR if slug is None else BOARDS_DIR) as spool:
        form = PostForm(spool)
        resolve(slug, 'post')   # the body may have taken hours: the board may have been closed or deleted meanwhile
        return store_form(state, form)


def store_form(state, form):
    '''Store what a /message's form (PostForm) holds on the board, and answer.'''
    said = carried(state, *(form.words.get(field, '') for field in form.WORDS))     # the same for each post it makes
    ids = []        # the new posts, in the order they are stored: a POST that stores nothing must not answer success
    if pasted := store_paste(state, form.message, **said):
        ids.append(pasted)

    # A text file sent as a `text` part keeps its name, so the page can show it
    # by its name (.md as Markdown, code as plain text). It is stored as sent:
    # one that isn't UTF-8 (a NUL byte is valid UTF-8, but means binary), or is
    # over TEXT_POST_MAX (64 KiB, a paste's bound too), is kept as a file
    # instead, never garbled.
    for upload in form.files.getlist('text'):
        if upload.filename == '':
            continue
        data = upload.stream.read(TEXT_POST_MAX + 1)
        upload.stream.seek(0)
        name = upload.filename          # PostForm has cut it (clean_name)
        extension = name_extension(name)
        is_text = len(data) <= TEXT_POST_MAX and b'\0' not in data and _is_utf8(data)
        msg_type = 'text' if is_text else 'file'
        if msg_type == 'text':
            extension = extension or '.txt'
        ids.append(store_post(state, msg_type, extension, name, upload.save, **said))

    for field in ('image', 'video', 'file'):
        for upload in form.files.getlist(field):
            if upload.filename == '':
                continue
            name = upload.filename
            msg_type, extension = field, name_extension(name)
            if field == 'image':
                # Keep what the sniffer can't confirm as an image (e.g. SVG), and
                # one too large to show, as a plain file rather than refusing it.
                image_extension = validate_image(upload.stream)
                if image_extension:
                    extension = f".{image_extension}"
                if not image_extension or upload.stream.size > PICTURE_MAX:
                    msg_type = 'file'
            elif field == 'video' and not looks_like_video(upload.stream):
                msg_type = 'file'
            ids.append(store_post(state, msg_type, extension, name, upload.save, **said))

    if not ids:
        return jsonify({"success": False, "error": "nothing to post"}), 400
    # What each was stored as, by its row (a post deleted meanwhile has none, and is left out), what it carries too: a
    # client then knows when the board has taken none of that.
    rows = [(file_id, state.index.get(file_id)) for file_id in ids]
    posts = [{"id": file_id, "type": row[3], "filename": row[4],
              **{key: cell for key, cell in zip(form.WORDS, said_cells(row)) if cell}} for file_id, row in rows if row]
    return jsonify({"success": True, "message": "Message saved successfully.", "posts": posts})


# ---------------------------------------------------------------------------
# Reactions, on a board whose owner has turned them on
# ---------------------------------------------------------------------------
# What can be given, in the order the page offers and shows it. The page takes the list from here (index.html).
REACTIONS = '👍 👎 ❤️ 😂 🤣 😮 😢 😡 🎉 🔥 👏 🙏 👀 ✅ 💯 💩'.split()
# The most one post takes, of all kinds together: far more than a group gives one (an estimate). Each one given or taken
# back writes the post's row again, 2 KB when it is full, until the index is next compacted.
REACTIONS_MAX = 100
# Who gave one: what a browser made up for itself, 16 random bytes as base64url. The row keeps it whole, and one is taken
# back only by who has all of it. What the list shows everybody is its mark (reactor_mark), by which a browser knows its
# own.
REACTS_AS = re.compile(r'[A-Za-z0-9_-]{22}')
# 72 bits of a hash: nobody makes up an id that has a given mark. A part of the id itself would show as the same from
# whoever sends it with the rest made up.
MARK_LENGTH = 12


def reactor_mark(who):
    '''The mark of an id that reactions are given by: the start of its SHA-256, as base64url. The answer to /react says the
    caller's, as a page over plain HTTP can't work one out.'''
    return base64.urlsafe_b64encode(hashlib.sha256(who.encode()).digest())[:MARK_LENGTH].decode()


def read_reactions(cell):
    '''A post's reactions, {emoji: [who gave it, ...]}, from its row's cell: `<emoji> <who> <who>;<emoji> <who>`.'''
    return {emoji: by for emoji, *by in (one.split(' ') for one in cell.split(';') if one)}


def list_reactions(cell):
    '''A post's reactions as the list has them, in the order of REACTIONS; one that has left it stays, last.'''
    given, order = read_reactions(cell), {emoji: i for i, emoji in enumerate(REACTIONS)}
    return [{"emoji": emoji, "by": [reactor_mark(who) for who in given[emoji]]}
            for emoji in sorted(given, key=lambda emoji: order.get(emoji, len(order)))]


@app.route('/b/<slug>/react/<message_id>', methods=['POST'])
def react(slug, message_id):
    '''Give a post a reaction (`on` 1) or take it back (`on` 0), as `me`, for whoever may post. It says what is to be, not
    what to change, so the same sent twice does no harm.'''
    form = request.form     # first, as board_settings
    state, _, _ = resolve(slug, 'post')
    # Before the lock below: live_row asks for the board's retention, under the registry's lock, and a deletion of the
    # board holds that one while it waits for this.
    if not switches_of(state.slug)('reactions') or live_row(state, message_id) is None:
        abort(404)
    refused = lambda error: (jsonify({"success": False, "error": error}), 400)
    plain = lambda emoji: emoji.strip().replace('\ufe0f', '')     # some keyboards leave out the mark that asks for colour
    emoji = {plain(emoji): emoji for emoji in REACTIONS}.get(plain(form.get('emoji', '')))
    me, on = form.get('me', '').strip(), form.get('on', '').strip()
    if emoji is None:
        return refused(f"emoji must be one of {' '.join(REACTIONS)}")
    if on not in ('0', '1'):
        return refused("on must be 1 to give the reaction, 0 to take it back")
    if not REACTS_AS.fullmatch(me):
        return refused("me must be 22 letters, digits, - or _, made up once and kept")
    with state.rows:                    # one change of a post's reactions at a time, and none on a board that is gone
        row = None if state.deleted else state.index.get(message_id)
        if row is None:
            abort(404)
        author, reply, cell = said_cells(row)
        given = read_reactions(cell)
        done = jsonify({"success": True, "mark": reactor_mark(me)})     # every 200: the one that said it may be lost
        if (me in given.get(emoji, ())) == (on == '1'):
            return done
        if on == '0':
            given[emoji].remove(me)
        elif sum(map(len, given.values())) < REACTIONS_MAX:
            given.setdefault(emoji, []).append(me)
        else:
            return refused(f"This post has {REACTIONS_MAX} reactions, the most it takes.")
        state.index[message_id] = [*row[1:5], author, reply, ';'.join(' '.join([e, *by]) for e, by in given.items() if by)]
    state.bump()
    return done


@app.route('/last-update', methods=['GET'], defaults={'slug': None})
@app.route('/b/<slug>/last-update', methods=['GET'])
def get_last_update(slug):
    '''The board's clock. With ?wait=<clock> (parse_wait) the answer may be held until the clock differs from it
    (HeldPolls.hold), then given the same way: a client that sends no wait gets today's answer at once.'''
    state, perm, authed = resolve(slug, 'read')
    plugins.take()          # an open page polls only this: a plugin change must reach it here, and moves the clock
    # resolve and take() run once, at entry, never again after a hold: every end of a login moves the board's clock
    # (a logout of a live session, a login that evicts one, a permission change), so a poll held across it answers at
    # once and the page's next request, its list, meets the 401. A plugin change reaches an open board within one hold
    # (WAIT_MAX).
    seen = parse_wait(request.args.get('wait'))
    if seen is not None:
        held_polls.hold(state, seen)
    return jsonify({"last_update": state.last_update})


# ---------------------------------------------------------------------------
# Held polls: an open page's poll of /last-update names the clock it drew (?wait=<clock>), and the answer waits until
# the board's clock differs from it, so a post shows on every open page as soon as it is stored, with one request
# every WAIT_MAX instead of one every 5 s. The answer is the same as a plain poll's whenever it comes.
# ---------------------------------------------------------------------------
# The most a poll is held, in s: the user's pick ("at most 25 s", 2026-12-15), under half of 60 s, a reverse proxy's
# cut of a plain-HTTP request (a local pair of frp 0.72.1, with its default response timeout, cut a held request at
# 60.0 s, measured 2026-12-14; the output was not kept). A live route's own idle cut is not measured here. It also
# bounds how late a plugin change reaches an open board (take() runs at the poll's entry), and the page's deadline for
# a held poll (scripts.js).
WAIT_MAX = 25
# The most polls held at once, one for each visible tab of the site (serve_threads): what the server held when polls
# were first held, and far more tabs than its boards have open.
HELD_POLLS_MAX = 24
# The threads every request shared before held polls (the example unit's --threads 8 then): kept for every request that
# waits on nobody (serve_threads).
PLAIN_THREADS = 8
# The fewest threads worth splitting: what this server ran before transfers were counted.
THREADS_MIN = 32


def parse_wait(value):
    '''?wait=<clock>: ASCII digits, the whitespace around them trimmed (as `limit`'s), read as a double; None for no
    value and anything else, which is a plain poll, never a 400 (wait only asks for a hold, and an odd client still gets
    the clock). A double because the clock is nanoseconds, past 2**53: a page holds it as a JSON double and sends back
    JavaScript's digits for it (1797372149750636300 for 1797372149750636345), which are not the server's integer; as
    doubles they are equal. No cap on the digits: float() reads any length (past 1e308 it is inf, which matches no
    clock), and the request line is bounded by the server.'''
    digits = (value or '').strip()
    return float(digits) if ASCII_DIGITS.fullmatch(digits) else None


class HeldPolls:
    '''The server's held polls: at most `slots` at a time (a BoundedSemaphore, taken without waiting), one thread each
    for up to WAIT_MAX; past them a poll answers at once, as a plain poll, and the page polls at its 5 s tick. The slots
    come from the threads gunicorn runs (serve_threads); with no gunicorn hook there are none, and every poll is
    plain. `stopping` is set by end(), at the server's stop.'''
    def __init__(self, slots):
        self.slots = slots
        self.stopping = False
        self._free = threading.BoundedSemaphore(slots)

    def hold(self, state, seen):
        '''Hold this request until the board's clock differs from `seen`, the server stops, or WAIT_MAX passes, while a
        slot is free; else return at once. A slot is taken only when the clock still equals `seen` (a poll that would
        answer at once takes none). The wait reads the clock under the board's condition, the lock bump() sets it under,
        so a change between the entry check and the wait is never missed.'''
        if float(state.last_update) != seen or not self._free.acquire(blocking=False):
            return
        try:
            with state.changed:
                state.changed.wait_for(lambda: self.stopping or float(state.last_update) != seen, timeout=WAIT_MAX)
        finally:
            self._free.release()

    def end(self):
        '''The server is stopping (gunicorn.conf.py's signal handlers): every held poll answers now, with the clock as
        it is, as a hold that ran out answers, and none holds after: a hold that enters after `stopping` is set returns
        at once by its predicate, and one that began before it is woken here. Without it a stop waits out the longest
        hold (the pool's threads are joined at exit), past the service manager's kill. Safe in a signal handler: Python
        runs it on the main thread, which in gunicorn's threaded worker runs only gunicorn's own loop, never app code,
        so it holds no board's condition when the signal lands (a re-entrant lock besides); and it takes no lock that a
        request thread holds for long (Boards.loaded_states takes none).'''
        self.stopping = True
        for state in [default_board, *boards.loaded_states()]:
            with state.changed:
                state.changed.notify_all()


held_polls = HeldPolls(0)       # none until gunicorn's hook tells the app its threads (flask run, python app.py: none)


# ---------------------------------------------------------------------------
# Transfers: the threads that wait on a client
#
# A thread that reads a request's body, or sends an answer that the socket doesn't take at once, goes at its client's
# pace, and the reverse proxies in front (frp, Caddy) pass that pace on: a client that stops sending, or never reads,
# holds the thread for good. So these threads are counted and bounded, and every other request has threads of its own.
# ---------------------------------------------------------------------------
# An answer up to this size takes no thread for longer than it takes to make: the socket's buffers take it at once (a
# loopback socket took 2.6 MB from a sender whose other side read nothing, measured 2026-12-24; one of another
# interface starts at 85 KB or more).
SOCKET_TAKES = 64 * 1024
# An answer made in memory (a list, the curl view) over this size goes out of a temp file with no name: whoever reads it
# slowly then holds a place on the disk, and 96 of them no more than 96 MiB of memory. The largest live list is 716 KB.
ANSWER_IN_MEMORY = 1024 * 1024
# A client whose request is answered has this long, in s, to send more of its body, or to close a connection that ends:
# gunicorn's own figure (util.close_graceful).
CLIENT_RESTS = 2


class Transfers:
    '''The threads that wait on a client, at most `slots` at a time (0: no bound, with no gunicorn hook; `flask run`
    makes a thread for every request). Nothing waits for a slot and nothing is refused for want of one: when all are
    taken, one is ended: first those with no login, then those whose oldest board is the one made last (board_made), and
    of equals the one that has moved no data for the longest. Anybody can make a board and log in to it, but none older
    than the owner's: so whatever strangers open, they end each other's, and none of one who is logged in to an older
    board, whichever board it goes to. (Neither an address nor how much a transfer moves tells the owner from a
    stranger.)'''
    def __init__(self, slots):
        self.slots = slots
        self._held = {}                 # socket -> (board_made() of its request, since when)
        self._lock = threading.Lock()

    def take(self, sock, made=math.inf):
        if sock is None or not self.slots:
            return
        with self._lock:
            if len(self._held) >= self.slots and sock not in self._held:
                self._end(max(self._held, key=lambda s: (self._held[s][0], self._idle(s))))
            self._held[sock] = (made, time.monotonic())

    def release(self, sock):
        with self._lock:
            self._held.pop(sock, None)

    def _idle(self, sock):
        '''For how many seconds the connection has moved no data, either way, since the transfer began: Linux keeps it
        for each TCP connection (struct tcp_info: tcpi_last_data_sent and tcpi_last_data_recv, in ms). Where the kernel
        can't say (another system, a unix socket): how long the transfer has run.'''
        held = time.monotonic() - self._held[sock][1]
        try:
            sent, received = struct.unpack_from('=I4xI', sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 56), 44)
        except (OSError, AttributeError, struct.error):
            return held
        return min(held, sent / 1000, received / 1000)

    def _end(self, sock):
        '''Shut the connection down: its thread, wherever it waits (recv, send, sendfile), wakes with an error at once,
        and goes the way it goes when a client hangs up.'''
        del self._held[sock]
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)


transfers = Transfers(0)        # no bound until gunicorn's hook tells the app its threads


def board_made():
    '''When the oldest of the boards this request is logged in to was made; math.inf with no login. Its logins: those of
    its session cookie whose token still holds, on every board, and the board its X-TOTP code opened (board_authed). The
    page sends the cookie with every request, so the owner's browser counts on the public board and on their newer
    boards too. The cookie is read into a session of its own: a look at flask.session would put `Vary: Cookie` on the
    answer, and no answer is to change by this.'''
    cookie = app.session_interface.open_session(app, request)
    slugs = [slug for slug, token in (cookie.get('b') or {}).items() if boards.valid_token(slug, token)]
    slugs += [slug for slug, authed in g.get('_authed', {}).items() if authed]
    made = [boards.meta(slug) for slug in slugs]
    return min((float(meta['created']) for meta in made if meta), default=math.inf)


@contextlib.contextmanager
def waiting_on_client():
    '''Around the reading of a request's body.'''
    sock = request.environ.get('gunicorn.socket')
    transfers.take(sock, board_made())
    try:
        yield
    finally:
        transfers.release(sock)


@app.after_request
def count_a_long_answer(response):
    '''An answer over SOCKET_TAKES is a transfer from here until it is sent (finish_request), and one made in memory goes
    out of a file over ANSWER_IN_MEMORY. Defined before every other after_request function, so that it runs last, on the
    answer as it goes out. The answer to a HEAD and a 304 name a length that they don't send.'''
    length = response.content_length
    if request.method != 'HEAD' and response.status_code != 304 and (
            response.is_streamed if length is None else length > SOCKET_TAKES):
        if response.is_sequence and length > ANSWER_IN_MEMORY:
            with contextlib.suppress(OSError):          # a full disk: out of memory, then
                spool = tempfile.TemporaryFile(dir=BASE_DIR)
                spool.writelines(response.iter_encoded())
                spool.seek(0)
                response.response, response.direct_passthrough = wrap_file(request.environ, spool), True
        transfers.take(request.environ.get('gunicorn.socket'), board_made())
    return response


def finish_request(environ, answer):
    '''Runs in a request's thread once its answer is sent, or the sending failed (gunicorn.conf.py's post_request): the
    end of its transfer. Whatever is still to come from its client is waited for here, counted as a transfer: the rest of
    a body that was refused, or that its route has no use for, which is thrown away; and where the connection ends with
    this answer (gunicorn's Response says so), the client's own end of it. A client that rests for CLIENT_RESTS has had
    its answer: the connection is shut.'''
    sock = environ.get('gunicorn.socket')
    try:
        ends = sock is not None and answer.headers_sent and answer.should_close()
        if ends or body_is_left(environ):
            transfers.take(sock)
            sock.settimeout(CLIENT_RESTS)
            if ends:
                sock.shutdown(socket.SHUT_WR)
            while sock.recv(BODY_PIECE) if ends else environ['wsgi.input'].read(BODY_PIECE):
                pass
    except Exception:                   # it rests, or it is gone
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)
    finally:
        transfers.release(sock)


def serve_threads(threads):
    '''Called by gunicorn.conf.py's post_worker_init with the worker's thread count, which it splits: PLAIN_THREADS for
    the requests that wait on nobody, a fifth of the rest for held polls, up to HELD_POLLS_MAX, and what is left for
    transfers. Under THREADS_MIN there is nothing to split: no poll is held and no transfer counted. Logs one line, and
    returns how many polls it holds.'''
    global held_polls, transfers
    polls = min(HELD_POLLS_MAX, (threads - PLAIN_THREADS) // 5) if threads >= THREADS_MIN else 0
    held_polls, transfers = HeldPolls(polls), Transfers(threads - PLAIN_THREADS - polls if polls else 0)
    if polls:
        print(f'Held polls: {polls} of {threads} threads ({transfers.slots} for uploads and downloads, {PLAIN_THREADS} '
              f'kept for every other request)')
    else:
        print(f'Held polls: none, and slow uploads can hold every thread ({threads} threads; it takes {THREADS_MIN} '
              f"for both, and a --threads on gunicorn's command line or in GUNICORN_CMD_ARGS wins over "
              f"gunicorn.conf.py)")
    return polls


ASCII_DIGITS = re.compile('[0-9]+')       # fullmatch: ASCII digits only (str.isdigit takes other scripts' digits)
BAD_LIMIT = 'limit must be a whole number, 1 or more'


def parse_limit(value):
    '''?limit=N: ASCII digits, the whitespace around them trimmed (all of it, as str.strip reads it), 1 or more; else
    ValueError (int() raises one past its 4,300 digits too).'''
    digits = value.strip()
    if not ASCII_DIGITS.fullmatch(digits):
        raise ValueError(BAD_LIMIT)
    n = int(digits)
    if n < 1:
        raise ValueError(BAD_LIMIT)
    return n


@app.route('/messages', methods=['GET'], defaults={'slug': None})
@app.route('/b/<slug>/messages', methods=['GET'])
def get_messages(slug):
    '''The board's list (build_list), served from the one kept until the board changes (BoardLists). The page takes
    its last_update as the clock of the list it draws, so its first list needs no /last-update first. With ?limit=N,
    the newest N posts of that same list, at its clock, with `truncated` (true when posts were left out), cut from the
    kept list's body for each request (short_list_response), never kept: a copy per N would grow with every N anyone
    asks for. compress_answer gzips it; brotli is the whole list's alone.'''
    if request.headers.get('Sec-Fetch-Dest') not in (None, 'empty', 'document'):
        abort(403)              # no list as a picture or a frame (browsers say which over https and on localhost only)
    state, _, authed = resolve(slug, 'read')
    limit = request.args.get('limit')
    if limit is not None:
        try:
            limit = parse_limit(limit)
        except ValueError:
            return jsonify({"success": False, "error": BAD_LIMIT}), 400
    # A plugin change reaches a list asked for on its own (a page's first list, the wpaste command) as it reaches a
    # poll: the check reloads and moves the clock, so the kept list is out of date and a new one is built, with the new
    # plugins. On a hit this is all the plugin work a list costs (/last-update pays the same on every poll). After
    # resolve: a refused request does no plugin work.
    plugins.take()
    entry = list_for_visitor(slug, state, authed)
    if limit is None:
        return list_response(entry)
    return short_list_response(entry, limit)


def live_row(state, message_id):
    '''The board's row for `message_id` when it is there and not stale, else None. A stale row is purged (as
    live_rows would), so a link to an expired post 404s and its file is gone. The row is read once (`get`): one
    removed between a check and a read raised KeyError, a 500 for a post purged that moment.'''
    row = state.index.get(message_id)
    if row is None:
        return None
    if _stale(row, board_retention(state.slug), time.time()):
        _purge(state, message_id)
        return None
    return row


def path_in_board(state, row):
    '''The real path of the file a row names, when it is the post's own: its name begins with the post's id (store_post;
    some versions of 2024 and 2025 put no dot between the id and the extension), and it lies inside the board's folder.
    Else None; whether a file is there it does not say. No post's file is read or removed before this, or confined_path,
    has said so: a line of an index cut by a crash can name any path, another post's too. Both sides are made absolute:
    commonpath() refuses to compare absolute with relative, and send_file() would resolve a relative path against the
    code folder rather than the working directory the data lives in.'''
    if os.path.basename(row[2])[:ID_LENGTH] != row[0]:
        return None
    base = os.path.realpath(state.base_dir)
    file_path = os.path.realpath(row[2])
    return file_path if os.path.commonpath([base, file_path]) == base else None


def confined_path(state, row):
    '''path_in_board, when a file is there too; else None.'''
    file_path = path_in_board(state, row)
    return file_path if file_path is not None and os.path.exists(file_path) else None


# The WHATWG MIME Sniffing standard's JavaScript MIME type essences: with nosniff a browser runs a script only when it
# comes under one of these. `script-src 'self'` covers every URL this site serves, each post's file too, so a post is
# never sent under one: send_post_file sends it as text/plain instead.
JAVASCRIPT_TYPES = frozenset({
    'application/ecmascript', 'application/javascript', 'application/x-ecmascript', 'application/x-javascript',
    'text/ecmascript', 'text/javascript', 'text/javascript1.0', 'text/javascript1.1', 'text/javascript1.2',
    'text/javascript1.3', 'text/javascript1.4', 'text/javascript1.5', 'text/jscript', 'text/livescript',
    'text/x-ecmascript', 'text/x-javascript',
})


# What a browser shows when it opens a post by its address on a board strangers may post to: pictures, sounds, videos, PDFs
# and plain text, each in a viewer of the browser's own. Everything else is a download there, so that on such a board no
# file's address opens as a page (HTML, an SVG, any XML). The list is of what may be shown, not of what is a page: that one
# would have to name every type that some browser takes for a page, and a type comes from the host's own table of extensions
# too. A `+` names the format a type is written in (image/svg+xml), so a type with one is not taken for a picture.
SHOWN_OF_STRANGERS = re.compile(r'(?:image|audio|video)/[^+]+|application/pdf|text/plain')


# What a post's own bytes may do when they are opened as a page (an uploaded HTML or SVG file, at the board's address):
#   sandbox                      no script, no form, and an origin of its own, so it can never act as wpaste (read or
#                                change boards with the visitor's login).
#   default-src 'none'           it loads no style sheet, font, picture, script or frame from anywhere: what a page
#                                loads tells another site about the visitor, with no script. (A browser's own resource
#                                hint, a <link> that asks for a connection or a page ahead of time, is not held by it.)
#   'unsafe-inline' and data:    what the file itself holds still shows.
# plugins/html, which opens a report on its owner's board, lets a link open a new tab too.
# On a picture, a sound or a file that a page loads the policy does nothing.
POST_CSP = ("sandbox; default-src 'none'; style-src 'unsafe-inline' data:; img-src data:; media-src data:; "
            "font-src data:")
# A video or sound opened by its own address: the browser draws a page of its own around it, which loads it again. That
# page keeps the board's origin (without one Chromium plays nothing) and may load its own address ('self': WebKit asks
# for it). It still runs no script and sends no form.
MEDIA_CSP = ("sandbox allow-same-origin; default-src 'none'; style-src 'unsafe-inline' data:; img-src data:; "
             "media-src 'self' data:; font-src data:")


def media_essence(content_type):
    '''A Content-Type's essence, as browsers compare it: the type/subtype before any parameter, trimmed, lower case.'''
    return (content_type or '').split(';', 1)[0].strip().lower()


def anyone_may_post(state):
    '''Whether strangers may post on this board (the rule the page's openBoard() mirrors). There no post opens as a page,
    HTML or an SVG (SHOWN_OF_STRANGERS), and the page fetches nothing that a post's text names (render.js, sanitize).'''
    perm = PUBLIC_PERM if state.slug is None else (boards.meta(state.slug) or {}).get('perm')
    return can(perm, 'post', False)


def send_post_file(state, row, mime=None):
    '''The one way a post's bytes are sent (get_file, and a plugin's ctx.send_post): inline, under `mime` when given
    (with its parameters as given; a bare text type gets `; charset=utf-8`, XML none: it names its own), else a text row
    as text/plain, else what filetype sniffs, then what the name says, else octet-stream. With no `mime` given, a board
    strangers may post to sends as octet-stream, a download, whatever is not in SHOWN_OF_STRANGERS.
    Never under a JavaScript type (JAVASCRIPT_TYPES): as text/plain then. send_file gives ranges and ETags.'''
    file_path = confined_path(state, row)
    if file_path is None:
        abort(404, description="Message not found.")
    # The stored name goes into Content-Disposition, and gunicorn refuses a header value with a control character
    # (ESC, BEL, DEL: a 500 on every download of that post; Werkzeug itself refuses a newline). The page and the
    # listing still show the name as stored.
    download_name = safe_name(row[4])
    given = mime is not None
    if not given:
        if row[3] == 'text':
            # Whatever its bytes or name suggest: sniffing would serve text that
            # starts %PDF- as a PDF (no sandbox), BM or PK.. as an image or a zip.
            mime = 'text/plain'     # Werkzeug adds the charset
        else:
            kind = filetype.guess(file_path)
            # By name, from the extension alone: mimetypes reads a name that starts `data:` as an address and gives
            # the type written in it; behind `./` a name is only ever a path.
            guessed = mimetypes.guess_type('./' + download_name)[0]
            mime = kind.mime if kind else (guessed or 'application/octet-stream')
    essence = media_essence(mime)
    if essence in JAVASCRIPT_TYPES:
        mime = essence = 'text/plain'
    elif not given and not SHOWN_OF_STRANGERS.fullmatch(essence) and anyone_may_post(state):
        mime = essence = 'application/octet-stream'
    # The type is part of the ETag: once another viewer shows a post, the same bytes go out at the same address under
    # another type, and a browser that has them under the old one must get them anew, not a 304.
    stat = os.stat(file_path)
    etag = f'{stat.st_mtime}-{stat.st_size}-{zlib.adler32((file_path + mime).encode())}'
    response = send_file(file_path, mimetype=mime, download_name=download_name, etag=etag)
    if ';' in mime or essence.endswith('xml'):
        # As given: Werkzeug's mimetype adds `; charset=utf-8` to any text type, so a charset given here went out with a
        # second one after it (`text/plain; charset=utf-16; charset=utf-8`). And to XML, where it wins over the encoding
        # the file itself names (an SVG in GBK drew blank); one that names none is UTF-8 anyway.
        response.content_type = mime
    response.headers['X-Content-Type-Options'] = 'nosniff'
    # PDF is exempt: browsers have refused to show a PDF under a restrictive
    # CSP (a 2018 report had Chrome blank one; Chromium 159 showed one under
    # `sandbox` and under the default plugin CSP alike, checked 2026-12-07;
    # Safari unchecked), and a PDF can't script this origin anyway.
    if essence != 'application/pdf':
        response.headers['Content-Security-Policy'] = MEDIA_CSP if essence.startswith(('audio/', 'video/')) else POST_CSP
    return response


@app.route('/image/<message_id>', methods=['GET'], defaults={'slug': None})
@app.route('/video/<message_id>', methods=['GET'], defaults={'slug': None})
@app.route('/file/<message_id>', methods=['GET'], defaults={'slug': None})
@app.route('/text/<message_id>', methods=['GET'], defaults={'slug': None})
@app.route('/b/<slug>/image/<message_id>', methods=['GET'])
@app.route('/b/<slug>/video/<message_id>', methods=['GET'])
@app.route('/b/<slug>/file/<message_id>', methods=['GET'])
@app.route('/b/<slug>/text/<message_id>', methods=['GET'])
def get_file(slug, message_id):
    state, perm, authed = resolve(slug, 'read')
    message_id = os.path.splitext(message_id)[0]  # tolerate an extension in the URL
    row = live_row(state, message_id)
    if row is None:
        abort(404, description="Message not found.")
    return send_post_file(state, row)


@app.route('/delete_all', methods=['POST'], defaults={'slug': None})
@app.route('/b/<slug>/delete_all', methods=['POST'])
def delete_all_messages(slug):
    '''Every post the board holds now; one that arrives meanwhile stays, whole. The clock moves even when a file could
    not be removed, as others may have been.'''
    state, perm, authed = resolve(slug, 'delete')
    left = 0
    for id in list(state.index):
        if delete_file_on_disk(state, id):
            state.index.pop(id, None)
        else:
            left += 1
    state.bump()
    if left:
        return jsonify({"success": False,
                        "message": f"{left} of the files could not be removed: these posts stay."}), 500
    return jsonify({"success": True, "message": "All messages have been deleted."})


@app.route('/delete/<message_id>', methods=['POST'], defaults={'slug': None})
@app.route('/b/<slug>/delete/<message_id>', methods=['POST'])
def delete_message(slug, message_id):
    state, perm, authed = resolve(slug, 'delete')
    if message_id in state.index:
        if not _purge(state, message_id):
            return jsonify({"success": False, "message": "The post's file could not be removed: the post stays."}), 500
        return jsonify({"success": True, "message": f"Message {message_id} deleted successfully."})
    return jsonify({"success": False, "message": "Message not found."})


# ---------------------------------------------------------------------------
# Routes — plugins
#
# A plugin never owns a route or a permission check. The core's fixed routes for a post resolve the board (read for a
# page, post for an action, so a locked board answers 401 as everywhere) before they take the registry, so a refused
# request does no plugin work, a reload's imports included; they find the post on that board only and check it is
# live before any plugin page or action runs; then Ctx.answer makes the plugin's answer inside the guard (an HTTP
# error it raises on purpose as given, anything else, or a status or header gunicorn would refuse, as a 500) and adds
# nosniff and, unless the answer sets its own or is a PDF, a strict default CSP; every answer of an action moves the
# board's clock. The static route has no board: it takes the registry (and may run a reload) for anyone, and makes its
# answer outside the guard (Werkzeug's own file sending, no plugin code). Fixed routes, because Flask 3.1 refuses
# add_url_rule once the app has answered a request.
#
# What the host contains (README "Security model"): an honest plugin's mistakes, anything it raises at import or in a
# hook and a return of the wrong type or shape made of ordinary objects, each costing that plugin's buttons or answer.
# An object whose special methods misreport or raise when inspected, code that changes the process, work a hook
# leaves to run after it returns, and a hung hook or import (a known limitation) are not contained: a plugin has the
# server's own rights.
# ---------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Post:
    '''One live post, read-only, as a plugin sees it.'''
    id: str
    board: str | None             # the board's slug, None for the public board
    type: str                     # text, image, video or file
    filename: str
    timestamp: int
    url: str                      # the core's file URL: <prefix>/<type>/<id>
    _path: str = dataclasses.field(repr=False)
    _text: str | None = dataclasses.field(repr=False, default=None)

    @property
    def size(self):
        return os.path.getsize(self._path)

    def text(self):
        '''A text post's content as /messages shows it (read once per list build); None for any other post.'''
        if self.type != 'text':
            return None
        return self._text if self._text is not None else read_text(self._path)

    def open(self):
        return open(self._path, 'rb')


def board_prefix(slug):
    return f'/b/{slug}' if slug else ''


def make_post(state, message_id, row, text=None):
    '''The Post for a live row of this board, or None when its file is outside the board's folder or gone.'''
    path = confined_path(state, row)
    if path is None:
        return None
    return Post(id=message_id, board=state.slug, type=row[3], filename=row[4], timestamp=int(float(row[1])),
                url=f'{board_prefix(state.slug)}/{row[3]}/{message_id}', _path=path, _text=text)


def log_plugin_failure(registry, name, hook):
    '''Print why a plugin hook failed (the traceback of what it raised: call it inside the except clause), once per
    kind of failure in a load: a hook that fails on every post must not print once per post, and a different failure
    of the same hook must still print. A kind is the plugin, the hook, the exception's type and the distinct lines its
    traceback runs through, in order (each frame's file and line, so two plugin lines that reach the same raise in a
    library are two kinds; a line run again, as by a recursion as deep as a visitor asks, counts once). Never the
    message, which may differ on every post (a visitor's file name), nor what the door refused (Unsendable): it refuses
    a status, a header's name and a header's value from three lines, so they are three kinds, and a second header
    refused for the same reason from the same plugin lines prints nothing (a header's name may be a visitor's text
    too). Through terminal_text, newlines and tabs kept, since that message may hold control characters.'''
    kind, _, tb = sys.exc_info()
    lines = []
    while tb is not None:
        lines.append((tb.tb_frame.f_code.co_filename, tb.tb_lineno))
        tb = tb.tb_next
    key = (name, hook, f'{kind.__module__}.{kind.__qualname__}', tuple(dict.fromkeys(lines)))
    if key in registry.logged:
        return
    registry.logged.add(key)
    print(terminal_text(f'plugin {name}: {hook} failed (printed once until the plugins reload)\n'
                        f'{traceback.format_exc().rstrip()}', keep='\n\t'))


BUTTON_KINDS = ('page', 'action')


def plugin_buttons(hook, plugin, ctx, post, can_post):
    '''One plugin's buttons for a post, shape-checked where they enter: a button is kept only as a dict with a
    non-empty str label, a kind of page or action, and a value that is a str or missing (None); an action button only
    for a visitor who may post. Runs inside guarded(): reading what a plugin returned runs its code too (a list or dict
    subclass runs its own methods as it is read).'''
    given = hook(post, ctx)
    if given is None:
        return []
    if not isinstance(given, (list, tuple)):
        raise TypeError(f'buttons returned a {type(given).__name__}, not a list')
    mine = []
    for button in given:
        if not isinstance(button, dict):
            continue
        label, kind, value = button.get('label'), button.get('kind'), button.get('value')
        if not (isinstance(label, str) and label and isinstance(kind, str) and kind in BUTTON_KINDS and
                (value is None or isinstance(value, str))):
            continue
        if kind == 'action' and not can_post:
            continue
        mine.append({'plugin': plugin.name, 'label': label, 'kind': kind, 'value': value})
    return mine


def message_buttons(registry, state, row, post, can_post):
    '''A post's buttons for /messages, from every loaded plugin with `buttons`, in name order, each
    {plugin, label, kind, value} (plugin_buttons). Nothing a plugin does can fail the list: a plugin that raises, in
    its hook or while what it returned is read, gives no buttons for the post (printed once per load).'''
    if post is None:
        return []
    out = []
    for plugin in registry.plugins.values():
        hook = plugin.hooks.get('buttons')
        if hook is None:
            continue
        out += guarded(lambda: plugin_buttons(hook, plugin, Ctx(registry, plugin, post, state, row), post, can_post),
                       lambda e: log_plugin_failure(registry, plugin.name, 'buttons')) or []
    return out


class Ctx:
    '''What a plugin hook gets beside the post: one plugin, one post, one request.'''
    def __init__(self, registry, plugin, post, state, row, in_action=False):
        self._registry, self._plugin, self._post = registry, plugin, post
        self._state, self._row, self._in_action = state, row, in_action
        self.name = plugin.name
        self.requires = plugin.requires

    def render(self, template, /, **vars):
        '''This plugin's templates/<template>, autoescaped whatever its name. `template` is positional only, so a
        variable may be named `template`; not `self`, which Jinja keeps for the template itself (the variable would be
        hidden, and the page show something else), so that one is refused.'''
        if 'self' in vars:
            raise TypeError("render(): a variable can't be named 'self', Jinja's own name for the template")
        return self._plugin.jinja.get_template(template).render(vars)

    def static_url(self, path):
        return f'/p/{self.name}/static/{path}'

    def url(self):
        return f'{board_prefix(self._post.board)}/p/{self.name}/{self._post.id}'

    def plugins(self):
        '''Every loaded plugin's own Ctx for this post, in name order (how preview finds its viewers).'''
        return [Ctx(self._registry, plugin, self._post, self._state, self._row)
                for plugin in self._registry.plugins.values()]

    def defines(self, hook):
        '''Whether this plugin's plugin.py held a function `hook` once imported (read at load, never asked again).'''
        return hook in self._plugin.hooks

    def call(self, hook):
        '''This plugin's hook(post, ctx); None when it has none or it raised anything (each kind of failure printed
        once in a load: log_plugin_failure).'''
        fn = self._plugin.hooks.get(hook)
        if fn is None:
            return None
        return guarded(lambda: fn(self._post, self), lambda e: log_plugin_failure(self._registry, self.name, hook))

    def answer(self, hook):
        '''This plugin's hook(post, ctx) as the whole answer to this request, made inside the guard: the door answers
        a page or an action with it, and preview a viewer's Open. What the hook returns goes through Flask's
        make_response; an HTTP error it raises (abort(404)) is its answer; an action that returns None answers 204
        (done, nothing to show). A body the hook generates is read and joined here, as the body and its
        Content-Length, so what it raises or yields wrong while it runs (an HTTP error too) is this plugin's answer or
        failure, never a cut-off answer or an error after the guard; a body marked direct_passthrough (a file from
        send_post or send_file) stays a stream. Never under a JavaScript type (JAVASCRIPT_TYPES): that goes out as
        text/plain, as a post's bytes do. Then finish_plugin_answer, which refuses a status or header gunicorn would.
        Anything else the hook raises, a page's None too (make_response refuses it), or a hook it doesn't have,
        answers 500, each kind of failure printed once in a load (log_plugin_failure): any visitor can repeat the
        request.'''
        def work():
            try:
                given = self._plugin.hooks[hook](self._post, self)
                response = (app.response_class(status=204) if given is None and self._in_action else
                            app.make_response(given))
                if not response.direct_passthrough:
                    response.set_data(response.get_data())
            except HTTPException as e:
                response = e.get_response()
            if media_essence(response.headers.get('Content-Type')) in JAVASCRIPT_TYPES:
                response.mimetype = 'text/plain'
            return finish_plugin_answer(response)
        response = guarded(work, lambda e: log_plugin_failure(self._registry, self.name, hook))
        return response if response is not None else finish_plugin_answer(InternalServerError().get_response())

    def anyone_may_post(self):
        '''Whether strangers may post to this post's board: there a viewer sends none under a page's type, HTML's or an SVG's.'''
        return anyone_may_post(self._state)

    def send_post(self, mime=None):
        '''The core's own sending of this post's bytes, inline (send_post_file).'''
        return send_post_file(self._state, self._row, mime)

    def post_text(self, text):
        '''In an action only: store `text` as a paste on the post's board (store_paste). The new post's id, or None
        when the text is blank. It carries the name of who tapped, which the page sends beside the button's value, and is
        a reply to the post it was tapped on, each where the board has that on. A page answers a GET, which passes with
        read permission, so it may not write.'''
        if not self._in_action:
            raise RuntimeError('post_text is for an action only: a page answers a GET, which needs read permission')
        return store_paste(self._state, text, **carried(self._state, request.form.get('name', ''), self._post.id))


# The core's CSP for a plugin answer that sets none. Each directive is one rule of the design: scripts only from
# wpaste's own files ('self', and no upload is ever sent as JavaScript: send_post_file); everything else from wpaste
# only, so no inline style or script; no <object> or <embed>; no form posts anywhere (a form can't post to the board
# with the visitor's login); no <base> to redirect relative URLs; no framing by other sites.
DEFAULT_PLUGIN_CSP = ("default-src 'self'; script-src 'self'; object-src 'none'; form-action 'none'; "
                      "base-uri 'none'; frame-ancestors 'self'")

# What gunicorn sends: a status of three digits and an optional reason, header names of token characters, header
# values of space, tab, printable ASCII and U+0080 to U+00FF (gunicorn 27.0.1: STATUS_RE and HEADER_VALUE_RE in
# gunicorn/http/wsgi.py, TOKEN_RE in gunicorn/http/message.py, after RFC 9110 and 9112; a test compares them with the
# installed gunicorn's). It answers anything else with a bare 500 of its own that names no plugin, while the test
# client sends it all, and Flask's own server everything but a character past U+00FF (it writes headers as Latin-1).
SENDABLE_STATUS = re.compile(r'[0-9]{3}(?: [ \t\x21-\x7e\x80-\xff]*)?')
SENDABLE_HEADER_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9a-zA-Z]+")
SENDABLE_HEADER_VALUE = re.compile(r'[ \t\x21-\x7e\x80-\xff]*')


class Unsendable(ValueError):
    '''A plugin answer's status or header that gunicorn would refuse (finish_plugin_answer). Its message names what
    was refused, the status or the header's name, for the log alone: log_plugin_failure keys on the exception's type
    and the lines its traceback runs through, so the three refusals, each raised from its own line here (a status, a
    header's name, a header's value), are three kinds, and what was refused never is.'''


def finish_plugin_answer(response):
    '''nosniff on every answer a plugin gives, and the strict default CSP on each one that sets no CSP of its own (an
    empty one counts as none), whatever its type: HTML, XHTML and SVG are not the only types that run script (an XML
    answer can hold XHTML), and on a style sheet, an image or a script that a page loads the policy does nothing. The
    one exception is a PDF, compared by its type's lowercased essence: a PDF can't script this origin, and browsers
    have refused to show one under a restrictive policy (a 2018 report had Chrome blank one whose policy forbids
    objects; Chromium 159, driven by Playwright, showed one under this default and under `sandbox` alike, checked
    2026-12-07; Safari unchecked). send_post_file sends one with no CSP, as /file does.
    Then the status and every header as they will be sent (get_wsgi_headers: Werkzeug turns an IRI in Location into a
    URI only then) are checked against what gunicorn sends (SENDABLE_*): one it would refuse (a curly quote or an en
    dash pasted into a policy, an escape character, a type of send_post's with a euro sign, a status of 1000) raises
    Unsendable (a ValueError), which inside Ctx.answer's guard is the plugin's 500, logged under its name once for each
    kind of refusal (a status, a header's name, a header's value). It names a header, never its value, which may be a
    secret, as gunicorn does.'''
    response.headers['X-Content-Type-Options'] = 'nosniff'
    if (media_essence(response.headers.get('Content-Type')) != 'application/pdf' and
            not (response.headers.get('Content-Security-Policy') or '').strip()):
        response.headers['Content-Security-Policy'] = DEFAULT_PLUGIN_CSP
    if not SENDABLE_STATUS.fullmatch(response.status):
        raise Unsendable(f'status {response.status!r} is not one gunicorn sends (three digits, then a reason)')
    for name, value in response.get_wsgi_headers(request.environ).to_wsgi_list():
        if not SENDABLE_HEADER_NAME.fullmatch(name):
            raise Unsendable(f'header {name!r} has a name gunicorn refuses (a space, say, or a colon)')
        if not SENDABLE_HEADER_VALUE.fullmatch(value):
            raise Unsendable(f'header {name!r} holds a character gunicorn refuses in a header')
    return response


@app.route('/p/<name>/<message_id>', methods=['GET', 'POST'], defaults={'slug': None})
@app.route('/b/<slug>/p/<name>/<message_id>', methods=['GET', 'POST'])
def plugin_post(slug, name, message_id):
    '''GET runs the plugin's page, POST its action (the button's value in the form field `value`). An action that ran
    moves the board's clock, whatever it answered and whatever it stored: it may have changed what any post's buttons
    are (a toggle that only the plugin knows), and stored before it failed or redirected, and a poll's clock moves
    whenever anything in the answer it guards changes, so every open page of the board fetches the list again (lesson
    2026-12-05). A request refused before the action runs (no permission, no such post or plugin, no action) moves
    nothing.'''
    in_action = request.method == 'POST'
    state, perm, authed = resolve(slug, 'post' if in_action else 'read')
    if in_action:
        request.stream              # the body is read here, whole (SmallBodyRequest), not inside the action
        resolve(slug, 'post')       # it may have taken hours: the board may have been closed or deleted meanwhile
    registry = plugins.take().on_board(state.slug)
    row = live_row(state, message_id)
    post = make_post(state, message_id, row) if row is not None else None
    plugin = registry.plugins.get(name)
    if post is None or plugin is None:
        abort(404)
    hook_name = 'action' if in_action else 'page'
    if hook_name not in plugin.hooks:
        abort(405, valid_methods=[method for method, h in (('GET', 'page'), ('POST', 'action')) if h in plugin.hooks])
    response = Ctx(registry, plugin, post, state, row, in_action).answer(hook_name)
    if in_action:
        state.bump()
    return response


@app.route('/p/<name>/static/<path:path>')
def plugin_static(name, path):
    '''A loaded plugin's static/ files: code only, no board, no permission. send_from_directory (Werkzeug's
    safe_join) refuses `..` and absolute paths and 404s a missing file; a path is never joined here by hand, since
    three `..` from a static folder reach the folder app.py is in, which under the example unit is also the working
    folder (.wpaste_secret, and boards.nsv at its default path).'''
    plugin = plugins.take().plugins.get(name)
    if plugin is None:
        abort(404)
    return finish_plugin_answer(send_from_directory(os.path.join(plugin.dir, 'static'), path))


# ---------------------------------------------------------------------------
# Compression
# ---------------------------------------------------------------------------
# Level 6, zlib's own default (Python's gzip.compress defaults to 9). Measured 2026-12-09 on a list shaped like the
# largest live board (377 text posts, median 757 B, p90 3.5 KB, and 71 media): ASCII, 687 KiB, gave 259 KiB at level 1
# in 5.9 ms, 216 KiB at 6 in 21 ms, 215 KiB at 9 in 29 ms; mostly CJK, 1042 KiB, gave 204 KiB at 1 in 5.5 ms, 145 KiB
# at 6 in 26 ms, 132 KiB at 9 in 200 ms. Level 6 is 17% (ASCII) to 29% (CJK) smaller than level 1 for 15 to 20 ms more
# per list; level 9 takes 1.4 times as long for 0.5% less (ASCII) and 7.6 times as long for 9% less (CJK).
COMPRESS_LEVEL = 6
# The smallest body compressed: above every break-even measured (2026-12-09; the size from which gzip -6 plus the
# 24 bytes of its `Content-Encoding: gzip` line is smaller than the body: a list of ASCII text 160 B, of CJK text 96,
# the page 176, CSS and JS 48, Markdown 160), so from here an answer saves bytes whatever its shape; below it are
# empty lists, short JSON and error pages, which gzip would grow or barely shrink.
COMPRESS_MIN = 256
# Routes whose answers are made in memory: the page and the curl view (index), the list (get_messages: the whole
# list comes encoded from its kept copy, list_response, and gets only its Vary here), a plugin's page or action
# (plugin_post; a body it sends as a stream, a post's bytes from ctx.send_post or a file from send_file, stays one).
COMPRESSED_ROUTES = frozenset({'index', 'get_messages', 'plugin_post'})
# Routes that send the files of a static folder: wpaste's own and a plugin's.
COMPRESSED_STATIC = frozenset({'static', 'plugin_static'})
# An answer that carries a board's posts and is made for each request, a short list or the curl view, goes as it is over
# this: gzip takes 25 ms a megabyte and more, on every such request. The page's first list (its newest 12 posts) is far
# under it, and so is the page. A plugin's page and a static file have no bound.
LIST_GZIP_MAX = 1024 * 1024
LIST_ROUTES = frozenset({'get_messages', 'index'})
# Text types besides text/*: the list, a script, an SVG picture.
COMPRESSIBLE_TYPES = frozenset({'application/json', 'application/javascript', 'image/svg+xml'})


def compressible_type(content_type):
    '''Whether an answer of this Content-Type is text that gzip shrinks: text/*, JSON, JavaScript or SVG.'''
    essence = media_essence(content_type)
    return essence.startswith('text/') or essence in COMPRESSIBLE_TYPES


@app.after_request
def compress_answer(response):
    '''Gzip an answer of a listed route, for a request that accepts gzip. Which answers is a list of routes, never a
    type alone:
    - Compressed: the routes whose answers wpaste makes in memory, the page and the curl view (index), the list
      (get_messages) and a plugin's page or action (plugin_post), unless its body is a stream (direct_passthrough: a
      post's bytes from ctx.send_post, any file a plugin sends); and the files of both static folders (static,
      plugin_static). The board's whole list comes already encoded from its kept copy (list_response: brotli or
      gzip, made at most once per change), so it only gets its Vary here.
    - Never: a post's bytes (/image, /video, /file, /text: a stream with ranges, often already compressed), the
      board's auth answers (/access, /setup, /login), /last-update (a few bytes, every 5 s), and every other route.
    Only a 200 of a text type (compressible_type) from COMPRESS_MIN bytes is compressed, and a short list or the curl
    view only up to LIST_GZIP_MAX. Every answer that may be
    (a listed route, a text type, not a stream) carries Vary: Accept-Encoding whatever its status and whether this
    request took gzip (a 304 sends what its 200 would, RFC 9110 15.4.5), and its strong ETag made weak: a weak tag may
    name representations that differ only in encoding (RFC 9110 8.8.1). Werkzeug compares If-None-Match weakly, so a
    revalidation still gets its 304. A compressed answer offers no ranges: one would be counted in the plain bytes; a
    range asked for is sent as plain bytes (a 206), with If-Range too, since Werkzeug drops a tag's weakness there
    (parse_if_range_header; a client may not send a weak tag in If-Range, RFC 9110 13.1.5). The quality of gzip is
    Werkzeug's reading of Accept-Encoding (a test pins the forms); a misread costs only a plain answer.
    BREACH (a secret's compressed size learned by adding text beside it): no compressed answer carries a secret beside
    text a visitor chooses. The page and the list carry posts, file names and board_fields, no token or CSRF value;
    whoever may add text to a board without its code may also read it (can: post needs append or public, both of
    which read), and the session cookie is SameSite=Lax, so another site's page can't make a logged-in browser fetch a
    private board's list. The EPUB reader's page carries a nonce made new for every answer, which no run of requests
    can learn. The one answer that pairs a secret with a visitor's text is /access (a candidate secret beside the
    display name from its query), and it is never compressed.'''
    endpoint = request.endpoint
    if not ((endpoint in COMPRESSED_STATIC or (endpoint in COMPRESSED_ROUTES and not response.direct_passthrough))
            and compressible_type(response.headers.get('Content-Type'))):
        return response
    response.vary.add('Accept-Encoding')
    tag, weak = response.get_etag()
    if tag is not None and not weak:
        response.set_etag(tag, weak=True)
    if response.status_code != 200 or 'Content-Encoding' in response.headers or not accepts_gzip():
        return response
    if endpoint in LIST_ROUTES and response.content_length > LIST_GZIP_MAX:
        return response
    response.direct_passthrough = False     # a static file is a stream: read it whole (it is a file of our own)
    data = response.get_data()
    if len(data) < COMPRESS_MIN:
        return response
    response.set_data(gzip_body(data))      # sets Content-Length
    response.headers['Content-Encoding'] = 'gzip'
    response.headers.pop('Accept-Ranges', None)
    return response


@app.after_request
def cache_versioned_static(response):
    '''A 200 of a static file asked for by its version, whose bytes have that version, is kept for a year and never
    revalidated (immutable). Decided from the bytes the answer sends: read once, here, hashed, and sent as read
    (Content-Length theirs), so a file replaced while the request is served (a deploy's git pull) is never kept under
    a version it doesn't have, whichever of its two versions the request read. Defined after compress_answer so that
    it runs first (after_request hooks run in reverse order): on the plain bytes, before the gzip. Every other answer
    keeps send_file's no-cache: a request with no version, or another (a page from before a deploy), gets the file as
    it is now and is revalidated on every load, as every static file was before; so does a 304 (no bytes to hash:
    send_file decides it from the file's size and time) and a 206 (no browser asks a range of the page's own files).
    A browser that revalidates a copy it holds for the year anyway is answered a 304 that is no-cache, and the copy it
    then keeps is revalidated on each load until the file changes (the page then names it by a new URL).'''
    version = request.args.get('v')
    if request.endpoint != 'static' or not version or response.status_code != 200:
        return response
    response.direct_passthrough = False     # a static file is a stream: read it whole, once (a file of our own)
    data = response.get_data()
    response.set_data(data)                 # sets Content-Length: the bytes read, not the size stat gave earlier
    if hashlib.sha256(data).hexdigest()[:STATIC_VERSION_LENGTH] == version:
        response.cache_control.no_cache = None
        response.cache_control.public = True
        response.cache_control.max_age = STATIC_MAX_AGE
        response.cache_control.immutable = True
    return response


# ---------------------------------------------------------------------------
# Routes — board access / auth lifecycle
# ---------------------------------------------------------------------------
@app.route('/b/<slug>/access', methods=['GET'])
def board_access(slug):
    '''Tell the client what to do for `slug`: open / setup / login. Not limited: the board's own page, /b/<slug>, tells
    as much to anyone who asks for it.'''
    cslug = canonical_slug(slug)
    if cslug is None:
        return jsonify({"ok": False, "message": "Invalid board name."}), 400
    if not boards.exists(cslug):
        candidate = new_secret()
        display = clean_display(request.args.get('display') or slug, cslug)    # what setup will store
        response = jsonify({"ok": True, "slug": cslug, "exists": False, "action": "setup",
                            "display": display, "secret": candidate,
                            "otpauth": provisioning_uri(candidate, display)})
        response.cache_control.no_store = True      # the board's secret, once it is set up with it
        return response
    m = boards.meta(cslug)
    authed = board_authed(cslug)
    action = 'open' if (authed or can(m['perm'], 'read', False)) else 'login'
    return jsonify({"ok": True, "slug": cslug, "exists": True, "action": action,
                    "perm": m['perm'], "authed": authed, "display": m['display']})


@app.route('/b/<slug>/setup', methods=['POST'])
def board_setup(slug):
    cslug = canonical_slug(slug)
    if cslug is None:
        return jsonify({"success": False, "message": "Invalid board name."}), 400
    if boards.exists(cslug):
        return jsonify({"success": False, "message": "Board already exists.", "exists": True}), 409
    secret = (request.form.get('secret') or '').strip()
    code = (request.form.get('code') or '').strip()
    if not valid_secret_form(secret):       # the form new_secret() makes: 32 characters of A-Z and 2-7
        return jsonify({"success": False, "message": "Invalid secret: use 32 characters of A-Z and 2-7."}), 400
    if not right_code(secret, code):        # a secret and a code of the client's own: nothing to guess here
        return jsonify({"success": False, "message": "Invalid code."}), 401
    # Atomic create: closes the check-then-create race where two concurrent
    # setups of the same new name would both succeed (the second resetting the
    # first's secret/session).
    # The display name is stored cut to DISPLAY_MAX characters (create does it), and the reply says what was stored.
    if boards.create(cslug, request.form.get('display') or slug, secret=secret) is None:
        return jsonify({"success": False, "message": "Board already exists.", "exists": True}), 409
    token = boards.issue_token(cslug)
    _set_session(cslug, token)
    return jsonify({"success": True, "slug": cslug, "perm": DEFAULT_PERM,
                    "authed": True, "display": boards.meta(cslug)['display']})


def bump_sessions(cslug):
    '''A login, or the logout of a live session, moves the board's clock, so every page of it that still polls fetches
    /messages again on its next poll and draws who is logged in now: a browser's tabs share one cookie, and a login
    may evict another session. A board that is not loaded has no page that polls it.'''
    state = boards.loaded_state(cslug)
    if state:
        state.bump()


def bump_loaded_boards():
    '''A plugin reload moves the clock of every loaded board, because the buttons in its list answer may have changed:
    a poll's clock moves whenever anything in the answer it guards changes. A board not loaded yet has no open page
    polling it. One that is being loaded builds its first list after this, with the new plugins.'''
    default_board.bump()
    for state in boards.loaded_states():
        state.bump()


@app.route('/b/<slug>/login', methods=['POST'])
def board_login(slug):
    cslug = canonical_slug(slug)
    if cslug is None or not boards.exists(cslug):
        return jsonify({"success": False, "message": "No such board."}), 404
    right, alone = boards.try_code(cslug, request.form.get('code') or request.headers.get('X-TOTP'),
                                   TOTP_BOARD_MAX_FAILURES)
    if right is None:
        return jsonify({"success": False, "message": "A code is six digits."}), 401
    if not right and not alone:         # the page keeps this code and sends the next two after it
        return jsonify({"success": False, "next_code": True,
                        "message": "Too many wrong codes were sent to this board today, so it asks for three in a row: "
                                   "enter each new one as soon as your app shows it."}), 429
    if not right:
        return jsonify({"success": False, "message": "Invalid code."}), 401
    token = boards.issue_token(cslug)
    _set_session(cslug, token)
    bump_sessions(cslug)
    m = boards.meta(cslug)
    return jsonify({"success": True, "slug": cslug, "perm": m['perm'],
                    "authed": True, "display": m['display']})


@app.route('/b/<slug>/logout', methods=['POST'])
def board_logout(slug):
    cslug = canonical_slug(slug)
    if cslug:
        token = (session.get('b') or {}).get(cslug)
        if boards.valid_token(cslug, token):     # a live session: logging out of nothing moves no clock
            boards.revoke_token(cslug, token)
            bump_sessions(cslug)
        _clear_session(cslug)
    return jsonify({"success": True})


# The longest retention a board may be given, as text. A century in seconds is 10 characters, and the page sends what
# was typed; the registry keeps the text, and writes it again at every login.
RETENTION_MAX_CHARS = 32


def board_switches(slug):
    '''What a board's owner can turn on or off there, in the order Settings shows it: the core's features, then the plugins
    that have a switch.'''
    on = switches_of(slug)
    named = [(name, name.capitalize()) for name in FEATURES]
    registry = plugins.take()       # held while it is walked: a reload empties a load that nobody holds (_drop_load)
    named += [(plugin.name, plugin.switch) for plugin in registry.plugins.values() if plugin.switch]
    return [{"name": name, "label": label, "on": on(name)} for name, label in named]


@app.route('/b/<slug>/settings', methods=['GET'])
def get_board_settings(slug):
    state, _, _ = resolve(slug, 'admin')
    return jsonify({"switches": board_switches(state.slug)})


@app.route('/b/<slug>/settings', methods=['POST'])
def board_settings(slug):
    form = request.form     # first: it can take any time to come, and the board be another one by then
    state, perm, authed = resolve(slug, 'admin')
    cslug = state.slug
    # Every field is checked before any is written: a refused change writes nothing and moves no clock. (A valid
    # perm written before an invalid retention was refused left the new perm in the registry under the old clock, and
    # the kept lists, which carry the board's perm under that clock, then showed the old perm's controls and buttons
    # to every request until the board's next change.)
    newperm = retention = None
    seconds = 0
    if 'perm' in form:
        newperm = form['perm'].strip()
        if newperm not in PERMS:
            return jsonify({"success": False, "message": "Invalid permission."}), 400
    if 'retention' in form:
        retention = form['retention'].strip()
        seconds = RETENTION_TIME
        if retention != '':
            try:
                if len(retention) > RETENTION_MAX_CHARS:
                    raise ValueError
                seconds = parse_duration(retention)
                if not seconds and re.search('[1-9]', retention):       # 0.5 comes to 0, which would mean never
                    raise ValueError
            except (ValueError, TypeError):
                return jsonify({"success": False, "message": "Auto-delete takes a number with s, m, h or d after "
                                "it (30m, 4h, 7d), or 0 for never."}), 400
    # Which features and plugins to turn on, and which off, by name, joined by commas, in one field or several; every other
    # stays as it is.
    on, off = ([name.strip().lower() for name in ','.join(form.getlist(field)).split(',') if name.strip()]
               for field in ('on', 'off'))
    if on or off:
        known = [switch['name'] for switch in board_switches(cslug)]
        for name in on + off:
            if name not in known:
                return jsonify({"success": False, "message": f"There is no switch {name!r} here, only {', '.join(known)}."}), 400
            if name in on and name in off:
                return jsonify({"success": False, "message": f"{name!r} can't be turned on and off at once."}), 400
    if 'dry_run' in form:         # nothing is written: how many posts the new retention would delete now
        now = time.time()
        return jsonify({"success": True, "deletes": sum(_stale(row, seconds, now) for _, _, row in live_rows(state))})
    if newperm is not None:
        boards.set_perm(cslug, newperm)
    if retention is not None:
        boards.set_retention(cslug, retention)
    if on or off:
        boards.set_switches(cslug, on, off)
    state.bump()
    m = boards.meta(cslug)
    if m is None:                     # deleted since resolve (the writes above found it gone too): as resolve answers
        abort(404)
    return jsonify({"success": True, "perm": m['perm'], "retention": m['retention']})


@app.route('/b/<slug>/delete_board', methods=['POST'])
def board_delete(slug):
    state, perm, authed = resolve(slug, 'admin')
    cslug = state.slug
    boards.delete(cslug)
    # The deleted board's clock moves, so a poll held on it answers now (and its page's next request meets the 404);
    # its rebuild skips a deleted board (build_list).
    state.bump()
    _clear_session(cslug)
    return jsonify({"success": True})


# ---------------------------------------------------------------------------
# Admin CLI: `python app.py admin <list|remove-board|regen-totp>`
# Run while the service is stopped (it mutates TSVZ-backed files the running
# process holds in memory). `admin plugins` is the exception, handled near the
# top of this file before any store opens (run_admin_plugins).
# ---------------------------------------------------------------------------
def run_admin(argv):
    import argparse
    parser = argparse.ArgumentParser(prog='app.py admin', description='wpaste board administration',
                                     epilog='app.py admin plugins [list | enable NAME | disable NAME] lists plugins and '
                                            'turns them on or off; unlike the commands above, it is safe while the '
                                            'server runs.')
    sub = parser.add_subparsers(dest='cmd', required=True)
    sub.add_parser('list', help='list boards')
    p_rm = sub.add_parser('remove-board', help='delete a board and all its data')
    p_rm.add_argument('slug')
    p_rg = sub.add_parser('regen-totp', help='issue a new TOTP secret (invalidates all sessions)')
    p_rg.add_argument('slug')
    args = parser.parse_args(argv)

    if args.cmd == 'list':
        rows = boards.list_boards()
        if not rows:
            print('No boards.')
        for m in rows:
            ntok = len([t for t in boards.registry[m['slug']][4].split(',') if t])
            # The display name is whatever the first visitor typed at setup: shown by terminal_name's rule.
            print(f"{m['slug']}\tperm={m['perm']}\tsessions={ntok}\tcreated={m['created']}"
                  f"\tdisplay={terminal_name(m['display'])}")
    elif args.cmd == 'remove-board':
        cslug = canonical_slug(args.slug)
        if cslug and boards.delete(cslug):
            print(f"Removed board '{cslug}'.")
        else:
            print(f"No such board: {args.slug}")
    elif args.cmd == 'regen-totp':
        cslug = canonical_slug(args.slug)
        if not cslug or not boards.exists(cslug):
            print(f"No such board: {args.slug}")
        else:
            secret = boards.regen_secret(cslug)
            m = boards.meta(cslug)
            print(f"New TOTP for board '{cslug}':")
            print(f"  secret:  {secret}")
            print(f"  otpauth: {provisioning_uri(secret, m['display'])}")
            print("All existing sessions were invalidated.")

    boards.registry.close()
    mainIndex.close()


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'admin':
        run_admin(sys.argv[2:])
    else:
        app.run(host=_config['HOST'], port=int(_config['PORT']), debug=bool(_config['DEBUG']))
