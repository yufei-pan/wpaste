'''The text viewer: Open for a file post whose first 8 KiB are text, shown as plain text: UTF-8, and UTF-16 after a
byte-order mark, under their charset, a text in another encoding under none (the browser picks one). The tests
load copies of the shipped preview, pdf, epub and text plugins into a plugin folder of their own (plugin_dir); one test
loads the checkout's own folder, as the app does.'''
import codecs
import io

import pytest

import app as wpaste
from conftest import messages, new_board, upload
from epub_books import plain_book

OPEN = [{'plugin': 'preview', 'label': 'Open', 'kind': 'page', 'value': None}]
UTF8, UTF16 = 'text/plain; charset=utf-8', 'text/plain; charset=utf-16'
LOG = '2026-12-09 12:00 started 中文 ✓\r\nline 2\n'.encode() * 200
HEAD = 8192
PNG = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00'

GETS_OPEN = [
    (b'2026-12-09 12:00:01 INFO started\n2026-12-09 12:00:02 WARN slow\n', 'server.log'),
    (b'name,count\napples,3\n', 'table.csv'),
    (b'{"a": [1, 2, "\xe4\xb8\xad"]}\n', 'data.json'),
    (b'', 'empty.txt'),
    (b'<!doctype html><p>hi</p><script>alert(1)</script>\n', 'page.html'),
    (b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', 'picture.svg'),
    (b'alert(document.cookie)\n', 'code.js'),
    (b'a' * (HEAD - 2) + '中'.encode() + b' more', 'cut-in-the-head.txt'),    # the head ends inside 中
    (b'a' * HEAD + b'\0 binary after', 'nul-past-the-head.bin'),             # the documented weakness
    (codecs.BOM_UTF8 + b'# notes\n', 'utf8-mark.txt'),                       # UTF-8's own mark: still UTF-8
    (b'\x1b[1mdone\x1b[0m \x07\x08\x1a', 'terminal.log'),                   # valid UTF-8: only NUL makes it binary
    # Broken UTF-8, with more than four whole characters past ASCII to each broken one
    (LOG[26:], 'cut-at-its-start.log'),                                      # what `tail -c` leaves: it starts inside 中
    (LOG[:500] + b'\xff' + LOG[500:], 'a-stray-byte.log'),
    (LOG[:500] + b'\x07\x08\xff' + LOG[500:], 'a-damaged-terminal-capture.log'),    # BEL and backspace
    ('中文✓é好'.encode() + b'\xff', 'five-whole-one-broken.txt'),
]
# Text in an encoding that nothing in the file names: no charset goes out.
GETS_OPEN_NO_CHARSET = [
    (b'caf\xe9\n', 'latin1.txt'),
    ('“Größe: 12 €” – l’été\r\n'.encode('cp1252') * 400, 'windows.log'),
    (b'\x1b[31mcaf\xe9\x1b[0m\x0c\r\n', 'colours.log'),                     # the control bytes a text may hold
    ('错误：连接超时\n'.encode('gbk') * 50, 'gbk.log'),
    ('錯誤：連線逾時\n'.encode('big5') * 50, 'big5.log'),
    ('日本語のログ\n'.encode('shift_jis') * 50, 'sjis.log'),
    ('日本語のログ\n'.encode('euc_jp') * 50, 'euc.log'),
    ('Ошибка соединения\n'.encode('koi8_r') * 50, 'koi8.log'),
    ('中文✓é'.encode() + b'\xff', 'four-whole-one-broken.txt'),
    # One line of a log in GBK, which reads as three whole characters and one broken one
    ('2026-12-24 12:00:01 ERROR 设备状态 code=5\r\n'.encode('gbk'), 'one-line-gbk.log'),
    (b'ab\xe4', 'ends-inside.txt'),
]
TEXT16 = '2026-12-09 12:00 started 中文 ✓ 😀\r\nline 2\n' * 200
# UTF-16 after a byte-order mark: Windows PowerShell 5.1 writes redirected output that way (UTF-16 LE with a mark).
GETS_OPEN_UTF16 = [
    (codecs.BOM_UTF16_LE + TEXT16.encode('utf-16-le'), 'powershell.log'),
    (codecs.BOM_UTF16_BE + TEXT16.encode('utf-16-be'), 'big-endian.log'),
    (codecs.BOM_UTF16_LE, 'empty-utf16.txt'),
    # 2 + 4094 * 2 = 8190: the head ends between the two halves of 😀
    (codecs.BOM_UTF16_LE + ('a' * 4094 + '😀 more').encode('utf-16-le'), 'cut-in-a-pair.txt'),
]
NO_OPEN = [
    (b'a' * (HEAD - 1) + b'\0', 'nul-in-the-head.txt'),
    (b'caf\xe9\x07\n', 'a-control-byte.bin'),
    (LOG[:500] + b'\0\xff' + LOG[500:], 'damaged-with-a-nul.bin'),
    ('hi'.encode('utf-16-le'), 'utf16-no-mark.txt'),                         # no mark: NUL bytes, read as UTF-8
    (codecs.BOM_UTF16_LE + 'a\0b'.encode('utf-16-le'), 'utf16-nul.txt'),
    (codecs.BOM_UTF16_LE + b'\x00\xdc' + 'a'.encode('utf-16-le'), 'utf16-lone-low.txt'),
    (codecs.BOM_UTF16_BE + b'\xd8\x00' + 'a'.encode('utf-16-be'), 'utf16-high-then-not-low.txt'),
    (codecs.BOM_UTF16_LE + 'a'.encode('utf-16-le') + b'\x00\xd8', 'utf16-ends-inside.txt'),
    (codecs.BOM_UTF16_LE + b'a', 'utf16-odd-length.txt'),
    (codecs.BOM_UTF16_LE + '中文✓é'.encode(), 'utf8-after-a-utf16-mark.txt'),    # 11 bytes after it: an odd length
    ('hi'.encode('utf-32'), 'utf32.txt'),                                    # FF FE 00 00: a mark, then NUL
    (b'\xff\xfe' + bytes(range(256)), 'marked-binary.bin'),                 # U+D9D8 then U+DBDA: two highs
    (PNG, 'picture.bin'),
    (b'\xff\xd8\xff\xe0\x00\x10JFIF\x00', 'jpeg.bin'),
    (b'\x1f\x8b\x08\x08\x8a\xf0', 'gzip.bin'),                              # no NUL: 1F and 08 tell
]


@pytest.fixture
def shipped(plugin_dir, capsys):
    for name in ('preview', 'pdf', 'epub', 'text'):
        plugin_dir.copy_shipped(name)
    assert set(wpaste.plugins.take().plugins) == {'epub', 'pdf', 'preview', 'text'}
    assert 'plugins: loaded epub, pdf, preview, text' in capsys.readouterr().out
    return plugin_dir


@pytest.fixture
def text():
    '''The loaded text plugin's module (its text_type and TEXT_HEAD).'''
    return wpaste.plugins.take().plugins['text'].module


def file_post(client, data, name, prefix='', field='file'):
    '''Upload `data` named `name` and give the post it made: the upload must be answered 200 and add one post.'''
    before = {m['id'] for m in messages(client, prefix)}
    r = upload(client, field, data, name, prefix=prefix)
    assert r.status_code == 200, (name, r.status_code, r.get_json())
    made = [m for m in messages(client, prefix) if m['id'] not in before]
    assert len(made) == 1, (name, made)
    return made[0]


def test_a_text_file_post_gets_open_and_open_shows_it_as_plain_text(shipped, client):
    slug, _ = new_board(client)
    for prefix in ('', f'/b/{slug}'):
        m = file_post(client, LOG, 'server.log', prefix)
        assert m['type'] == 'file' and m['buttons'] == OPEN
        url = f'{prefix}/p/preview/{m["id"]}'
        r = client.get(url)
        assert r.status_code == 200 and r.data == LOG
        assert r.headers['Content-Type'] == 'text/plain; charset=utf-8'
        assert r.headers['X-Content-Type-Options'] == 'nosniff'
        assert r.headers['Content-Security-Policy'] == wpaste.POST_CSP
        assert r.headers['Content-Disposition'].startswith('inline')
        r = client.get(url, headers={'Range': 'bytes=0-9'})
        assert r.status_code == 206 and r.data == LOG[:10]


def test_a_utf16_file_with_a_mark_opens_as_utf16(shipped, client):
    slug, _ = new_board(client)
    for prefix in ('', f'/b/{slug}'):
        for data, name in GETS_OPEN_UTF16[:2]:
            m = file_post(client, data, name, prefix)
            assert m['type'] == 'file' and m['buttons'] == OPEN, name
            r = client.get(f'{prefix}/p/preview/{m["id"]}')
            assert r.status_code == 200 and r.data == data, name      # the bytes as stored, the mark too
            assert r.headers['Content-Type'] == 'text/plain; charset=utf-16', name
            assert r.headers['X-Content-Type-Options'] == 'nosniff'
            assert r.headers['Content-Security-Policy'] == wpaste.POST_CSP
            assert r.headers['Content-Disposition'].startswith('inline')
            assert r.data.decode('utf-16') == TEXT16                  # what a reader of the label and mark gets


def test_a_text_in_another_encoding_opens_with_no_charset(shipped, client):
    """No charset goes out, so the browser picks one. It is sent with nosniff and under the policy of every upload, the
    one the post's own file link carries, so nothing in it runs whatever is picked."""
    slug, _ = new_board(client)
    for prefix in ('', f'/b/{slug}'):
        for data, name in GETS_OPEN_NO_CHARSET:
            m = file_post(client, data, name, prefix)
            assert m['type'] == 'file' and m['buttons'] == OPEN, name
            r = client.get(f'{prefix}/p/preview/{m["id"]}')
            assert r.status_code == 200 and r.data == data, name      # the bytes as stored
            assert r.headers.getlist('Content-Type') == ['text/plain'], name
            assert r.headers['X-Content-Type-Options'] == 'nosniff'
            policy = client.get(m['content']).headers['Content-Security-Policy']
            assert r.headers['Content-Security-Policy'] == policy and policy.startswith('sandbox'), name
            assert r.headers['Content-Disposition'].startswith('inline')


def test_which_file_posts_get_the_text_viewer(shipped, client):
    for data, name in GETS_OPEN + GETS_OPEN_UTF16 + GETS_OPEN_NO_CHARSET:
        assert file_post(client, data, name)['buttons'] == OPEN, name
    for data, name in NO_OPEN:
        assert file_post(client, data, name)['buttons'] == [], name


def test_pdf_and_epub_never_reach_the_text_viewer(shipped, client, text):
    pdf = b'%PDF-1.4\n1 0 obj\n<< >>\nendobj\n%%EOF\n'
    assert text.text_type(io.BytesIO(pdf)) == UTF8            # ASCII: only the order of the viewers keeps it a PDF
    m = file_post(client, pdf, 'doc.pdf')
    assert m['buttons'] == OPEN and client.get(f'/p/preview/{m["id"]}').mimetype == 'application/pdf'
    book = plain_book()
    m = file_post(client, book, 'b.bin')
    r = client.get(f'/p/preview/{m["id"]}')
    assert m['buttons'] == OPEN and r.mimetype == 'text/html'
    assert "script-src 'nonce-" in r.headers['Content-Security-Policy']
    assert text.text_type(io.BytesIO(book)) is None
    assert text.text_type(io.BytesIO(b'PK\x03\x04\x14\x00\x00\x00\x08\x00')) is None


def test_text_posts_get_no_open(shipped, client):
    client.post('/message', data={'message': 'a pasted text'})
    assert messages(client)[0]['type'] == 'text' and messages(client)[0]['buttons'] == []
    m = file_post(client, b'# Notes\n', 'notes.md', field='text')
    assert m['type'] == 'text' and m['buttons'] == []


def test_html_and_svg_files_open_as_their_source(shipped, client):
    for data, name in ((b'<!doctype html><p>hi</p><script>alert(1)</script>\n', 'page.html'),
                       (b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', 'pic.svg')):
        m = file_post(client, data, name)
        r = client.get(f'/p/preview/{m["id"]}')
        assert r.status_code == 200 and r.data == data, name
        assert r.headers['Content-Type'] == 'text/plain; charset=utf-8', name
        assert r.headers['X-Content-Type-Options'] == 'nosniff'
        assert r.headers['Content-Security-Policy'] == wpaste.POST_CSP


def test_the_text_viewer_reads_its_head_and_no_more(shipped, client, monkeypatch):
    """can_preview() runs for every post on every list build: the text viewer reads a file post's first 8 KiB, never
    the whole file. The viewers are asked in name order, epub, pdf, text: the text viewer's last read is the head, and
    no viewer reads past it (how many reads the others make is their own business, not pinned here)."""
    reads, ends = [], []
    real_open = wpaste.Post.open

    class Counted:
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            ends.append(self.f.tell())
            self.f.close()

        def read(self, size=-1):
            data = self.f.read(size)
            reads.append(size)
            return data

    monkeypatch.setattr(wpaste.Post, 'open', lambda post: Counted(real_open(post)))
    upload(client, 'file', b'x' * 1024**2, 'big.log')
    reads.clear()
    ends.clear()
    assert messages(client)[0]['buttons'] == OPEN
    assert reads and reads[-1] == HEAD and all(0 < size <= HEAD for size in reads)
    assert HEAD in ends and max(ends) <= HEAD     # what was read, not how: a viewer reading on in chunks fails


def test_text_type(shipped, text):
    def look(data):
        return text.text_type(io.BytesIO(data))

    assert text.TEXT_HEAD == HEAD
    for data, name in GETS_OPEN:
        assert look(data) == UTF8, name
    for data, name in GETS_OPEN_UTF16:
        assert look(data) == UTF16, name
    for data, name in GETS_OPEN_NO_CHARSET:
        assert look(data) == 'text/plain', name
    for data, name in NO_OPEN:
        assert look(data) is None, name
    assert look(b'a' * HEAD) == UTF8
    assert look(b'a' * (HEAD - 2) + b'\xe4') == 'text/plain'           # the file ended after one byte past ASCII
    assert look(b'a' * (HEAD - 1) + b'\xe4') == UTF8                   # a file of HEAD bytes may go on: passes
    assert look(b'a' * (HEAD - 1) + '\u20ac'.encode()) == UTF8         # a head that ends inside one
    mark, a = codecs.BOM_UTF16_LE, 'a'.encode('utf-16-le')
    assert look(mark + a * 4095) == UTF16                              # 2 + 8190: exactly HEAD bytes
    assert look(mark + a * 4093 + b'\x00\xd8') is None                 # 8192 - 2: the file ended inside a pair
    assert look(mark + a * 4094 + b'\x00\xd8\x00\xdc') == UTF16       # the head ends inside one: passes


def test_the_bytes_only_a_binary_file_holds(shipped, text):
    """The "binary data bytes" of the WHATWG MIME Sniffing standard (section 3), written out here apart from the
    plugin's list: 0x00 to 0x08, 0x0B, 0x0E to 0x1A, 0x1C to 0x1F."""
    binary = bytes.fromhex('00 01 02 03 04 05 06 07 08 0b 0e 0f 10 11 12 13 14 15 16 17 18 19 1a 1c 1d 1e 1f')
    for byte in range(256):
        shown = text.text_type(io.BytesIO(b'caf\xe9 ' + bytes([byte])))
        assert shown == (None if byte in binary else 'text/plain'), hex(byte)


def test_the_app_loads_the_text_viewer_from_its_own_folder():
    assert {'epub', 'pdf', 'preview', 'text'} <= set(wpaste.plugins.take().plugins)
