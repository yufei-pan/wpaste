import base64
import glob
import html
import html.parser
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import types
import unicodedata
import uuid

import pyotp
import pytest

import app as wpaste
from conftest import POLL_LINE, ROOT, WHATWG_JAVASCRIPT_TYPES, code_lines, messages, new_board, upload

PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64


def terminal_safe(text, keep=''):
    '''True when `text` holds nothing a terminal acts on, by the categories alone (Cc, Cf, Cs, Zl, Zp, minus the three
    text-shaping characters ZWNJ, ZWJ and the soft hyphen) and so apart from the rule under test: a test of the rule must
    not be built on the rule's own function.'''
    return all(c in keep or c in '\u200c\u200d\u00ad' or unicodedata.category(c) not in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp')
               for c in text)


def backdate(state, message_id, seconds, bump=True):
    '''Makes a post older by hand, as the passing of time does. A kept list is served while its board's clock reads
    the same, and a write to an index moves it, so by default so does this (a test that rewrites a row by hand stands
    in for the writer); `bump=False` is time passing alone, which moves no clock: the purge that finds the post
    expired moves it (a test that has the purge to prove uses it).'''
    row = state.index[message_id]
    state.index[message_id] = [str(float(row[1]) - seconds)] + list(row[2:])
    if bump:
        state.bump()


# --- permissions ---------------------------------------------------------------
@pytest.mark.parametrize('perm, can_read, can_post, can_delete', [
    ('private', False, False, False),
    ('read',    True,  False, False),
    ('append',  True,  True,  False),
    ('public',  True,  True,  True),
])
def test_anonymous_access_follows_the_board_level(client, perm, can_read, can_post, can_delete):
    slug, _ = new_board(client, perm)
    client.post(f'/b/{slug}/message', data={'message': 'owner note'})
    mid = messages(client, f'/b/{slug}')[0]['id']

    anon = wpaste.app.test_client()
    expect = lambda allowed: 200 if allowed else 401
    assert anon.get(f'/b/{slug}/messages').status_code == expect(can_read)
    assert anon.get(f'/b/{slug}/text/{mid}').status_code == expect(can_read)
    assert anon.get(f'/b/{slug}/last-update').status_code == expect(can_read)
    assert anon.post(f'/b/{slug}/message', data={'message': 'x'}).status_code == expect(can_post)
    assert anon.post(f'/b/{slug}/delete/{mid}').status_code == expect(can_delete)
    # Settings and board deletion always need the code.
    assert anon.post(f'/b/{slug}/settings', data={'perm': 'public'}).status_code == 401
    assert anon.post(f'/b/{slug}/delete_board').status_code == 401

def test_unknown_and_reserved_boards_are_404(client):
    assert client.get('/b/no-such-board/messages').status_code == 404
    assert client.get('/b/default/messages').status_code == 404
    assert client.get('/b/!!!/messages').status_code == 404

def test_default_board_has_no_admin_actions(client):
    assert client.post('/settings', data={'perm': 'private'}).status_code in (404, 405)


# --- setup, login, sessions ----------------------------------------------------
def test_setup_rejects_a_wrong_code(client):
    secret = pyotp.random_base32()
    r = client.post('/b/wrong-code-board/setup', data={'secret': secret, 'code': '000000'})
    assert r.status_code == 401
    assert client.get('/b/wrong-code-board/messages').status_code == 404

def test_setup_of_an_existing_board_is_refused(client):
    slug, _ = new_board(client)
    secret = pyotp.random_base32()
    r = wpaste.app.test_client().post(f'/b/{slug}/setup', data={'secret': secret, 'code': pyotp.TOTP(secret).now()})
    assert r.status_code == 409

