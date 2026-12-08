'''The epub plugin: Open for a file post that is an EPUB by its bytes, and the reader page it answers with. The tests
load copies of the shipped preview, pdf and epub plugins into a plugin folder of their own (plugin_dir). What the
reader does in a browser (paging, the place, the theme, a hostile book) is checked by hand in Chromium and WebKit; no
test here runs its script.'''
import io
import os
import re
import zipfile

import pytest

import app as wpaste
import epub_books
from conftest import code_lines, messages, new_board, upload
from epub_books import make_epub, plain_book

OPEN = [{'plugin': 'preview', 'label': 'Open', 'kind': 'page', 'value': None}]
PDF = b'%PDF-1.4\n%%EOF\n'


@pytest.fixture
def shipped(plugin_dir, capsys):
    for name in ('preview', 'pdf', 'epub'):
        plugin_dir.copy_shipped(name)
    assert set(wpaste.plugins.take().plugins) == {'epub', 'pdf', 'preview'}
    assert 'plugins: loaded epub, pdf, preview' in capsys.readouterr().out
    return plugin_dir


@pytest.fixture
def epub():
    '''The loaded epub plugin's module (its epub_csp and is_epub).'''
    return wpaste.plugins.take().plugins['epub'].module


def file_post(client, data, name, prefix=''):
    upload(client, 'file', data, name, prefix=prefix)
    return messages(client, prefix)[0]


def test_epub_gets_open(shipped, client):
    slug, _ = new_board(client)
    for prefix in ('', f'/b/{slug}'):
        assert file_post(client, plain_book(), 'book.epub', prefix)['buttons'] == OPEN


def test_epub_by_bytes_not_name(shipped, client):
    """The OCF rule decides: the zip's first entry is `mimetype`, stored, holding application/epub+zip. An EPUB under
    another name gets Open; a zip named .epub that breaks the rule, a PDF named .epub (the PDF viewer's Open) and a
    text post don't get the reader."""
    book = plain_book()
    assert file_post(client, book, 'book.zip')['buttons'] == OPEN
    assert file_post(client, book, 'no-extension')['buttons'] == OPEN
    files = {'META-INF/container.xml': 'x'}
    assert file_post(client, make_epub(files, mimetype_stored=False), 'x.epub')['buttons'] == []
    assert file_post(client, make_epub(files, mimetype_first=False), 'x.epub')['buttons'] == []
    assert file_post(client, book[:57], 'cut.epub')['buttons'] == []
    assert file_post(client, b'PK\x03\x04' + book[4:30] + b'MIMETYPE' + book[38:], 'case.epub')['buttons'] == []
    pdf = file_post(client, PDF, 'x.epub')
    assert pdf['buttons'] == OPEN and client.get(f'/p/preview/{pdf["id"]}').mimetype == 'application/pdf'
    client.post('/message', data={'message': 'PK a text post'})
    assert messages(client)[0]['type'] == 'text' and messages(client)[0]['buttons'] == []


def test_is_epub_reads_the_first_58_bytes(shipped, epub):
    book = plain_book()
    assert epub.EPUB_HEAD == 58 and book[38:58] == b'application/epub+zip'
    assert epub.is_epub(book[:58]) and not epub.is_epub(book[:57])
    with_extra = book[:28] + b'\x04\x00' + book[30:]           # an extra field: the content isn't at 38
    assert not epub.is_epub(with_extra[:58])
    deflated = book[:8] + b'\x08\x00' + book[10:]
    assert not epub.is_epub(deflated[:58])


def test_the_epub_viewer_reads_58_bytes_of_a_post(shipped, client, monkeypatch):
    """can_preview() runs for every post on every list build, so it never reads a file whole."""
    reads = []
    real_open = wpaste.Post.open

    class Counted:
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.f.close()

        def read(self, size=-1):
            data = self.f.read(size)
            reads.append(size)
            return data

    monkeypatch.setattr(wpaste.Post, 'open', lambda post: Counted(real_open(post)))
    file_post(client, plain_book(paragraphs=2000), 'big.epub')
    assert messages(client)[0]['buttons'] == OPEN
    assert 58 in reads and set(reads) <= {5, 58}       # the PDF viewer reads 5


def reader(client, url):
    r = client.get(url)
    assert r.status_code == 200, r.status_code
    return r, r.get_data(as_text=True)


def body_attrs(page):
    body = re.search(r'<body ([^>]*)>', page).group(1)
    return dict(re.findall(r'(data-[a-z]+)="([^"]*)"', body))


def nonce_of(response):
    '''The nonce of a reader answer's policy (its only script source).'''
    return re.fullmatch(r"'nonce-([A-Za-z0-9_-]+)'", ' '.join(directives(response.headers['Content-Security-Policy'])
                                                              ['script-src'])).group(1)


