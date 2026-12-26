'''The HTML viewer: Open for a post named .html or .htm, shown as the page it is, on a board only its owner posts to. The
tests load copies of the shipped viewers into a plugin folder of their own (plugin_dir); one test loads the checkout's own
folder. What a browser makes of the policy (no script, no form, nothing loaded) is a check by hand (docs/deps.md,
DOMPurify): these pin that it is the one the file has at its own address, but for links that open a new tab.'''
import codecs
import types

import pytest

import app as wpaste
from conftest import messages, new_board, upload

OPEN = [{'plugin': 'preview', 'label': 'Open', 'kind': 'page', 'value': None}]
REPORT = ('<!doctype html><title>Report</title><style>body { background: #123 }</style><h1>结果 ✓</h1>'
          '<script>alert(1)</script>\n').encode()
PNG = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00'


@pytest.fixture
def shipped(plugin_dir):
    names = {'preview', 'pdf', 'epub', 'html', 'picture', 'text'}
    for name in names:
        plugin_dir.copy_shipped(name)
    assert set(wpaste.plugins.take().plugins) == names
    return plugin_dir


def board(client, perm=None):
    return f'/b/{new_board(client, perm)[0]}'


def post(client, prefix, data, name, field='file'):
    '''Upload `data` as `name`; the post it made, as the list has it.'''
    assert upload(client, field, data, name, prefix).status_code == 200
    m = messages(client, prefix)[0]
    assert m['filename'] == name
    return m


def opened(client, prefix, m):
    return client.get(f'{prefix}/p/preview/{m["id"]}')


@pytest.mark.parametrize('perm', ['private', 'read'])
@pytest.mark.parametrize('field, name', [('file', 'report.html'), ('file', 'OLD.HTM'), ('text', 'report.html'),
                                         ('text', 'Report.Htm')])
def test_open_shows_the_page_under_the_policy_of_the_files_own_address(shipped, client, perm, field, name):
    """The post's own bytes, inline, as HTML: a file, and a text post that carries such a name. The policy is the one that
    an HTML file has at /file/<id>, the sandbox and nothing loaded, with one thing allowed: a link may open a new tab."""
    prefix = board(client, perm)
    m = post(client, prefix, REPORT, name, field)
    assert m['type'] == field and m['buttons'] == OPEN
    r = opened(client, prefix, m)
    assert r.status_code == 200 and r.data == REPORT
    assert r.headers.getlist('Content-Type') == ['text/html; charset=utf-8']
    assert r.headers['X-Content-Type-Options'] == 'nosniff'
    assert r.headers['Content-Disposition'].startswith('inline')
    page = client.get(f'{prefix}/file/{post(client, prefix, REPORT, "a.html")["id"]}')
    assert page.mimetype == 'text/html'
    [own] = page.headers.getlist('Content-Security-Policy')
    assert own.startswith("sandbox; default-src 'none'; ")
    assert r.headers.getlist('Content-Security-Policy') == [
        'sandbox allow-popups allow-popups-to-escape-sandbox' + own.removeprefix('sandbox')]


@pytest.mark.parametrize('perm', ['append', 'public', None])
def test_no_page_of_a_strangers_opens_where_anyone_may_post(shipped, client, perm):
    """None is the public board. A text post gets no button there, and its address answers 404; an HTML file opens as its
    source (the text viewer), as before."""
    prefix = board(client, perm) if perm else ''
    text = post(client, prefix, REPORT, 'report.html', 'text')
    assert text['buttons'] == [] and opened(client, prefix, text).status_code == 404
    file = post(client, prefix, REPORT, 'report.html')
    r = opened(client, prefix, file)
    assert file['buttons'] == OPEN and r.headers['Content-Type'] == 'text/plain; charset=utf-8' and r.data == REPORT
    assert client.get(f'{prefix}/p/html/{text["id"]}').status_code == 405       # it has no page of its own


def test_a_board_opened_to_strangers_stops_showing_pages(shipped, client):
    prefix = board(client)
    text, file = post(client, prefix, REPORT, 'a.html', 'text'), post(client, prefix, REPORT, 'b.html')
    assert [opened(client, prefix, m).mimetype for m in (text, file)] == ['text/html'] * 2
    assert client.post(f'{prefix}/settings', data={'perm': 'append'}).status_code == 200
    assert [m['buttons'] for m in messages(client, prefix)] == [OPEN, []]
    assert opened(client, prefix, text).status_code == 404 and opened(client, prefix, file).mimetype == 'text/plain'


def test_a_private_boards_page_needs_the_login(shipped, client):
    stranger = wpaste.app.test_client()
    for perm, status in (('private', 401), ('read', 200)):
        prefix = board(client, perm)
        for field in ('text', 'file'):
            m = post(client, prefix, REPORT, 'report.html', field)
            r = opened(stranger, prefix, m)
            assert r.status_code == status and (REPORT == r.data) == (status == 200)