def test_login_and_logout(client):
    slug, secret = new_board(client)
    other = wpaste.app.test_client()
    assert other.post(f'/b/{slug}/login', data={'code': '000000'}).status_code == 401
    assert other.post(f'/b/{slug}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200
    assert other.get(f'/b/{slug}/messages').status_code == 200
    assert other.post(f'/b/{slug}/logout').status_code == 200
    assert other.get(f'/b/{slug}/messages').status_code == 401

def test_login_and_logout_move_the_boards_clock(client):
    '''So every page of the board that still polls fetches /messages again on its next poll and draws who is logged in
    now (a browser's tabs share one cookie). A logout of no live session moves nothing.'''
    slug, secret = new_board(client, 'read')
    anon = wpaste.app.test_client()
    clock = lambda: anon.get(f'/b/{slug}/last-update').get_json()['last_update']
    before = clock()
    assert anon.post(f'/b/{slug}/logout').status_code == 200
    assert clock() == before
    other = wpaste.app.test_client()
    assert other.post(f'/b/{slug}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200
    after_login = clock()
    assert after_login > before
    replay = other.get_cookie('session').value
    assert other.post(f'/b/{slug}/logout').status_code == 200
    after_logout = clock()
    assert after_logout > after_login
    assert other.post(f'/b/{slug}/logout').status_code == 200     # logged out already
    other.set_cookie('session', replay)                           # the cookie of the session it ended
    assert other.post(f'/b/{slug}/logout').status_code == 200
    assert clock() == after_logout

def test_only_page_loads_logins_and_logouts_send_the_session_cookie(client):
    '''A browser's tabs share one cookie. A poll sent before a login in another tab and answered after it wrote back the
    cookie it carried, over the login's: the login was lost, and had used up one of the board's session slots. So a
    poll, /messages, a 401 or a static file sends no cookie; a login and a logout do, and so does a logged-in page load,
    which keeps the cookie's expiry counted from the last visit.'''
    slug, secret = new_board(client)
    shut, _ = new_board(wpaste.app.test_client())                 # a private board `client` is not logged in to
    sent = lambda r: [h for h in r.headers.getlist('Set-Cookie') if h.startswith('session=')]
    for path, status in ((f'/b/{slug}/last-update', 200), (f'/b/{slug}/messages', 200), ('/last-update', 200),
                         ('/messages', 200), (f'/b/{shut}/last-update', 401), (f'/b/{shut}/messages', 401),
                         ('/static/css/style.css', 200)):
        r = client.get(path)
        assert r.status_code == status, path
        assert sent(r) == [], path
    for page in (f'/b/{slug}', '/'):
        cookie = sent(client.get(page))
        assert len(cookie) == 1 and 'Expires=' in cookie[0], page
    assert client.get(f'/b/{slug}/messages').status_code == 200   # the refreshed cookie still holds the login
    assert sent(wpaste.app.test_client().get(f'/b/{slug}')) == []  # no session, nothing to refresh
    other = wpaste.app.test_client()
    assert len(sent(other.post(f'/b/{slug}/login', data={'code': pyotp.TOTP(secret).now()}))) == 1
    assert len(sent(other.post(f'/b/{slug}/logout'))) == 1
    assert other.get(f'/b/{slug}/messages').status_code == 401

def test_an_open_logged_in_page_asks_for_itself_once_a_day(client):
    '''The page load is what sends the cookie again (above), so a tab left open longer than the login's 31 days keeps it.'''
    lines = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert ("setInterval(function() { if (BOARD_AUTHED) fetch(api(''), { cache: 'no-store' }).catch(() => {}); }, "
            '24 * 60 * 60 * 1000);') in lines

def test_oldest_session_is_evicted(client):
    slug, secret = new_board(client)            # session 1
    for _ in range(wpaste.MAX_SESSIONS):        # sessions 2..MAX+1
        c = wpaste.app.test_client()
        assert c.post(f'/b/{slug}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200
    assert client.get(f'/b/{slug}/messages').status_code == 401
    assert c.get(f'/b/{slug}/messages').status_code == 200

def test_after_ten_wrong_codes_one_right_code_is_not_enough(client):
    slug, secret = new_board(client)
    other = wpaste.app.test_client()
    for _ in range(wpaste.TOTP_BOARD_MAX_FAILURES):
        assert other.post(f'/b/{slug}/login', data={'code': '000000'}).status_code == 401
    assert other.post(f'/b/{slug}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 429

def test_headless_totp_header(client):
    slug, secret = new_board(client)
    anon = wpaste.app.test_client()
    assert anon.get(f'/b/{slug}/messages').status_code == 401
    assert anon.get(f'/b/{slug}/messages', headers={'X-TOTP': pyotp.TOTP(secret).now()}).status_code == 200
    # The code must not come from the form body.
    assert anon.post(f'/b/{slug}/message', data={'message': 'x', 'totp': pyotp.TOTP(secret).now()}).status_code == 401


# --- uploads and file serving --------------------------------------------------
def test_uploaded_html_is_sandboxed(client):
    upload(client, 'file', b'<script>alert(1)</script>', 'evil.html')
    r = client.get(messages(client)[0]['content'])
    assert r.status_code == 200
    assert r.headers['Content-Security-Policy'] == wpaste.POST_CSP
    assert r.headers['X-Content-Type-Options'] == 'nosniff'

def policy(csp):
    return dict((part.split()[0], part.split()[1:]) for part in csp.split('; '))

def test_a_posts_own_bytes_load_no_style_sheet_font_picture_script_or_frame_from_elsewhere(client):
    '''A page opened from its post runs no script, but what it loads tells another site about the visitor. So it may load
    only what the file holds (data:, an inline style): no directive names a scheme or a host but data:, and a data: style
    sheet may name nothing more than the file may (a font, a picture, another sheet). A browser's own resource hint (a
    <link> that connects or fetches ahead) is not a load a policy holds. The page and the plugins are sent under policies
    of their own.'''
    assert policy(wpaste.POST_CSP) == {
        'sandbox': [], 'default-src': ["'none'"], 'style-src': ["'unsafe-inline'", 'data:'], 'img-src': ['data:'],
        'media-src': ['data:'], 'font-src': ['data:']}
    upload(client, 'image', b'\x89PNG\r\n\x1a\n' + b'\x00' * 64, 'dot.png')
    upload(client, 'file', b'<svg xmlns="http://www.w3.org/2000/svg"/>', 'x.svg')
    upload(client, 'file', b'<p>hi</p>', 'x.html')
    for m in messages(client):
        assert client.get(m['content']).headers.getlist('Content-Security-Policy') == [wpaste.POST_CSP], m['type']
    assert wpaste.POST_CSP not in (wpaste.PAGE_CSP, wpaste.DEFAULT_PLUGIN_CSP)

def test_a_video_or_sound_keeps_the_boards_origin_to_load_itself_again(client):
    '''Opened by its own address, a video or a sound plays in a page the browser makes around it, which loads it again:
    without an origin Chromium plays nothing, and WebKit asks for 'self'. That page still runs no script (no
    allow-scripts) and sends no form (no allow-forms). Only an audio/ or video/ type gets this; the rest is POST_CSP's.'''
    assert policy(wpaste.MEDIA_CSP) == {**policy(wpaste.POST_CSP), 'sandbox': ['allow-same-origin'],
                                        'media-src': ["'self'", 'data:']}
    for name in ('a.mp4', 'a.webm', 'a.mp3', 'a.wav'):
        upload(client, 'file', b'not really', name)
    sent = [client.get(m['content']) for m in messages(client)]
    assert sorted(r.mimetype.split('/')[0] for r in sent) == ['audio', 'audio', 'video', 'video']
    for r in sent:
        assert r.headers.getlist('Content-Security-Policy') == [wpaste.MEDIA_CSP], r.mimetype
    row = uploaded_row(client, b'bytes', 'x.bin')
    with wpaste.app.test_request_context():
        for asked, csp in (('AUDIO/Ogg; codecs=opus', wpaste.MEDIA_CSP), ('video/mp4', wpaste.MEDIA_CSP),
                           ('text/plain', wpaste.POST_CSP), ('image/png', wpaste.POST_CSP)):
            response = wpaste.send_post_file(wpaste.default_board, row, asked)
            assert response.headers['Content-Security-Policy'] == csp, asked

@pytest.mark.parametrize('perm, sent', [('private', 'image/svg+xml'), ('read', 'image/svg+xml'),
                                        ('append', 'application/octet-stream'), ('public', 'application/octet-stream')])
def test_an_svg_file_is_a_download_where_strangers_may_post(client, perm, sent):
    '''A browser draws an SVG as a picture, for as long as its maker likes, only when it comes as image/svg+xml: on a
    board anyone may post to it comes as octet-stream, a download, so no post's picture draws it in a visitor's tab.
    The board's permission is read as the file is asked for.'''
    slug, _ = new_board(client, perm)
    for name in ('x.svg', 'Y.SVG', 'z.svgz'):
        upload(client, 'file', b'<svg xmlns="http://www.w3.org/2000/svg"/>', name, prefix=f'/b/{slug}')
    listed = messages(client, prefix=f'/b/{slug}')
    for m in listed:
        r = client.get(m['content'])
        assert r.headers['Content-Type'].split(';')[0] == sent, m['filename']
        assert r.headers['Content-Disposition'].startswith('inline; filename=' + m['filename'])
        assert r.headers['X-Content-Type-Options'] == 'nosniff'
    other = 'read' if sent == 'application/octet-stream' else 'append'
    assert client.post(f'/b/{slug}/settings', data={'perm': other}).status_code == 200
    assert client.get(listed[0]['content']).headers['Content-Type'].split(';')[0] != sent

@pytest.mark.parametrize('name, sent', [('x.svg', 'image/svg+xml'), ('x.xhtml', 'application/xhtml+xml'),
                                        ('x.xml', None), ('x.txt', 'text/plain; charset=utf-8')])
def test_an_xml_file_goes_out_with_no_charset(client, name, sent):
    '''A charset in the header wins over the encoding the file names itself, and browsers drew an SVG in GBK blank.'''
    slug, _ = new_board(client)
    data = '<?xml version="1.0" encoding="GBK"?><svg xmlns="http://www.w3.org/2000/svg">\u4f60</svg>'.encode('gbk')
    upload(client, 'file', data, name, prefix=f'/b/{slug}')
    [m] = messages(client, prefix=f'/b/{slug}')
    r = client.get(m['content'])
    # The system's own list says which of XML's two types a .xml is.
    assert r.data == data and r.headers['Content-Type'] in ([sent] if sent else ['text/xml', 'application/xml'])
    if name == 'x.svg':
        assert client.get(f'/b/{slug}/p/preview/{m["id"]}').headers['Content-Type'] == sent

def test_on_the_default_board_an_svg_file_is_a_download_but_a_viewers_type_is_kept(client):
    '''The default board is one anyone may post to. A viewer plugin that passes a type of its own to send_post keeps it.'''
    row = uploaded_row(client, b'<svg xmlns="http://www.w3.org/2000/svg"/>', 'x.svg')
    assert client.get(messages(client)[0]['content']).headers['Content-Type'] == 'application/octet-stream'
    with wpaste.app.test_request_context():
        response = wpaste.send_post_file(wpaste.default_board, row, 'image/svg+xml')
    assert response.mimetype == 'image/svg+xml' and response.headers['Content-Security-Policy'] == wpaste.POST_CSP

def test_pdf_is_not_sandboxed(client):
    upload(client, 'file', b'%PDF-1.4\n%%EOF', 'doc.pdf')
    r = client.get(messages(client)[0]['content'])
    assert r.headers['Content-Type'] == 'application/pdf'
    assert 'Content-Security-Policy' not in r.headers

@pytest.mark.parametrize('name', ['x.js', 'x.mjs', 'X.JS'])
def test_a_javascript_post_is_served_as_plain_text(client, name):
    '''`script-src 'self'` covers every post's URL, so a post is never sent under a JavaScript type: with nosniff a
    browser then refuses to run it as a script on any page.'''
    upload(client, 'file', b'alert(1)', name)
    r = client.get(messages(client)[0]['content'])
    assert r.mimetype == 'text/plain'
    assert r.headers['X-Content-Type-Options'] == 'nosniff'
    assert r.headers['Content-Security-Policy'] == wpaste.POST_CSP

# The type each is sent under where strangers may post: a `data:` name is only a name, and one that ends in an
# SVG's extension is an SVG by that, so the board's own rule makes it a download.
DATA_NAMES = ['data:image/svg+xml x,a', 'DATA:IMAGE/SVG+XML X,A', 'data:image/svg+xml x,a.svg',
              'DATA:IMAGE/SVG+XML X,A.SVG', 'data:text/javascript x,a', 'DATA:TEXT/JAVASCRIPT X,A',
              'data:\u6587/x,a', 'data:\u00e9/x,a']

@pytest.mark.parametrize('name', DATA_NAMES)
@pytest.mark.parametrize('perm', [None, 'append'])          # None: the public board
def test_a_name_never_states_its_own_type(client, perm, name):
    '''The type by name comes from the extension alone. mimetypes reads a name that starts `data:` as an address and
    gives the type written in it, which is one no check here knows and a browser still takes.'''
    prefix = f'/b/{new_board(client, perm)[0]}' if perm else ''
    upload(client, 'file', b'plain bytes', name, prefix=prefix)
    r = client.get(messages(client, prefix=prefix)[0]['content'])
    assert r.status_code == 200 and r.data == b'plain bytes'
    assert r.headers['Content-Type'] == 'application/octet-stream'
    assert r.headers['Content-Type'].isascii() and r.headers['Content-Disposition'].isascii()

@pytest.mark.parametrize('name, sent', [('x.svg', 'image/svg+xml'), ('a#1.svg', 'image/svg+xml'),
                                        ('a.mp4', 'video/mp4'), ('report: final.html', 'text/html')])
def test_an_ordinary_name_keeps_its_type(client, name, sent):
    slug, _ = new_board(client, 'private')
    upload(client, 'file', b'plain bytes', name, prefix=f'/b/{slug}')
    r = client.get(messages(client, prefix=f'/b/{slug}')[0]['content'])
    assert r.headers['Content-Type'].split(';')[0] == sent

def uploaded_row(client, data, name):
    upload(client, 'file', data, name)
    return wpaste.mainIndex[messages(client)[0]['id']]

def test_the_javascript_types_are_the_whatwg_list():
    assert len(WHATWG_JAVASCRIPT_TYPES) == len(set(WHATWG_JAVASCRIPT_TYPES)) == 16
    assert wpaste.JAVASCRIPT_TYPES == frozenset(WHATWG_JAVASCRIPT_TYPES)

@pytest.mark.parametrize('asked', [*WHATWG_JAVASCRIPT_TYPES, 'TEXT/JavaScript; charset=utf-8'])
def test_send_post_file_never_sends_javascript_whatever_it_is_asked_for(client, asked):
    row = uploaded_row(client, b'alert(1)', 'x.bin')
    with wpaste.app.test_request_context():
        response = wpaste.send_post_file(wpaste.default_board, row, asked)
    assert response.mimetype == 'text/plain'
    assert response.headers['X-Content-Type-Options'] == 'nosniff'

def test_send_post_file_takes_the_type_it_is_given(client):
    row = uploaded_row(client, b'%PDF-1.4\n%%EOF', 'doc.bin')
    with wpaste.app.test_request_context():
        pdf = wpaste.send_post_file(wpaste.default_board, row, 'application/pdf')
        text = wpaste.send_post_file(wpaste.default_board, row, 'text/plain; charset=utf-8')
        utf16 = wpaste.send_post_file(wpaste.default_board, row, 'text/plain; charset=utf-16')
        bare = wpaste.send_post_file(wpaste.default_board, row, 'text/plain')
    assert pdf.mimetype == 'application/pdf' and 'Content-Security-Policy' not in pdf.headers
    assert text.mimetype == 'text/plain' and text.headers['Content-Security-Policy'] == wpaste.POST_CSP
    assert text.headers['Content-Type'] == bare.headers['Content-Type'] == 'text/plain; charset=utf-8'   # one charset
    assert utf16.headers['Content-Type'] == 'text/plain; charset=utf-16'
    for response in (pdf, text, utf16, bare):
        assert response.headers['Content-Disposition'].startswith('inline')
        assert response.headers['X-Content-Type-Options'] == 'nosniff'

def test_a_post_is_sent_with_ranges(client):
    upload(client, 'file', b'%PDF-1.4\n%%EOF', 'doc.pdf')
    r = client.get(messages(client)[0]['content'], headers={'Range': 'bytes=0-3'})
    assert r.status_code == 206 and r.data == b'%PDF'

def test_unrecognised_image_is_kept_as_a_file(client):
    r = upload(client, 'image', b'<svg xmlns="http://www.w3.org/2000/svg"/>', 'x.svg')
    assert r.status_code == 200 and r.get_json()['success']
    assert [(m['type'], m['filename']) for m in messages(client)] == [('file', 'x.svg')]

def test_video_without_extension_is_accepted(client):
    upload(client, 'video', b'\x00\x00\x00\x18ftypmp42', 'clip')
    assert [(m['type'], m['filename']) for m in messages(client)] == [('video', 'clip')]

def test_image_links_are_served_without_a_redirect(client):
    upload(client, 'image', PNG, 'p.png')
    m = messages(client)[0]
    assert m['type'] == 'image'
    r = client.get(m['content'])
    assert r.status_code == 200 and r.headers['Content-Type'] == 'image/png'

def test_large_text_message(client):
    '''A paste over Flask's default form limit (500 KB) is taken whole; over 64 KiB it is kept as a file.'''
    big = 'x' * 600_000
    r = client.post('/message', data={'message': big}, content_type='multipart/form-data')
    assert r.status_code == 200
    [m] = messages(client)
    assert m['type'] == 'file' and client.get(m['content']).data == big.encode()

def test_files_outside_the_board_are_never_served(client, tmp_path):
    outside = tmp_path / 'secret.txt'
    outside.write_text('not yours')
    wpaste.mainIndex['evil1234'] = [str(time.time()), str(outside), 'file', 'secret.txt']
    assert client.get('/file/evil1234').status_code == 404

def test_files_on_a_private_board_need_the_code(client):
    slug, _ = new_board(client)
    upload(client, 'file', b'data', 'f.bin', prefix=f'/b/{slug}')
    link = messages(client, f'/b/{slug}')[0]['content']
    assert client.get(link).status_code == 200
    assert wpaste.app.test_client().get(link).status_code == 401


# --- delete, retention, sweep --------------------------------------------------
def test_delete_removes_the_file(client):
    client.post('/message', data={'message': 'secret-pw'})
    m = messages(client)[0]
    assert client.post(f"/delete/{m['id']}").get_json()['success']
    assert messages(client) == []
    assert glob.glob(f"messages/*/{m['id']}*") == []

def test_delete_of_a_missing_file_still_succeeds(client):
    client.post('/message', data={'message': 'already gone'})
    mid = messages(client)[0]['id']
    os.remove(wpaste.mainIndex[mid][2])
    assert client.post(f'/delete/{mid}').get_json()['success']

def test_delete_all_needs_permission(client):
    slug, _ = new_board(client, 'append')
    client.post(f'/b/{slug}/message', data={'message': 'keep me'})
    assert wpaste.app.test_client().post(f'/b/{slug}/delete_all').status_code == 401
    assert client.post(f'/b/{slug}/delete_all').status_code == 200
    assert messages(client, f'/b/{slug}') == []

def test_expired_messages_disappear(client, monkeypatch):
    client.post('/message', data={'message': 'old news'})
    mid = messages(client)[0]['id']
    backdate(wpaste.default_board, mid, 7200, bump=False)       # no writer: the purge below moves the clock
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 3600)
    assert client.get(f'/text/{mid}').status_code == 404
    assert messages(client) == []
    assert glob.glob(f'messages/*/{mid}*') == []

class IndexSeenWhileAnotherThreadPurges:
    '''A board's index as one thread of a purge reads it, with another thread's purge of the same row landing right
    after this thread's `after`-th read of the index (a membership check, a get or an item read): the real purge of the
    row, files and clock included, runs there, as the sweep's, a list's build or a delete would at that moment.'''
    def __init__(self, real, after, lands):
        self.real, self.after, self.lands, self.reads = real, after, lands, 0

    def _read(self):
        self.reads += 1
        if self.reads == self.after:
            self.lands()

    def __contains__(self, key):
        found = key in self.real
        self._read()
        return found

    def get(self, key, default=None):
        row = self.real.get(key, default)
        self._read()
        return row

    def __getitem__(self, key):
        row = self.real[key]
        self._read()
        return row

    def __delitem__(self, key):
        del self.real[key]

    def __iter__(self):                         # a snapshot of the keys, as `list(index)` takes it (no read counted)
        return iter(list(self.real))

@pytest.mark.parametrize('after', [1, 2])
def test_a_row_purged_by_another_thread_meanwhile_is_not_an_error(client, after):
    '''The sweep, a list's build (live_rows) and a delete can each purge the same expired row: whichever comes second
    finds it gone, wherever the first one landed among its reads of the index (after the membership check of _purge,
    after the read of the row in delete_file_on_disk). A row already gone is not an error: a check of the row followed
    by a read of it let the second raise KeyError, a 500 for a request and a failed sweep of the board.'''
    client.post('/message', data={'message': 'expired'})
    mid = messages(client)[0]['id']
    state, landed = wpaste.default_board, []
    path = state.index[mid][2]
    index = IndexSeenWhileAnotherThreadPurges(state.index, after, lambda: landed.append(wpaste._purge(state, mid)))
    wpaste._purge(types.SimpleNamespace(index=index, bump=state.bump), mid)
    assert landed and index.reads >= after
    assert mid not in state.index and not os.path.exists(path)

def purged_right_after_its_first_read(client, monkeypatch):
    '''A post on the default board, and the board's index as one thread reads it with another thread's real purge of
    the post landing right after that thread's first read of its row. Returns (state, id, path, index, landed).'''
    client.post('/message', data={'message': 'purged meanwhile'})
    state = wpaste.default_board
    mid = next(iter(state.index))
    path, real, landed = state.index[mid][2], state.index, []
    purging = types.SimpleNamespace(index=real, bump=state.bump)
    index = IndexSeenWhileAnotherThreadPurges(real, 1, lambda: landed.append(wpaste._purge(purging, mid)))
    monkeypatch.setattr(state, 'index', index)
    return state, mid, path, index, landed

@pytest.mark.parametrize('reader', ['live_rows', 'live_row'])
def test_a_row_purged_after_its_first_read_is_no_error_for_a_list_or_a_post(client, monkeypatch, reader):
    '''live_rows (a list's build, which the curl view is printed from too, and the sweep) and live_row (the routes of
    one post) read a row once, with `get`: a check of the row followed by a read of it let a purge by another thread
    between the two raise KeyError. The purge lands right after the first read of the row (the membership check, in the
    version that checked first).'''
    state, mid, path, index, landed = purged_right_after_its_first_read(client, monkeypatch)
    if reader == 'live_rows':
        assert wpaste.live_rows(state) == []                    # the row was read, its file is gone: purged again
    else:
        row = wpaste.live_row(state, mid)                       # read before the purge landed: its file is gone
        assert row is None or not os.path.exists(row[2])
    assert landed and index.reads >= 1
    assert mid not in index.real and not os.path.exists(path)

@pytest.mark.parametrize('route', ['messages', 'file', 'curl', 'sweep'])
def test_a_post_purged_meanwhile_is_no_error_through_the_routes_or_the_sweep(client, monkeypatch, capsys, route):
    '''The same purge, met through the routes: the list is 200 without the post, the curl view is 200, the post's file
    is a 404 (not a 500), and the sweep of the board doesn't fail.'''
    state, mid, path, index, landed = purged_right_after_its_first_read(client, monkeypatch)
    if route == 'messages':
        r = client.get('/messages')
        assert r.status_code == 200 and r.get_json()['messages'] == []
    elif route == 'file':
        assert client.get(f'/text/{mid}').status_code == 404
    elif route == 'curl':
        assert client.get('/', headers={'User-Agent': 'curl/8.5.0'}).status_code == 200
    else:
        capsys.readouterr()
        wpaste.sweep()
        assert 'failed' not in capsys.readouterr().out
    assert landed and mid not in index.real and not os.path.exists(path)

def test_board_retention_overrides_the_site_default(client, monkeypatch):
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 3600)
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/settings', data={'retention': '0'})     # keep forever
    client.post(f'/b/{slug}/message', data={'message': 'evergreen'})
    mid = messages(client, f'/b/{slug}')[0]['id']
    backdate(wpaste.boards.state(slug), mid, 86400 * 30)
    assert [m['id'] for m in messages(client, f'/b/{slug}')] == [mid]

def test_sweep_expires_boards_nobody_opens(client, monkeypatch):
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'forgotten'})
    index = wpaste.boards.state(slug).index
    mid = next(iter(index))
    backdate(wpaste.boards.state(slug), mid, 7200)
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 3600)
    wpaste.sweep()
    assert mid not in index
    assert glob.glob(f'{wpaste.BOARDS_DIR}{slug}/*/{mid}*') == []