def test_reader_answer(shipped, client, epub):
    m = file_post(client, plain_book(), "a<b>&'c.epub")     # a quote: the test client's multipart ends a name there
    assert m['filename'] == "a<b>&'c.epub"
    r, page = reader(client, f'/p/preview/{m["id"]}')
    nonce = nonce_of(r)
    assert r.mimetype == 'text/html' and r.headers['Content-Security-Policy'] == epub.epub_csp(nonce)
    assert r.headers['X-Content-Type-Options'] == 'nosniff'
    assert body_attrs(page) == {'data-book': f'/file/{m["id"]}', 'data-key': f'wpaste-epub::{m["id"]}'}
    assert '<a class="btn reader-back" href="/"' in page
    assert f'<a class="btn reader-download" href="/file/{m["id"]}" download="a&lt;b&gt;&amp;&#39;c.epub">' in page
    assert '<title>a&lt;b&gt;&amp;&#39;c.epub</title>' in page and "a<b>&'c" not in page
    head = page[:page.index('</head>')]
    # The page's two scripts, each with this answer's nonce: no other script runs on the page or in a book's frames.
    assert head.index(f'<script src="/static/js/theme.js" nonce="{nonce}"></script>') < head.index('rel="stylesheet"')
    assert f'<script type="module" src="/p/epub/static/reader.js" nonce="{nonce}"></script>' in head
    assert re.findall(r'nonce="([^"]*)"', page) == [nonce, nonce]
    assert '<link rel="stylesheet" href="/p/epub/static/reader.css">' in head
    # No inline script, handler or style: the policy refuses them all.
    assert len(re.findall(r'<script\b', page)) == len(re.findall(r'<script [^>]*src=', page)) == 2
    assert '<style' not in page and not re.findall(r'<[^>]*\s(?:style|on[a-z]+)=', page)


def test_reader_on_named_board(shipped, client, epub):
    slug, _ = new_board(client)
    m = file_post(client, plain_book(), 'book.epub', f'/b/{slug}')
    url = f'/b/{slug}/p/preview/{m["id"]}'
    r, page = reader(client, url)
    assert r.headers['Content-Security-Policy'] == epub.epub_csp(nonce_of(r))
    assert body_attrs(page) == {'data-book': f'/b/{slug}/file/{m["id"]}', 'data-key': f'wpaste-epub:{slug}:{m["id"]}'}
    assert f'<a class="btn reader-back" href="/b/{slug}"' in page
    # Logged out, a private board's reader answers as the board's door does, and the plugin's own files carry nothing
    # of any board.
    stranger = wpaste.app.test_client()
    denied = stranger.get(url)
    assert denied.status_code == 401 and denied.get_json()['auth_required'] is True
    assert stranger.get(f'/b/{slug}/file/{m["id"]}').status_code == 401
    for path in ('reader.js', 'reader.css', 'foliate/view.js'):
        r = stranger.get(f'/p/epub/static/{path}')
        assert r.status_code == 200 and slug.encode() not in r.data and m['id'].encode() not in r.data


@pytest.mark.parametrize('path, mime', [
    ('foliate/view.js', 'text/javascript'), ('foliate/epub.js', 'text/javascript'),
    ('foliate/vendor/zip.js', 'text/javascript'), ('reader.js', 'text/javascript'), ('reader.css', 'text/css'),
])
def test_static_served(shipped, client, path, mime):
    r = client.get(f'/p/epub/static/{path}')
    assert r.status_code == 200 and r.mimetype == mime and r.headers['X-Content-Type-Options'] == 'nosniff'


def test_the_vendored_library_is_whole():
    """Every module view.js reaches for an EPUB is there, unchanged from foliate-js 78914ae (docs/deps.md): the static
    imports of each shipped module resolve to a shipped file, and only the formats an EPUB never reaches (CBZ, FB2,
    MOBI, PDF) and search and text-to-speech, which the reader never calls, are left out."""
    root = os.path.join(wpaste.PLUGINS_DIR, 'epub', 'static', 'foliate')
    shipped_files = {os.path.relpath(os.path.join(d, f), root) for d, _, fs in os.walk(root) for f in fs}
    assert shipped_files == {'LICENSE', 'view.js', 'epub.js', 'epubcfi.js', 'paginator.js', 'fixed-layout.js',
                             'progress.js', 'overlayer.js', 'text-walker.js', 'vendor/zip.js',
                             'vendor/zip.js.LICENSE'}
    left_out = set()
    for name in shipped_files - {'LICENSE', 'vendor/zip.js.LICENSE', 'vendor/zip.js'}:
        with open(os.path.join(root, name), encoding='utf-8') as f:
            source = f.read()
        for target in re.findall(r"^import\b[^'()]*?'\./([^']+)'", source, re.M):
            assert target in shipped_files, (name, target)
        left_out |= set(re.findall(r"import\('\./([^']+)'\)", source)) - shipped_files
    assert left_out == {'comic-book.js', 'fb2.js', 'mobi.js', 'pdf.js', 'vendor/fflate.js', 'search.js', 'tts.js'}