def test_a_text_posts_card_gains_the_button_and_nothing_else(shipped, client):
    """With the plugin turned off everything is as it was: no button on the text post, and the file opens as its source."""
    prefix = board(client)
    text, file = post(client, prefix, REPORT, 'a.html', 'text'), post(client, prefix, REPORT, 'b.html')
    shipped.disable('html')
    before = messages(client, prefix)
    assert [m['buttons'] for m in before] == [OPEN, []]
    assert opened(client, prefix, text).status_code == 404 and opened(client, prefix, file).mimetype == 'text/plain'
    shipped.enable('html')
    now = messages(client, prefix)
    assert [m.pop('buttons') for m in now] == [OPEN, OPEN]
    assert now == [{k: v for k, v in m.items() if k != 'buttons'} for m in before]


@pytest.mark.parametrize('data, content_type', [
    ('<p>结果 ✓'.encode(), 'text/html; charset=utf-8'),                       # says nothing: a browser would not guess it
    (b'<p>plain', 'text/html; charset=utf-8'),
    (b'', 'text/html; charset=utf-8'),
    (codecs.BOM_UTF8 + '<p>结果'.encode(), 'text/html; charset=utf-8'),
    # A page saved as UTF-8 whose <meta> still names what its site sent
    ('<meta charset="gb2312"><p>结果'.encode(), 'text/html; charset=utf-8'),
    ('<meta charset="gbk"><p>结果'.encode('gbk'), 'text/html'),               # its own <meta> decides
    ('<meta http-equiv="Content-Type" content="text/html; charset=windows-1252"><p>Größe'.encode('cp1252'), 'text/html'),
    # The first letter past ASCII comes late, after a long style sheet
    (b'<meta charset="gbk"><style>' + b'p {}\n' * 40000 + '</style><p>结果'.encode('gbk'), 'text/html'),
    (codecs.BOM_UTF16_LE + '<p>结果'.encode('utf-16-le'), 'text/html'),       # its byte-order mark decides
])
def test_which_encoding_a_page_is_shown_in(shipped, client, data, content_type):
    """A charset in the header wins over the page's own <meta>, so one goes out only when the bytes are UTF-8."""
    prefix = board(client)
    r = opened(client, prefix, post(client, prefix, data, 'page.html'))
    assert r.data == data and r.headers.getlist('Content-Type') == [content_type]


def test_the_name_alone_decides_and_no_file_is_read(shipped, client):
    """can_preview() runs for every post on every list build: this viewer never opens a post there."""
    class Unread(types.SimpleNamespace):
        def open(self):
            raise AssertionError('opened')
        text = size = open

    client.get('/messages')                                                          # loads the plugins
    can_preview = wpaste.plugins.take().plugins['html'].hooks['can_preview']
    own, open_to_all = (types.SimpleNamespace(anyone_may_post=lambda anyone=anyone: anyone) for anyone in (False, True))
    for kind, name, shown in (('file', 'a.html', True), ('text', 'a.HTM', True), ('image', 'a.html', False),
                              ('video', 'a.html', False), ('text', '1766700000.txt', False), ('file', 'html', False),
                              ('file', 'a.html.bak', False), ('file', 'a.xhtml', False), ('text', 'a.md', False)):
        assert can_preview(Unread(type=kind, filename=name), own) is shown, (kind, name)
        assert can_preview(Unread(type=kind, filename=name), open_to_all) is False, (kind, name)


def test_what_only_bears_the_name_opens_as_what_it_is(shipped, client):
    """A PDF or a picture that a download named .html: the bytes say what it is, as at the file's own address."""
    prefix = board(client)
    for field, data, mime in (('file', b'%PDF-1.4\n', 'application/pdf'), ('file', PNG, 'image/png'),
                              ('image', PNG, 'image/png')):
        m = post(client, prefix, data, 'download.html', field)
        r = opened(client, prefix, m)
        assert m['buttons'] == OPEN and r.headers['Content-Type'] == mime and r.data == data
        assert r.headers.get('Content-Security-Policy') == client.get(m['content']).headers.get('Content-Security-Policy')


def test_a_paste_gets_no_open(shipped, client):
    """The page guesses what a paste is; the server doesn't know, so an HTML paste has its card alone."""
    prefix = board(client)
    client.post(f'{prefix}/message', data={'message': REPORT.decode()})
    [m] = messages(client, prefix)
    assert m['type'] == 'text' and m['buttons'] == []


def test_the_app_loads_it_from_its_own_folder(client):
    prefix = board(client)
    assert post(client, prefix, REPORT, 'report.html', 'text')['buttons'] == OPEN
    assert 'html' in wpaste.plugins.take().plugins