# --- board settings and deletion -----------------------------------------------
@pytest.mark.parametrize('value', ['-1', '-5m', 'inf', 'nan', 'soon', '0.5', '0.01m'])
def test_settings_reject_bad_retention(client, value):
    slug, _ = new_board(client)
    r = client.post(f'/b/{slug}/settings', data={'retention': value})
    assert r.status_code == 400 and '30m, 4h, 7d' in r.get_json()['message']
    assert wpaste.boards.meta(slug)['retention'] == ''

@pytest.mark.parametrize('value', ['0', '7d', '90', ''])
def test_settings_accept_good_retention(client, value):
    slug, _ = new_board(client)
    r = client.post(f'/b/{slug}/settings', data={'retention': value})
    assert r.status_code == 200 and r.get_json()['retention'] == value

def test_a_dry_run_of_the_settings_counts_what_they_would_delete_and_writes_nothing(client, monkeypatch):
    slug, _ = new_board(client, 'append')
    for age in (10, 50, 7200):
        client.post(f'/b/{slug}/message', data={'message': f'{age} s old'})
        newest = messages(client, f'/b/{slug}')[0]['id']
        backdate(wpaste.boards.state(slug), newest, age)
    before = wpaste.boards.meta(slug)
    def deletes(**form):
        r = client.post(f'/b/{slug}/settings', data={'perm': 'read', 'dry_run': '1', **form})
        assert r.status_code == 200 and wpaste.boards.meta(slug) == before
        return r.get_json()['deletes']
    assert [deletes(retention=value) for value in ('30', '1m', '4h', '0', '')] == [2, 1, 0, 0, 0]
    assert deletes(retention='30', dry_run='') == 2             # sent with no value: still only asked
    monkeypatch.setattr(wpaste, 'RETENTION_TIME', 3600)
    wpaste.boards.set_retention(slug, '0')
    before = wpaste.boards.meta(slug)
    assert deletes() == 0                                       # the permission alone deletes nothing
    assert deletes(retention='') == 1                           # back to the site's default
    stranger = wpaste.app.test_client()                         # who may not save may not ask
    assert stranger.post(f'/b/{slug}/settings', data={'retention': '30', 'dry_run': '1'}).status_code == 401
    assert client.post(f'/b/{slug}/settings', data={'retention': 'soon', 'dry_run': '1'}).status_code == 400
    assert len(messages(client, f'/b/{slug}')) == 3
    # Without it the same change is made at once, whoever sends it.
    assert client.post(f'/b/{slug}/settings', data={'retention': '30'}).status_code == 200
    assert len(messages(client, f'/b/{slug}')) == 1