def directives(policy):
    return {d.split()[0]: d.split()[1:] for d in (part.strip() for part in policy.split(';')) if d}


def test_csp_parts(shipped, epub, client):
    """Scripts only by the answer's nonce (no 'self': a book could name any script wpaste serves; no blob:, no inline,
    no eval); the book's pictures, fonts, styles and media only from blob:, data: and wpaste; its frames only blob:; no
    form posts, no <object>, no <base>, no framing by other sites; no source names another host. And a value the door
    can send (not a 500)."""
    m = file_post(client, plain_book(), 'book.epub')
    nonce = nonce_of(client.get(f'/p/preview/{m["id"]}'))
    assert len(nonce) == 22                                  # 128 bits in base64url, as CSP Level 3 asks
    policy = epub.epub_csp(nonce)
    d = directives(policy)
    assert d['script-src'] == [f"'nonce-{nonce}'"] and d['default-src'] == ["'self'"]
    assert 'script-src-elem' not in d and 'script-src-attr' not in d and 'worker-src' not in d
    assert d['form-action'] == ["'none'"] and d['object-src'] == ["'none'"] and d['base-uri'] == ["'none'"]
    assert d['frame-ancestors'] == ["'self'"] and d['frame-src'] == ['blob:']
    for name in ('img-src', 'font-src', 'media-src'):
        assert d[name] == ["'self'", 'blob:', 'data:'], name
    assert d['style-src'] == ["'self'", 'blob:', 'data:', "'unsafe-inline'"]
    allowed = {"'self'", "'none'", 'blob:', 'data:', "'unsafe-inline'", f"'nonce-{nonce}'"}
    assert {source for sources in d.values() for source in sources} <= allowed
    assert 'unsafe-eval' not in policy and 'wasm' not in policy and 'strict-dynamic' not in policy
    assert wpaste.SENDABLE_HEADER_VALUE.fullmatch(policy)


def test_a_fresh_nonce_for_each_answer(shipped, client):
    '''The nonce is what lets a script run, so no answer reuses one (CSP Level 3, "Nonce Reuse"): each makes its own,
    the same in its header and on both its scripts.'''
    m = file_post(client, plain_book(), 'book.epub')
    nonces = set()
    for _ in range(20):
        r, page = reader(client, f'/p/preview/{m["id"]}')
        nonce = nonce_of(r)
        assert re.findall(r'nonce="([^"]*)"', page) == [nonce, nonce]
        nonces.add(nonce)
    assert len(nonces) == 20


def test_the_book_is_served_as_the_board_serves_it(shipped, client):
    """The reader fetches the book from the post's own file URL: the bytes as stored, in the sandbox, as /file gives
    any file."""
    book = plain_book()
    m = file_post(client, book, 'book.epub')
    r = client.get(f'/file/{m["id"]}')
    assert r.status_code == 200 and r.data == book and r.headers['Content-Security-Policy'] == 'sandbox'
    assert zipfile.ZipFile(io.BytesIO(r.data)).namelist()[0] == 'mimetype'


@pytest.mark.parametrize('book', ['plain_book', 'hostile_book', 'fixed_layout_book', 'broken_book',
                                  'obfuscated_font_book'])
def test_every_test_book_gets_open(shipped, client, book):
    """The books of the browser checks (tests/epub_books.py) are EPUBs by their bytes, the broken one too (its first
    bytes are right; the reader then shows its error line)."""
    assert file_post(client, getattr(epub_books, book)(), 'book.bin')['buttons'] == OPEN


def test_reader_script_keeps_its_rules(client):
    """What the reader's script must never stop doing, pinned as whole statements (no test runs it; the browser checks
    are by hand): every storage call sits in a try (storage blocked: the book opens at its start), a link out of the
    book opens only to a web or mail address, with no opener and no referrer, and nothing is written as HTML."""
    lines = code_lines(client.get('/p/epub/static/reader.js').get_data(as_text=True))
    storage = [line for line in lines if 'localStorage' in line]
    assert len(storage) == 2 and all(line.startswith('try { ') for line in storage)
    opened = [line for line in lines if 'window.open(' in line or '.open(' in line and 'view.open' not in line]
    assert opened == ["if (['http:', 'https:', 'mailto:'].includes(url.protocol)) "
                      "window.open(url.href, '_blank', 'noopener,noreferrer');"]
    assert "view.addEventListener('external-link', onExternalLink);" in lines
    assert lines[lines.index('function onExternalLink(e) {') + 1] == 'e.preventDefault();'
    assert not [line for line in lines if re.search(r'innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|'
                                                     r'new Function', line)]