def test_settings_reject_unknown_permission(client):
    slug, _ = new_board(client)
    assert client.post(f'/b/{slug}/settings', data={'perm': 'everyone'}).status_code == 400

@pytest.mark.parametrize('form', [{'perm': 'read', 'retention': 'soon'}, {'retention': '7d', 'perm': 'everyone'},
                                  {'perm': 'read', 'retention': '-1'}])
def test_a_refused_settings_change_writes_nothing_and_moves_no_clock(client, form):
    '''Both fields are checked before either is written: a valid permission beside an invalid retention (or the other
    way round) is refused whole. (The permission was written first and the clock never moved, so the board's kept lists
    went on showing the old permission's controls and buttons to every request until its next change.)'''
    wpaste.plugins.take()       # loaded first: a first load moves every clock, and a list built across it isn't kept
    slug, _ = new_board(client, 'append')
    state = wpaste.boards.state(slug)
    kept = client.get(f'/b/{slug}/messages').get_json()              # a list kept before the refused change
    before, clock = wpaste.boards.meta(slug), state.last_update
    wpaste.board_lists._pending.clear()
    assert client.post(f'/b/{slug}/settings', data=form).status_code == 400
    assert wpaste.boards.meta(slug) == before
    assert state.last_update == clock and not wpaste.board_lists._pending
    assert client.get(f'/b/{slug}/messages').get_json() == kept       # the kept list, as it was, still the board's

def test_both_settings_fields_are_written_by_one_change(client):
    slug, _ = new_board(client, 'append')
    state = wpaste.boards.state(slug)
    clock = state.last_update
    r = client.post(f'/b/{slug}/settings', data={'perm': 'read', 'retention': '7d'})
    assert r.status_code == 200 and r.get_json() == {'success': True, 'perm': 'read', 'retention': '7d'}
    assert {k: wpaste.boards.meta(slug)[k] for k in ('perm', 'retention')} == {'perm': 'read', 'retention': '7d'}
    assert state.last_update != clock                                 # the one change moves the clock, once written

@pytest.mark.parametrize('form', [{'perm': 'read'}, {'retention': '7d'}, {'perm': 'read', 'retention': '7d'}])
def test_a_settings_save_racing_a_board_delete_answers_404_not_500(client, monkeypatch, form):
    '''The board is deleted after resolve found it and the fields were checked, right before the answer reads its
    settings back (the delete lands in the clock's move): the answer is the 404 resolve gives a board that is not
    there, as a request that came a moment later would get, not a 500 from a missing row.'''
    slug, _ = new_board(client, 'append')
    state = wpaste.boards.state(slug)
    bump = state.bump

    def deleted_first():
        assert wpaste.boards.delete(slug)
        return bump()
    monkeypatch.setattr(state, 'bump', deleted_first)
    assert client.post(f'/b/{slug}/settings', data=form).status_code == 404
    assert wpaste.boards.meta(slug) is None

def test_delete_board(client):
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'bye'})
    assert client.post(f'/b/{slug}/delete_board').status_code == 200
    assert client.get(f'/b/{slug}/messages').status_code == 404
    assert not os.path.exists(os.path.join(wpaste.BOARDS_DIR, slug))
    assert wpaste.boards.state(slug) is None


def test_the_cookie_key_file_is_0600_whatever_the_umask_and_a_looser_one_is_refused(tmp_path, capsys):
    """The key signs every login cookie: its file is written 0600 even under an open umask, read back as the key, and
    one that group or others may read or write is refused (it may already be exposed), so a fresh key is made."""
    path = str(tmp_path / '.wpaste_secret')
    umask = os.umask(0)
    try:
        wpaste._persist_secret(path, 'key')
    finally:
        os.umask(umask)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert wpaste._load_existing_secret(path) == 'key'
    for mode in (0o640, 0o604, 0o620, 0o602, 0o610, 0o601):
        os.chmod(path, mode)
        assert wpaste._load_existing_secret(path) is None, oct(mode)
        assert 'insecure permissions' in capsys.readouterr().out


def test_resolve_secret_key_keeps_one_key_and_replaces_a_loose_one(tmp_path, monkeypatch, capsys):
    """A configured key wins and writes nothing; with none, a key is made, written to .wpaste_secret in the working
    folder (0600) and read back on the next start, so logins survive a restart; a file group or others may read is
    refused with a warning and replaced by a fresh 0600 key."""
    monkeypatch.chdir(tmp_path)
    assert wpaste.resolve_secret_key({'SECRET_KEY': 'configured'}) == 'configured'
    assert not os.path.exists('.wpaste_secret')
    made = wpaste.resolve_secret_key({'SECRET_KEY': ''})
    assert len(made) >= 64 and stat.S_IMODE(os.stat('.wpaste_secret').st_mode) == 0o600
    assert open('.wpaste_secret').read() == made
    assert wpaste.resolve_secret_key({}) == made
    os.chmod('.wpaste_secret', 0o644)
    fresh = wpaste.resolve_secret_key({})
    assert fresh != made and 'insecure permissions' in capsys.readouterr().out
    assert stat.S_IMODE(os.stat('.wpaste_secret').st_mode) == 0o600 and open('.wpaste_secret').read() == fresh


def test_a_cookie_key_that_cannot_be_read_stops_the_start(tmp_path, monkeypatch):
    """A new key in its place would end every login. One that can only be read is used as it is."""
    monkeypatch.chdir(tmp_path)
    path = tmp_path / '.wpaste_secret'
    path.write_text('kept-key')
    path.chmod(0)
    if os.access(path, os.R_OK):
        pytest.skip('this account reads any file (root)')
    with pytest.raises(RuntimeError, match=re.escape(f"{path} can't be read")):
        wpaste.resolve_secret_key({})
    path.chmod(0o400)
    assert wpaste.resolve_secret_key({}) == 'kept-key' and path.read_text() == 'kept-key'


def test_a_cookie_key_that_cannot_be_written_stops_the_start(tmp_path, monkeypatch):
    """A read-only working folder: every login would end at the next restart."""
    monkeypatch.chdir(tmp_path)

    def refused(path, key):
        raise PermissionError(13, 'Permission denied', path)
    monkeypatch.setattr(wpaste, '_persist_secret', refused)
    with pytest.raises(RuntimeError, match=re.escape(str(tmp_path / '.wpaste_secret'))):
        wpaste.resolve_secret_key({})
    assert wpaste.resolve_secret_key({'SECRET_KEY': 'from the config'}) == 'from the config'


# --- page ----------------------------------------------------------------------
THEME_SCRIPT = re.compile(r'<script src="/static/js/theme\.js\?v=[0-9a-f]{12}"></script>')     # named by its version


def assert_theme_script_comes_first(page):
    '''The head loads the theme rule (static/js/theme.js) as a blocking script, before any stylesheet, and holds no
    inline script of its own for it (a page under a strict CSP refuses inline script).'''
    head = page[:page.index('</head>')]
    [found] = list(THEME_SCRIPT.finditer(head))
    assert found.start() < head.index('rel="stylesheet"')
    assert 'dataset.theme' not in head


@pytest.mark.parametrize('path', ['/', '/b/any-board'])
def test_page_markup_puts_the_theme_script_before_the_stylesheet_and_has_the_switch(client, path):
    '''A markup check only: the head script that sets data-theme comes before the stylesheet link, and the top bar
    carries the theme switch. How the page paints and follows a change is checked by hand in a browser; no automated
    test runs it.'''
    page = client.get(path).get_data(as_text=True)
    assert_theme_script_comes_first(page)
    topbar = page[page.index('class="topbar"'):]
    assert 'id="themeToggle"' in topbar[:topbar.index('</header>')]


def test_the_theme_script_holds_the_one_theme_rule_and_follows_it(client):
    """theme.js defines the theme rule once, as wpasteTheme() (the stored choice when it is light or dark, else the
    device's own scheme), applies it at load, and again on the device's change, another tab's storage event and
    pageshow, firing `wpaste-theme` on window only when what shows changes (the storage event comes for every key
    another tab writes); so any page that loads it follows the theme. The board page's scripts.js keeps the switch: it
    shows what is showing at load and on that event, which a click fires too, and reads no stored choice of its own
    (its click writes the choice, below). The one storage listener it holds is the login's, which reads the key
    `wpaste-login:<board>` and never the theme's; a login writes that key.
    A check of whole statements: no test runs the page's scripts (the browser checks are by hand)."""
    r = client.get('/static/js/theme.js')
    assert r.status_code == 200
    assert code_lines(r.get_data(as_text=True)) == [
        'window.wpasteTheme = function () {',
        'var stored = null;',
        "try { stored = localStorage.getItem('wpaste-theme'); } catch (e) { /* storage blocked */ }",
        "if (stored === 'light' || stored === 'dark') return stored;",
        "return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';",
        '};',
        '(function () {',
        'function applyTheme() {',
        'var theme = wpasteTheme();',
        'if (document.documentElement.dataset.theme === theme) return;',
        'document.documentElement.dataset.theme = theme;',
        "window.dispatchEvent(new Event('wpaste-theme'));",
        '}',
        'applyTheme();',
        "matchMedia('(prefers-color-scheme: dark)').addEventListener('change', applyTheme);",
        "window.addEventListener('storage', applyTheme);",
        "window.addEventListener('pageshow', applyTheme);",
        '})();',
    ]
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert not [line for line in scripts if 'localStorage.getItem' in line or 'wpasteTheme' in line]
    # The page sets two keys (setItem), whole lines: the theme's (the switch, below, which removes it again for the
    # device's own scheme) and the login's (a login announces itself to the board's other tabs, test_page_load).
    assert [line for line in scripts if 'localStorage.setItem' in line] == [
        'else localStorage.setItem(THEME_KEY, theme);',
        "try { localStorage.setItem(LOGIN_KEY + slug, String(Date.now())); } catch (e) { /* storage blocked */ }"]
    # (Its one storage listener is the login's, pinned by test_a_login_in_another_tab_fetches_the_list_again_...: it
    # reads one key of its own, `wpaste-login:<board>`, never the theme's.)
    assert [line for line in scripts if "addEventListener('storage'" in line] == [
        "window.addEventListener('storage', function(e) {"]
    assert [line for line in scripts if "addEventListener('pageshow'" in line
            or "addEventListener('change'" in line and 'deviceDark' in line] == [
        "window.addEventListener('pageshow', showNames);"]      # the picked files' names, nothing of the theme's
    # The switch stores under the key wpasteTheme() reads, and the device's scheme is the one theme.js asks for.
    assert [line for line in scripts if line.startswith('const THEME_KEY')] == ["const THEME_KEY = 'wpaste-theme';"]
    assert "const deviceDark = matchMedia('(prefers-color-scheme: dark)');" in scripts
    assert "function deviceTheme() { return deviceDark.matches ? 'dark' : 'light'; }" in scripts
    # The switch says what shows, pressed in dark.
    start = scripts.index('function showSwitch() {')
    assert scripts[start:start + 6] == [
        'function showSwitch() {',
        'const theme = document.documentElement.dataset.theme;',
        "const btn = document.getElementById('themeToggle');",
        "btn.setAttribute('aria-pressed', String(theme === 'dark'));",
        "btn.title = theme === 'dark' ? 'Switch to the light theme' : 'Switch to the dark theme';",
        '}',
    ]
    # A click flips what shows; landing on the device's own scheme forgets the stored choice (automatic again), any
    # other click stores it; then it fires `wpaste-theme`, the one path by which the switch (and anything else drawn
    # in the theme's colours) follows a change.
    start = scripts.index('function toggleTheme() {')
    assert scripts[start:start + 9] == [
        'function toggleTheme() {',
        "const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';",
        'document.documentElement.dataset.theme = theme;',
        'try {',
        'if (theme === deviceTheme()) localStorage.removeItem(THEME_KEY);',
        'else localStorage.setItem(THEME_KEY, theme);',
        '} catch (e) { /* storage blocked */ }',
        "window.dispatchEvent(new Event('wpaste-theme'));",
        '}',
    ]
    for statement in ("window.addEventListener('wpaste-theme', showSwitch);",
                      "document.getElementById('themeToggle').addEventListener('click', toggleTheme);"):
        assert scripts.count(statement) == 1, statement
    assert scripts.count('showSwitch();') == 1      # once at load; after that, on `wpaste-theme` only


def test_an_action_button_holds_itself_and_the_board_until_its_post_answers_and_half_a_second_has_passed(client):
    """A plugin's action button is disabled at the tap, and its card's other plugin buttons with it. Its hold ends once its POST has answered (or failed, or passed
    ACTION_TIMEOUT waiting for the answer's headers, whose body is never read) and at least ACTION_HOLD_MS (500:
    Windows' default double-click time) has passed since the tap, however the hold's promise settles; then the button
    takes taps again and the board refreshes, whatever the answer was (every answer of an action moves the board's
    clock), unless a 401 has stopped polling (until a login). No answer (none came, a proxy's 502 to 504, the
    deadline) says that it may have arrived; "Action failed" is a refusal. While any hold is open a poll fetches no list
    (the refresh at its end does), and a list already on its way at the tap waits where it is handed over to be drawn
    (fetchMessages), after its answer has come and before anything of it is drawn, and each later chunk of a long list
    waits too (drawRest, before it draws), so no redraw puts another button under a second tap (a new reply card
    pushing the tapped card down, or the card's row drawn anew); only a 401's locked panel is drawn at once.
    The page's requests of the clock and of the list both go through fetchFresh, whose body and signature (it takes
    the held poll's own controller) are pinned here; what a held poll's failure does is test_page_load's.
    A check of whole statements: no test runs the page's scripts."""
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    assert 'el.onclick = function() { runPluginAction(el, b, message.id); };' in scripts
    start = scripts.index('const ACTION_HOLD_MS = 500;')
    assert scripts[start:start + 30] == [
        'const ACTION_HOLD_MS = 500;',
        'const ACTION_TIMEOUT = 30000;',
        'const actionHolds = new Set();',
        'async function actionHoldsEnded() {',
        'while (actionHolds.size) await Promise.allSettled(actionHolds);',
        '}',
        'function runPluginAction(el, button, id) {',
        'const row = el.parentNode;',
        'row.inert = el.disabled = true;',
        'const minimum = new Promise(resolve => setTimeout(resolve, ACTION_HOLD_MS));',
        'const body = new FormData();',
        "if (button.value != null) body.append('value', button.value);",
        'const ctrl = new AbortController();',
        'const deadline = setTimeout(() => ctrl.abort(), ACTION_TIMEOUT);',
        "const hold = fetch(pluginUrl(button, id), { method: 'POST', headers: OURS, body: body, signal: ctrl.signal })",
        '.finally(() => clearTimeout(deadline))',
        '.then(response => {',
        'if (response.status === 401) openLoginModal(BOARD, BOARD_DISPLAY);',
        "else if (unanswered(response.status)) throw new Error('HTTP ' + response.status);",
        "else showToast(response.ok ? 'Sent' : 'Action failed');",
        '})',
        ".catch(error => { console.error('Error:', error); showToast(NO_ANSWER); lookAfresh(); })",
        '.then(() => minimum);',
        'actionHolds.add(hold);',
        'hold.finally(() => {',
        'actionHolds.delete(hold);',
        'row.inert = el.disabled = false;',
        'if (pollTimer) checkForUpdates();',
        '});',
        '}',
    ]
    assert [line for line in scripts if 'el.disabled' in line] == [
        'row.inert = el.disabled = true;', 'row.inert = el.disabled = false;']
    # The second wait is the one before each later chunk of a long list (drawRest): a draw of the list too, and it
    # comes before the chunk is drawn (a chunk drawn during a hold could replace the very button that was tapped).
    assert [line for line in scripts if 'actionHolds' in line] == [
        'if (actionHolds.size) return;', 'if (actionHolds.size) return;', 'await actionHoldsEnded();',
        'await actionHoldsEnded();', scripts[start + 2], scripts[start + 3], scripts[start + 4],
        'actionHolds.add(hold);', 'actionHolds.delete(hold);']
    loop = scripts[scripts.index('async function drawRest() {'):]
    assert loop.index('await actionHoldsEnded();') < loop.index('if (drawing) drawCards(drawing, Infinity, CHUNK_MS);')
    # The board's clock and its list come through fetchFresh, these two calls its only ones: an idle deadline that
    # starts again when the headers come and on each chunk of the body, which it reads whole, so a body that stalls is
    # caught (it would hold the poll) and a long list over a slow link still loads (a deadline on the whole answer
    # aborted it every time). What it raises, a deadline's AbortError too, is markFetchError's (offline, timed out);
    # the answer it gives holds its body in memory, so "bad response" is left to a body that isn't JSON.
    start = scripts.index('async function fetchFresh(url, ms, ctrl = new AbortController()) {')
    assert scripts[start:start + 19] == [
        'async function fetchFresh(url, ms, ctrl = new AbortController()) {',
        'let timer;',
        'const idle = () => { clearTimeout(timer); timer = setTimeout(() => ctrl.abort(), ms); };',
        'idle();',
        'try {',
        "const response = await fetch(url, { signal: ctrl.signal, cache: 'no-store' });",
        'const reader = response.body.getReader();',
        'const chunks = [];',
        'for (;;) {',
        'idle();',
        'const { done, value } = await reader.read();',
        'if (done) break;',
        'chunks.push(value);',
        '}',
        'return new Response(new Blob(chunks), { status: response.status, headers: response.headers });',
        '} finally {',
        'clearTimeout(timer);',
        '}',
        '}',
    ]
    assert [line for line in scripts if 'fetchFresh(' in line] == [
        'async function fetchFresh(url, ms, ctrl = new AbortController()) {', POLL_LINE,
        "response = await fetchFresh(api(limit ? '/messages?limit=' + limit : '/messages'), LIST_TIMEOUT);"]
    # The clock's poll (test_page_load's held-poll tests pin what it does when it fails); the list's: today's.
    call = "response = await fetchFresh(api(limit ? '/messages?limit=' + limit : '/messages'), LIST_TIMEOUT);"
    start = scripts.index(call)
    assert scripts[start - 2:start + 6] == [
        'let response;', 'try {', call, '} catch (e) {', 'if (dropped()) return;', 'markFetchError(e);', 'return;', '}']
    assert "setConnState('offline', e && e.name === 'AbortError' ? 'timed out' : 'network error');" in scripts
    assert 'const LIST_TIMEOUT = 30000;' in scripts and 'const POLL_TIMEOUT = 4000;' in scripts
    # POLL_INTERVAL, 5 s, is today's plain poll and the tick of held polls: the one in which a change a held poll
    # brought is followed by a hold at once (rearm), so a board that changes all the time costs two to three lists per
    # tick, and a tick during a hold makes the next hold go at once when that one ends. POLL_TIMEOUT stays under it, so
    # a plain poll's hung server reads as offline before the next tick (a held poll's deadline is POLL_TIMEOUT +
    # WAIT_MAX). Changing it changes both costs: the numbers in README and CLAUDE.md follow it.
    assert 'const POLL_INTERVAL = 5000;' in scripts
    # The list waits for open holds after its answer has come, before anything of it is drawn: the board's state, the
    # strip, the cards. Each wait of an answer is followed by the check that drops it (dropped), a failure's too.
    start = scripts.index('result = await response.json();', scripts.index('async function fetchMessages(limit) {'))
    assert scripts[start:start + 17] == [
        'result = await response.json();',
        '} catch (e) {',
        'if (dropped()) return;',
        "setConnState('error', 'bad response');",
        'return;',
        '}',
        'if (dropped()) return;',
        "setConnState('live');",
        'await actionHoldsEnded();',
        'if (dropped()) return;',
        'takeBoardState(result);',
        'applyPermUI();',
        'renderMessages(result.messages);',
        'if (limit) return;',
        'lastKnownUpdate = result.last_update;',
        'pulseLive();',
        '}',
    ]
    # A poll that finds the board changed fetches the list, unless a hold is open: then the refresh its end runs
    # fetches it, once. Four calls fetch the list, this one, the first poll's two (below) and the storage handler's (a
    # login in another tab: test_page_load), and nothing else hands it over to be drawn: no other line calls the
    # functions that draw the list, a card or a card's buttons.
    start = scripts.index("setConnState('live');", scripts.index('async function pollOnce() {'))
    assert scripts[start:start + 6] == [
        "setConnState('live');",
        'if (data.last_update === lastKnownUpdate) return;',
        'if (actionHolds.size) return;',
        'if (wait && rearm) { rearm = false; pollAgain = true; }',
        'await fetchMessages();',
        '}',
    ]
    # The calls, in the file's order: the first poll's two (no list drawn yet, or only a short one, whose cards may
    # carry a button: it too fetches none while a hold is open): the newest posts and the whole list together; the one
    # above; and the storage handler's (a login in another tab: a whole list again, beside the cleared clock).
    assert [line for line in scripts if 'fetchMessages(' in line] == [
        'if (renderedMessages.size === 0) fetchMessages(FIRST_CARDS);', 'await fetchMessages();',
        'await fetchMessages();', 'fetchMessages();', 'async function fetchMessages(limit) {']
    start = scripts.index('async function pollOnce() {')
    assert scripts[start:start + 9] == [
        'async function pollOnce() {', 'if (lastKnownUpdate === 0) {', 'if (actionHolds.size) return;',
        'if (renderedMessages.size === 0) fetchMessages(FIRST_CARDS);', 'await fetchMessages();',
        'if (WAIT_MAX > 0 && lastKnownUpdate !== 0) pollAgain = true;', 'return;', '}', 'let response;']
    assert [line for line in scripts if 'renderMessages(' in line] == [
        'renderMessages(result.messages);', 'function renderMessages(list) {']
    assert [line for line in scripts if 'buildMessage(' in line] == [
        'entry = buildMessage(message, state.time);', 'function buildMessage(message, time) {']
    assert [line for line in scripts if 'drawPluginButtons(' in line] == [
        'drawPluginButtons(entry.pluginButtons, message);', 'drawPluginButtons(pluginButtons, message);',
        'function drawPluginButtons(container, message) {']


def test_a_401_stops_the_poll_until_a_login(client):
    """A 401 to the board's clock or its whole list (the session ended, or the board was made private elsewhere) stops
    the poll before it draws the locked panel, and stopping clears pollTimer, which `fetchMessages`'s `dropped` and the
    page's other readers of it check (a hold's end, the tab shown again, the network back or gone), so none of those
    polls a board the page can't read until a login. The loop of `checkForUpdates` reads it too
    (`while (pollAgain && pollTimer)`): a poll a tick asked for during a hold (pollAgain) is not sent once a 401 has
    stopped the polling, where it would meet a second 401 or, on a server that fails, set the dot to offline over the
    locked panel. Four callers do not read it: an upload's end, a
    delete, Delete all and saved settings each ask for one poll, whose own 401 stops again. A short list's 401
    after a whole list was handed over is dropped (`fetchMessages`'s `dropped`), and the next poll's own stops it. The
    panel is drawn under a strip in the perm the 401 carries (`takeDenial`: a private board shown as "public" otherwise)
    and over no cards (`renderLocked` clears the list first). A check of whole statements: no test runs the page's
    scripts."""
    scripts = code_lines(client.get('/static/js/scripts.js').get_data(as_text=True))
    start = scripts.index('function stopPolling() {')
    assert scripts[start:start + 3] == [
        'function stopPolling() {', 'if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }', '}']
    start = scripts.index('async function takeDenial(response) {')
    assert scripts[start:start + 5] == [
        'async function takeDenial(response) {',
        'const denial = (await response.json().catch(() => null)) || {};',
        "takeBoardState({ perm: denial.perm || 'private', authed: false, display: BOARD_DISPLAY });",
        'BOARD_LOCKED = true;', '}']
    start = scripts.index('function renderLocked() {')
    assert scripts[start:start + 5] == [
        'function renderLocked() {', 'applyPermUI();', "const panel = document.getElementById('lockedPanel');",
        'clearMessages();', 'panel.hidden = false;']
    for function, denied in (('async function pollOnce() {', 'return;'),
                             ('async function fetchMessages(limit) {', 'return;')):
        start = scripts.index('if (response.status === 401) {', scripts.index(function))
        assert scripts[start:start + 7] == [
            'if (response.status === 401) {', 'stopPolling();', 'await takeDenial(response);',
            "setConnState('locked');", 'renderLocked();', denied, '}'], function
    assert [line for line in scripts if 'while (pollAgain' in line] == ['} while (pollAgain && pollTimer);']


def page_body(client, path, **kw):
    '''The page's <body> attributes as a browser reads them: (data-board, the parsed data-board-state or None).'''
    page = client.get(path, **kw).get_data(as_text=True)
    attrs = re.search(r'<body ([^>]*)>', page).group(1)
    board = html.unescape(re.search(r'data-board="([^"]*)"', attrs).group(1))
    state = re.search(r"data-board-state='([^']*)'", attrs)
    return board, (json.loads(html.unescape(state.group(1))) if state else None)

def board_fields_of(client, path):
    '''What /messages answers beside the messages and the list's own clock, which the page is drawn with until it
    answers.'''
    answer = client.get(path + '/messages').get_json()
    del answer['messages'], answer['last_update']      # the list's own clock, not the board's state
    return answer

def test_page_of_the_default_board_carries_no_state(client):
    assert page_body(client, '/') == ('', None)

@pytest.mark.parametrize('perm', ['public', 'append', 'read'])
def test_page_carries_a_readable_boards_state_as_messages_answers_it(client, perm):
    slug, _ = new_board(client, perm)
    client.post(f'/b/{slug}/settings', data={'retention': '7d'})
    anon = wpaste.app.test_client()
    for who, authed in ((anon, False), (client, True)):
        board, state = page_body(who, f'/b/{slug}')
        assert board == slug
        assert state == {'board': slug, 'perm': perm, 'authed': authed, 'display': slug, 'retention': '7d'}
        assert state == board_fields_of(who, f'/b/{slug}')

def test_page_carries_a_private_boards_state_logged_out_and_in(client):
    slug, secret = new_board(client)
    client.post(f'/b/{slug}/settings', data={'retention': '7d'})
    assert page_body(client, f'/b/{slug}')[1] == {'board': slug, 'perm': 'private', 'authed': True,
                                                   'display': slug, 'retention': '7d'}
    assert page_body(client, f'/b/{slug}')[1] == board_fields_of(client, f'/b/{slug}')
    # Logged out it tells no more than /access does (perm and display): not the retention, which /messages would
    # answer only to a visitor who can read the board.
    anon = wpaste.app.test_client()
    assert anon.get(f'/b/{slug}/messages').status_code == 401
    assert page_body(anon, f'/b/{slug}')[1] == {'board': slug, 'perm': 'private', 'authed': False,
                                                 'display': slug, 'retention': None}
    client.post(f'/b/{slug}/logout')
    assert page_body(client, f'/b/{slug}')[1] == page_body(anon, f'/b/{slug}')[1]

def test_page_of_a_board_that_does_not_exist_carries_no_state(client):
    assert page_body(client, '/b/Never-Made') == ('never-made', None)
    assert not wpaste.boards.exists('never-made')

def test_page_is_drawn_logged_in_by_its_session_alone(client):
    '''The page's polls carry only its cookie: a code in the page's URL logs nothing in, and is not counted against
    the board.'''
    slug, secret = new_board(client, 'read')
    anon = wpaste.app.test_client()
    assert page_body(anon, f'/b/{slug}', query_string={'totp': pyotp.TOTP(secret).now()})[1]['authed'] is False
    for _ in range(wpaste.TOTP_BOARD_MAX_FAILURES + 1):
        assert page_body(anon, f'/b/{slug}', query_string={'totp': '000000'})[1]['authed'] is False
    assert anon.post(f'/b/{slug}/login', data={'code': pyotp.TOTP(secret).now()}).status_code == 200
    assert page_body(anon, f'/b/{slug}')[1]['authed'] is True

def test_page_state_keeps_a_display_name_with_quotes_and_markup(client):
    slug = 'it-s-mine-b-amp-b'
    secret = pyotp.random_base32()
    display = '''it's "mine" <b>&amp;</b>'''
    assert client.post(f'/b/{slug}/setup', data={'secret': secret, 'code': pyotp.TOTP(secret).now(),
                                                 'display': display}).status_code == 200
    assert page_body(client, f'/b/{slug}')[1]['display'] == display
    assert drawn(client, f'/b/{slug}')['strip'] == display + ' private ← Public board Settings Log out'


class PageParts(html.parser.HTMLParser):
    '''Each element with an id: its attributes, its text (a space between elements), and the attributes of every
    element inside it.'''
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}

    def __init__(self):
        super().__init__()
        self.open, self.by_id = [], {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        for _, part in self.open:
            if part:
                part['inner'].append(attrs)
                part['text'] += ' '
        part = None
        if 'id' in attrs:
            part = self.by_id[attrs['id']] = {'attrs': attrs, 'text': '', 'inner': []}
        if tag not in self.VOID:
            self.open.append((tag, part))

    def handle_endtag(self, tag):
        while self.open and self.open.pop()[0] != tag:
            pass

    def handle_data(self, data):
        for _, part in self.open:
            if part:
                part['text'] += data

def drawn(client, path):
    '''What the page draws before any script runs: the board strip's text, badge and buttons (None with no strip),
    whether the compose box and Delete all show, and the locked panel's text (None when it is hidden).'''
    parts = PageParts()
    parts.feed(client.get(path).get_data(as_text=True))
    by_id = parts.by_id
    shows = lambda part: 'hidden' not in part['attrs'] and 'display: none' not in part['attrs'].get('style', '')
    strip, panel = by_id.get('boardContext'), by_id['lockedPanel']
    return {
        'strip': ' '.join(strip['text'].split()) if strip else None,
        'badge': [a['class'] for a in strip['inner'] if 'perm-badge' in a.get('class', '')] if strip else None,
        'buttons': [a['id'] for a in strip['inner'] if a.get('id')] if strip else None,
        'compose': shows(by_id['messageForm']),
        'delete_all': shows(by_id['deleteAllBtn']),
        'locked': ' '.join(panel['text'].split()) if shows(panel) else None,
    }

LOCKED = '🔒 This board is private. Enter code'

def test_default_page_draws_compose_and_delete_all_and_no_strip(client):
    assert drawn(client, '/') == {'strip': None, 'badge': None, 'buttons': None,
                                  'compose': True, 'delete_all': True, 'locked': None}

@pytest.mark.parametrize('perm, label, logged_in, compose, delete_all, locked', [
    ('public',  'public',    False, True,  True,  None),
    ('append',  'append',    False, True,  False, None),
    ('append',  'append',    True,  True,  True,  None),
    ('read',    'read-only', False, False, False, None),
    ('private', 'private',   False, False, False, LOCKED),
    ('private', 'private',   True,  True,  True,  None),
])
def test_page_draws_a_boards_state_before_any_script_runs(client, perm, label, logged_in, compose, delete_all,
                                                          locked):
    '''The strip, the compose box, Delete all and the locked panel are in the HTML as the visitor will see them, so
    the first frame is right (scripts.js draws the same again: renderBoardContext, renderLocked, applyPermUI).'''
    slug, _ = new_board(client, perm)
    who = client if logged_in else wpaste.app.test_client()
    buttons, actions = (['ctxSettings', 'ctxLogout'], 'Settings Log out') if logged_in else (['ctxLogin'], 'Log in')
    assert drawn(who, f'/b/{slug}') == {
        'strip': f'{slug} {label} ← Public board {actions}', 'badge': [f'perm-badge perm-{perm}'],
        'buttons': buttons, 'compose': compose, 'delete_all': delete_all, 'locked': locked}

def test_page_of_a_board_that_does_not_exist_draws_it_private_and_unlocked(client):
    '''As scripts.js starts without a state: private and logged out, with no locked panel (its poll answers 404).'''
    assert drawn(client, '/b/Never-Made') == {
        'strip': 'never-made private ← Public board Log in', 'badge': ['perm-badge perm-private'],
        'buttons': ['ctxLogin'], 'compose': False, 'delete_all': False, 'locked': None}


# --- curl view -----------------------------------------------------------------
def test_curl_gets_plain_text(client):
    client.post('/message', data={'message': 'hello terminal'})
    r = client.get('/', headers={'User-Agent': 'curl/8.5'})
    assert r.mimetype == 'text/plain' and 'hello terminal' in r.get_data(as_text=True)
    assert r.headers['Content-Type'] == 'text/plain; charset=utf-8'     # the charset once, not twice

def test_curl_on_a_private_board_gets_a_hint(client):
    slug, _ = new_board(client)
    client.post(f'/b/{slug}/message', data={'message': 'hidden'})
    r = wpaste.app.test_client().get(f'/b/{slug}', headers={'User-Agent': 'curl/8.5'})
    body = r.get_data(as_text=True)
    assert 'is private' in body and 'hidden' not in body


def test_curl_view_prints_no_control_characters(client):
    '''A stored name (a file's, a board's) can hold ESC, BEL or a C1 character, which a terminal acts on: the curl
    view prints each as `_`, as a download name has it.'''
    curl = {'User-Agent': 'curl/8.5'}
    upload(client, 'file', b'x', 'evil\x1b[2Jname.bin')
    upload(client, 'file', b'x', 'flip\u202egnp.bin')
    body = client.get('/', headers=curl).get_data(as_text=True)
    assert '(evil_[2Jname.bin)' in body
    assert '(flip_gnp.bin)' in body       # U+202E is not a control character: it flips what follows it
    slug = 'bad-name'
    secret = pyotp.random_base32()
    r = client.post(f'/b/{slug}/setup', data={'secret': secret, 'code': pyotp.TOTP(secret).now(),
                                                'display': 'bad\x07name\x9b'})
    assert r.status_code == 200, r.get_json()
    upload(client, 'file', b'y', 'bell\x07.bin', prefix=f'/b/{slug}')
    body = client.get(f'/b/{slug}', headers=curl).get_data(as_text=True)
    assert "board 'bad_name_'" in body and '(bell_.bin)' in body
    anon = wpaste.app.test_client().get(f'/b/{slug}', headers=curl).get_data(as_text=True)
    assert "Board 'bad_name_' is private." in anon
    for text in (body, anon):
        assert not wpaste.CONTROL_CHARS.search(text.replace('\n', ''))
        assert terminal_safe(text, keep='\n'), repr(text)


def test_terminal_name_keeps_spaces_and_replaces_what_a_terminal_acts_on():
    '''One rule, by Unicode category: controls (Cc), format characters (Cf), surrogates (Cs) and the line and paragraph
    separators (Zl, Zp) become `_`; every space (Zs) stays, so a macOS screenshot name (a narrow no-break space before PM)
    reads as it was sent. Private-use and unassigned characters stay, so a newer emoji still shows.'''
    shot = 'Screenshot 2026-11-18 at 9.41.03\u202fPM.png'
    assert wpaste.terminal_name(shot) == shot
    assert wpaste.terminal_name('Prix\u00a0: 10\u202f\u20ac \u6771\u4eac\u3000\u99c5\u2003x') == 'Prix\u00a0: 10\u202f\u20ac \u6771\u4eac\u3000\u99c5\u2003x'
    hostile = 'a\x1bb\x07c\u202ed\u200be\u2028f\u2029g\x85h\x7fi\x00j\ud800k\r\nl'
    assert wpaste.terminal_name(hostile) == 'a_b_c_d_e_f_g_h_i_j_k__l'
    assert wpaste.terminal_name('\ue000\u0378\U0001f9ff') == '\ue000\u0378\U0001f9ff'      # Co, Cn, an emoji
    # the bidi controls and the zero-width space reorder or hide what a line shows, so they stay replaced
    assert wpaste.terminal_name('a\u202ab\u202bc\u202cd\u202de\u2066f\u2067g\u2068h\u2069i\u200ej\u200fk\ufeffl') == 'a_b_c_d_e_f_g_h_i_j_k_l'
    # the keep list holds newline and tab and nothing else
    assert wpaste.terminal_text('a\n\tb\r\x1bc', keep='\n\t') == 'a\n\tb__c'


def test_terminal_text_keeps_the_characters_that_shape_text():
    '''ZWNJ, ZWJ and the soft hyphen are Cf, but they shape ordinary text (Persian and Indic words, emoji sequences,
    web-copied text) and no terminal acts on them: replacing them gave `\U0001f469_\U0001f4bb` for a woman technologist.'''
    for text in ('\U0001f469\u200d\U0001f4bb', '\U0001f3f3\ufe0f\u200d\U0001f308', '\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645', 'soft\u00adhyphen'):
        assert wpaste.terminal_text(text) == text
        assert wpaste.terminal_name(text) == text
    assert wpaste.terminal_text('a\u200db\u200b\u200dc') == 'a\u200db_\u200dc'      # U+200B beside a kept one still goes


def test_curl_view_keeps_the_spaces_in_a_file_name(client):
    upload(client, 'file', b'x', 'Screenshot 2026-11-18 at 9.41.03\u202fPM.png')
    body = client.get('/', headers={'User-Agent': 'curl/8.5'}).get_data(as_text=True)
    assert '(Screenshot 2026-11-18 at 9.41.03\u202fPM.png)' in body


def test_curl_view_prints_text_bodies_without_what_a_terminal_acts_on(client):
    '''The public board takes anonymous posts: a text body holding an OSC 52 sequence (which can set the clipboard of whoever
    curls the board) shows with its ESC and BEL as `_`. Tabs and line breaks stay (read_text has made a CR or CRLF a newline,
    so no CR reaches a terminal). /text/<id> still sends the stored bytes.'''
    curl = {'User-Agent': 'curl/8.5'}
    evil = 'hello \x1b]52;c;aGk=\x07 end\n\tindented\nline3\n'
    assert client.post('/message', data={'message': evil}).status_code == 200
    body = client.get('/', headers=curl).get_data(as_text=True)
    assert 'hello _]52;c;aGk=_ end\n\tindented\nline3\n' + '-' * 60 in body, repr(body)
    assert '\x1b' not in body and '\x07' not in body
    assert terminal_safe(body, keep='\n\t'), repr(body)
    mid = messages(client)[0]['id']
    assert client.get(f'/text/{mid}').get_data(as_text=True) == evil
    # CRLF and a lone CR (newlines by read_text), a separator and a right-to-left override; spaces of every kind stay
    client.post('/delete_all')
    assert client.post('/message', data={'message': 'one\r\ntwo\rthree\u2028four\u202efive Prix\u00a0: 10\u202f\u20ac'}).status_code == 200
    body = client.get('/', headers=curl).get_data(as_text=True)
    assert 'one\ntwo\nthree_four_five Prix\u00a0: 10\u202f\u20ac\n' + '-' * 60 in body, repr(body)
    # a text file's body is held to the same rule
    client.post('/delete_all')
    upload(client, 'text', b'# notes\n\x1b[2Jgone\n', 'notes.md')
    body = client.get('/', headers=curl).get_data(as_text=True)
    assert '# notes\n_[2Jgone\n' + '-' * 60 in body, repr(body)


def test_curl_view_keeps_a_joiner_in_a_name_and_a_body(client):
    '''A phone post "Deploy done" with a woman technologist emoji (a ZWJ sequence) and a file named after a family emoji
    show as sent; a zero-width space beside them is still replaced.'''
    curl = {'User-Agent': 'curl/8.5'}
    emoji = '\U0001f469\u200d\U0001f4bb'
    assert client.post('/message', data={'message': f'Deploy done {emoji}\u200b!'}).status_code == 200
    upload(client, 'file', b'x', f'family{emoji}.png')
    body = client.get('/', headers=curl).get_data(as_text=True)
    assert f'Deploy done {emoji}_!\n' + '-' * 60 in body, repr(body)
    assert f'(family{emoji}.png)' in body, repr(body)


def test_curl_hint_for_a_new_board_names_the_secret_form(client):
    body = client.get('/b/never-made', headers={'User-Agent': 'curl/8.5'}).get_data(as_text=True)
    assert 'does not exist' in body and '32 characters of A-Z and 2-7' in body, body


def test_setup_takes_only_a_well_formed_secret(client):
    '''/access offers a 32-character upper-case base32 secret, and setup takes that form only (it checks the form, not that
    this very secret was the one offered): another secret whose code
    verifies (16 lower-case characters, a short or long one, padding, a wrong case) is a 400 and no board.'''
    offered = pyotp.random_base32()
    assert wpaste.valid_secret_form(offered) and len(offered) == 32
    short = base64.b32encode(os.urandom(10)).decode()      # 16 characters: pyotp.random_base32 refuses to make one
    odd = {'lower case, 16': short.lower(), 'upper case, 16': short, 'lower case, 32': offered.lower(),
           'long': pyotp.random_base32(40), 'padded': offered[:30] + '==',
           'spaced': ' '.join(offered[i:i + 8] for i in range(0, 32, 8)), 'empty': ''}
    for what, secret in odd.items():
        slug = 'odd-' + uuid.uuid4().hex[:12]
        try:
            code = pyotp.TOTP(secret).now()         # the right code, where pyotp can make one for it
        except Exception:
            code = '000000'
        r = client.post(f'/b/{slug}/setup', data={'secret': secret, 'code': code})
        assert (what, r.status_code) == (what, 400), (what, r.get_json())
        assert r.get_json()['success'] is False
        assert '32 characters of A-Z and 2-7' in r.get_json()['message'], what   # the 400 names the form it wants
        assert client.get(f'/b/{slug}/access').get_json()['exists'] is False, what
    slug = 'odd-' + uuid.uuid4().hex[:12]
    r = client.post(f'/b/{slug}/setup', data={'secret': offered, 'code': pyotp.TOTP(offered).now()})
    assert r.status_code == 200, r.get_json()


def test_setup_stores_a_display_name_of_at_most_64_characters(client):
    '''Setup is open to anyone: the display name is cut to 64 characters (the way a slug is cut), and the reply, /access
    and the registry all hold that value. The page sends the slug as the name, so nothing it sends is cut.'''
    secret = pyotp.random_base32()
    huge = 'x' * 100_000
    slug = 'x' * 64
    r = client.post(f'/b/{slug}/setup', data={'secret': secret, 'code': pyotp.TOTP(secret).now(), 'display': huge})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['display'] == 'x' * 64
    assert wpaste.boards.meta(slug)['display'] == 'x' * 64
    assert client.get(f'/b/{slug}/access').get_json()['display'] == 'x' * 64
    assert len(wpaste.boards.registry[slug][6]) == 64

    # cut where a slug is cut, then stripped: a space or a dash at the cut does not stay
    cases = {'a' * 63 + ' ' + 'b' * 10: 'a' * 63, '  Padded name  ': 'Padded name',
             '   ': None, '': None, 'Another board': None}      # nothing left, or another board's name: the slug stands in
    for display, want in cases.items():
        slug = wpaste.canonical_slug(want) or 'cap-' + uuid.uuid4().hex[:12]
        r = client.post(f'/b/{slug}/setup', data={'secret': secret, 'code': pyotp.TOTP(secret).now(), 'display': display})
        assert r.status_code == 200, (display, r.get_json())
        assert r.get_json()['display'] == (want or slug), display
        assert wpaste.boards.meta(slug)['display'] == (want or slug)
    # the page's own name (a canonical slug, at most 64) goes through unchanged
    slug = 'p' * 64
    r = client.post(f'/b/{slug}/setup', data={'secret': secret, 'code': pyotp.TOTP(secret).now(), 'display': slug})
    assert r.get_json()['display'] == slug
    # /access offers what setup would store
    assert client.get(f"/b/{'y' * 64}/access", query_string={'display': 'y' * 5000}).get_json()['display'] == 'y' * 64


# --- admin CLI -----------------------------------------------------------------
def test_admin_list_prints_no_control_characters(tmp_path):
    '''A board's display name is whatever the first visitor typed at setup, so `admin list` shows it with each character
    that terminal_text replaces made `_`, as the curl view does: the operator's terminal acts on ESC sequences, and U+202E flips
    the text after it.'''
    appdir = tmp_path / 'wpaste'
    appdir.mkdir()
    for name in ('app.py', 'boards.py'):
        shutil.copy(os.path.join(ROOT, name), appdir)
    script = ("import app; app.boards.create('bad-2jname', 'bad\\x1b[2Jname\\x07\\x9b\\u202e\\u200b', secret=%r); "
              "app.boards.registry.close(); app.mainIndex.close()" % pyotp.random_base32())
    subprocess.run([sys.executable, '-c', script], cwd=appdir, check=True, capture_output=True)
    out = subprocess.run([sys.executable, str(appdir / 'app.py'), 'admin', 'list'],
                         cwd=tmp_path, check=True, capture_output=True, text=True).stdout
    assert 'display=bad_[2Jname____\n' in out          # ESC, BEL, C1, U+202E (right-to-left override) and U+200B
    assert terminal_safe(out, keep='\n\t'), repr(out)


def test_admin_cli_finds_the_data_from_any_directory(tmp_path):
    appdir = tmp_path / 'wpaste'
    appdir.mkdir()
    for name in ('app.py', 'boards.py'):
        shutil.copy(os.path.join(ROOT, name), appdir)
    secret = pyotp.random_base32()
    script = (f"import app; app.boards.create('cli-board', 'CLI board', secret={secret!r}); "
              "app.boards.registry.close(); app.mainIndex.close()")
    subprocess.run([sys.executable, '-c', script], cwd=appdir, check=True, capture_output=True)

    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    out = subprocess.run([sys.executable, str(appdir / 'app.py'), 'admin', 'list'],
                         cwd=elsewhere, check=True, capture_output=True, text=True).stdout
    assert 'cli-board' in out
    assert list(elsewhere.iterdir()) == []      # nothing created where it was typed
