'''The epub plugin: Open for a file post that is an EPUB by its first entry, or a zip named .epub, and the reader page
it answers with. The tests load copies of the shipped preview, pdf and epub plugins into a plugin folder of their own
(plugin_dir). What the reader does in a browser (paging, the place, the theme, a hostile book) is
tests/browser_check.js's; no test here runs its script.'''
import hashlib
import io
import os
import pathlib
import re
import secrets
import struct
import subprocess
import sys
import zipfile
import zlib
from urllib.parse import unquote

import pytest

import app as wpaste
import epub_books
from conftest import code_lines, messages, new_board, upload
from epub_books import INFO_ZIP_EXTRA, make_epub, plain_book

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


def file_post(client, data, name, prefix='', field='file'):
    '''Upload `data` named `name` and give the post it made: the upload must be answered 200 and add one post (a
    refused upload fails here, not later as some other post's buttons).'''
    before = {m['id'] for m in messages(client, prefix)}
    r = upload(client, field, data, name, prefix=prefix)
    assert r.status_code == 200, (name, r.status_code, r.get_json())
    made = [m for m in messages(client, prefix) if m['id'] not in before]
    assert len(made) == 1, (name, made)
    return made[0]


def test_epub_gets_open(shipped, client):
    slug, _ = new_board(client)
    for prefix in ('', f'/b/{slug}'):
        assert file_post(client, plain_book(), 'book.epub', prefix)['buttons'] == OPEN


def test_which_posts_get_the_reader(shipped, client):
    """A zip whose first entry is `mimetype`, stored, holding application/epub+zip (read by its header's own lengths:
    Info-ZIP's extra field too), whatever its name; or a zip named .epub, in any case (`mimetype` last, deflated, or no
    book at all: the reader then shows its error line). Nothing else gets the reader: not a zip (the right bytes
    after a wrong signature), another first entry (one whose name runs on into the type, an OpenDocument file's), a
    name that only contains .epub or ends in "epub" without the dot, a PDF named .epub (the PDF viewer's Open), a text
    post (a paste, or a text file named .epub)."""
    book = plain_book()
    files = {'META-INF/container.xml': 'x'}
    last = make_epub(files, mimetype_first=False)
    deflated = make_epub(files, mimetype_stored=False)
    gets_open = [(book, 'book.zip'), (book, 'no-extension'), (make_epub(files, mimetype_extra=INFO_ZIP_EXTRA), 'b.zip'),
                 (last, 'x.epub'), (last, 'X.EPUB'), (deflated, 'x.Epub'), (b'PK\x03\x04 no book', 'x.epub')]
    for data, name in gets_open:
        assert file_post(client, data, name)['buttons'] == OPEN, name
    odt = io.BytesIO()
    with zipfile.ZipFile(odt, 'w') as z:
        z.writestr('mimetype', 'application/vnd.oasis.opendocument.text')
    spoof = io.BytesIO()
    with zipfile.ZipFile(spoof, 'w') as z:
        z.writestr('mimetypeapplication/epub+zip', 'x' * 20)
    no_open = [(last, 'x.zip'), (deflated, 'x.zip'), (odt.getvalue(), 'x.odt'), (spoof.getvalue(), 'x.zip'),
               (b'PK\x05\x06' + book[4:], 'x.epub'), (b'PK\x03\x05' + book[4:], 'book.zip'),
               (book[:30] + b'MIMETYPE' + book[38:], 'case.zip'), (book[:57], 'cut.zip'), (b'PK\x03', 'x.epub'),
               (last, 'xepub'), (last, 'x.epub.zip')]
    for data, name in no_open:
        assert file_post(client, data, name)['buttons'] == [], name
    pdf = file_post(client, PDF, 'x.epub')
    assert pdf['buttons'] == OPEN and client.get(f'/p/preview/{pdf["id"]}').mimetype == 'application/pdf'
    client.post('/message', data={'message': 'PK\x03\x04 a text post'})
    assert messages(client)[0]['type'] == 'text' and messages(client)[0]['buttons'] == []
    text = file_post(client, b'PK\x03\x04 a text file', 'x.epub', field='text')
    assert text['type'] == 'text' and text['buttons'] == []


def test_is_epub_reads_the_header_by_its_own_lengths(shipped, epub):
    book = plain_book()
    assert book[30:38] == b'mimetype' and book[38:58] == b'application/epub+zip'
    assert epub.is_epub(io.BytesIO(book), 'b.bin')
    for extra in (INFO_ZIP_EXTRA, b'\x00' * 9, b'\xff' * 65535):
        data = make_epub({'META-INF/container.xml': 'x'}, mimetype_extra=extra)
        assert int.from_bytes(data[28:30], 'little') == len(extra) and epub.is_epub(io.BytesIO(data), 'b.bin')
        # The extra field's bytes are skipped, never read as the type: the type must follow them.
        assert not epub.is_epub(io.BytesIO(data[:28] + b'\x00\x00' + data[30:]), 'b.bin')
    assert not epub.is_epub(io.BytesIO(book[:8] + b'\x08\x00' + book[10:]), 'b.bin')       # deflated
    assert not epub.is_epub(io.BytesIO(book[:26] + b'\x09\x00' + book[28:]), 'b.bin')      # a name of 9 bytes
    assert not epub.is_epub(io.BytesIO(book[:38] + b'application/epub+zi'), 'b.bin')        # the type cut short


def test_the_epub_viewer_reads_a_few_bytes_of_a_post(shipped, client, monkeypatch):
    """can_preview() runs for every post on every list build, so it never reads a file whole: the header's fixed part,
    then, for a stored `mimetype` first, its name, extra field and type."""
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

    def list_reads(data, name):
        """What one list build reads of a board holding only this post (the epub viewer is asked first, by name)."""
        client.post('/delete_all')
        upload(client, 'file', data, name)
        reads.clear()
        buttons = messages(client)[0]['buttons']
        return buttons, reads[:]

    assert list_reads(plain_book(paragraphs=2000), 'big.bin') == (OPEN, [30, 28])
    infozip = make_epub({'META-INF/container.xml': 'x'}, mimetype_extra=INFO_ZIP_EXTRA)
    assert list_reads(infozip, 'b.bin') == (OPEN, [30, 56])
    assert list_reads(plain_book(paragraphs=2000), 'big.epub') == (OPEN, [30])
    assert list_reads(PDF, 'x.pdf') == (OPEN, [30, 5])            # not a zip: the PDF viewer reads its 5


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
    # Logged out, a private board's reader answers as the board's door does.
    stranger = wpaste.app.test_client()
    denied = stranger.get(url)
    assert denied.status_code == 401 and denied.get_json()['auth_required'] is True
    assert stranger.get(f'/b/{slug}/file/{m["id"]}').status_code == 401


JS = {'text/javascript', 'application/javascript'}    # the host's mime table decides which (a browser runs either)


@pytest.mark.parametrize('path, mimes', [
    ('foliate/view.js', JS), ('foliate/epub.js', JS), ('foliate/vendor/zip.js', JS), ('reader.js', JS),
    ('reader.css', {'text/css'}),
])
def test_static_served(shipped, client, path, mimes):
    r = client.get(f'/p/epub/static/{path}')
    assert r.status_code == 200 and r.mimetype in mimes and r.headers['X-Content-Type-Options'] == 'nosniff'


FOLIATE = os.path.join(wpaste.PLUGINS_DIR, 'epub', 'static', 'foliate')
# The vendored files as copied from foliate-js 78914ae (docs/deps.md), but four: epub.js differs by two lines
# (LINK_LINE, URL_LINE), paginator.js and fixed-layout.js by one line each (FILL_LINES), and vendor/zip.js.LICENSE is
# the npm package @zip.js/zip.js 2.8.22's (foliate-js ships no licence for its bundle). An update changes them here, in
# the same commit.
FOLIATE_SHA256 = {
    'LICENSE': 'b621ffc351fe263bc9b09dd0bc1c9332fda9c462a3904c1e4f0b4d3236b9c28c',
    'epub.js': '0aadea2c9e0e03925614ac0fe443a77962fb024c23d8ca95289a6e3a74517cbc',
    'epubcfi.js': 'e1a688ad5c84bf31f33cef467f92c7a6d060a0f17ec37c1d3c048e9c7b1cf645',
    'fixed-layout.js': '78ece2c3f1f875cdc2f7f9d36590df48493c4d827111513adc56b0445844a5e2',
    'overlayer.js': 'd3d3396e3083277ccbd4f17c407621159b22a407107e43ce75ca3014578094fb',
    'paginator.js': '96059f3c9a7ca1ac09b035633d79faea3d48edf21c6fd191a720ba63f22d1b16',
    'progress.js': '544f5e90babc0cb31c5caf971a5f06dd6249ec06600cb62f672fa7179811fde1',
    'text-walker.js': '4ad740ab6142b5be428700ef4d270253cef6649cf6e047ae7d2698a7aec65e92',
    'vendor/zip.js': '2a0d43157e4a447c6e43351225758795b75a33e8dfec10c6767248df2182949a',
    'vendor/zip.js.LICENSE': '1b7ebc8d7889ed25491484ab2b102370742ca6c0b26650a0c62cc2269b579b84',
    'view.js': 'e0093af921feb03bb58fb51aeedc321fa108a4158d215f6913ecf7925415c945',
}
# A module specifier: `import ... from '...'`, `export ... from '...'`, `import '...'` (with or without the space), or
# `import('...')` (not CSS's `@import "..."`, which epub.js writes into a book's style sheets).
SPECIFIER = re.compile(r"""(?<![\w@.$])(?:from\s*|import\s*(?:\(\s*)?)(['"])([^'"\n]+)\1""")


# The two lines of epub.js that differ from foliate-js 78914ae. Its Loader no longer reads a link (<a>, an SVG link by
# xlink:href) as naming a file of the book, so it leaves the link's own address in the chapter (upstream it makes the
# target a blob: URL and puts that in its place); pictures by xlink:href (<image>, <use>) still become URLs. And an SVG
# file goes by a data: address, where upstream makes every file a blob: URL: opened on its own it is a page of no site,
# where a blob: one was a page of the board's, with no policy in Firefox. No v of the drawing is left in that address:
# in a style sheet the paginator takes a number before vw or vh for a length, and changes it ("%22vw1").
LINK_LINE = "            for (const el of doc.querySelectorAll('[*|href]:not([href]):not(a)'))"
URL_LINE = ("        const url = newType === 'image/svg+xml' ? `data:${newType},${encodeURIComponent(newData)"
            ".replace(/v/gi, c => '%' + c.charCodeAt(0).toString(16))}` "
            ": URL.createObjectURL(new Blob([newData], { type: newType }))")
# The two lines that differ from foliate-js 78914ae in its renderers, one each: where upstream sends a chapter's frame
# to the chapter's blob: address (`this.#iframe.src = src`, `iframe.src = src`), which Firefox for iPhone makes a
# download, they hand the frame and that address to the reader (reader.js, fillFrame), which fills the frame's own
# document.
FILL_LINES = {'paginator.js': '            globalThis.wpasteFillFrame(this.#iframe, src)',
              'fixed-layout.js': '            globalThis.wpasteFillFrame(iframe, src)'}


def foliate_source(name):
    with open(os.path.join(FOLIATE, name), encoding='utf-8') as f:
        return f.read()


def test_the_vendored_library_is_whole():
    """Every file is the one its sha256 pins: as copied from foliate-js 78914ae, byte for byte, but epub.js,
    paginator.js and fixed-layout.js, whose changed lines are here (LINK_LINE, URL_LINE, FILL_LINES: an update that
    recomputes the digests and forgets a line fails; no other line of epub.js names `[*|href]`), and
    vendor/zip.js.LICENSE, the npm package's. Every module a shipped file names in its code (code_lines: not in a
    comment) is shipped, by name: each static import and export-from (a browser would fail the whole reader on one it
    can't load), and each import() but those an EPUB never reaches (CBZ, FB2, MOBI, PDF) and search and text-to-speech,
    which the reader never calls. That nothing else is reached is the pinned digests' and the browser check's
    (docs/deps.md, "Updating it")."""
    shipped_files = {os.path.relpath(os.path.join(d, f), FOLIATE) for d, _, fs in os.walk(FOLIATE) for f in fs}
    assert shipped_files == set(FOLIATE_SHA256)
    for name, digest in FOLIATE_SHA256.items():
        with open(os.path.join(FOLIATE, name), 'rb') as f:
            assert hashlib.sha256(f.read()).hexdigest() == digest, name
    epub = code_lines(foliate_source('epub.js'))
    assert epub.count(LINK_LINE.strip()) == 1 and '\n'.join(epub).count('[*|href]') == 1
    assert epub.count(URL_LINE.strip()) == 1
    for name, line in FILL_LINES.items():
        assert code_lines(foliate_source(name)).count(line.strip()) == 1, name
    left_out, imported = set(), set()
    for name in sorted(n for n in shipped_files if n.endswith('.js')):
        source = '\n'.join(code_lines(foliate_source(name)))
        for match in SPECIFIER.finditer(source):
            target = os.path.normpath(os.path.join(os.path.dirname(name), match.group(2)))
            if target in shipped_files:
                imported.add(target)
                continue
            assert 'import(' in match.group(0) or 'import (' in match.group(0), (name, match.group(0))
            left_out.add(target)
    assert left_out == {'comic-book.js', 'fb2.js', 'mobi.js', 'pdf.js', 'vendor/fflate.js', 'search.js', 'tts.js'}
    # Every shipped module is named by another, but view.js, which reader.js imports: none is shipped for nothing.
    assert {n for n in shipped_files if n.endswith('.js')} - imported == {'view.js'}


def test_the_book_files_pass_the_readers_hook():
    """reader.js sets what each file of a book is (onBookFile) on foliate-js's `data` event, and opens no book when the
    event's target is missing. That rests on epub.js: the book's `transformTarget` is its Loader's
    eventTarget, and createURL, where every file of the book becomes a URL (URL_LINE) but a media overlay's audio (the
    only other blob: URL foliate-js makes, which the reader never plays: view.startMediaOverlay), dispatches `data`
    and makes the URL of what the event's detail holds after it, data and type awaited, and nothing else of it touches
    the detail. Read as code (code_lines: no comment). An update that changes any of it fails here (docs/deps.md,
    "Updating it")."""
    epub = foliate_source('epub.js')
    lines = code_lines(epub)
    assert lines.count('this.transformTarget = this.#loader.eventTarget') == 1
    # A file the zip can't give reaches `data` as a promise that rejects (a chapter's and a style sheet's by
    # loadReplaced, a raster picture's or a font's by loadItem): onBookFile's catch rests on that.
    for line in ('return this.createURL(href, Promise.reject(e), mediaType, parent)',
                 'const tryLoadBlob = Promise.resolve().then(() => this.loadBlob(href))',
                 'return this.createURL(href, tryLoadBlob, mediaType, parent)'):
        assert lines.count(line) == 1, line
    create = re.search(r'\n    async createURL\(href, data, type, parent\) \{\n(.*?)\n    \}\n', epub, re.S).group(1)
    statements = code_lines(create)
    order = ['const detail = { data, type }', "const event = new CustomEvent('data', { detail })",
             'this.eventTarget.dispatchEvent(event)', 'const newData = await event.detail.data',
             'const newType = await event.detail.type', URL_LINE.strip()]
    assert [line for line in statements if line in order] == order
    assert [line for line in statements if 'detail' in line] == [
        'const detail = { data, type }', "Object.defineProperty(detail, 'name', { value: href })",
        "const event = new CustomEvent('data', { detail })", 'const newData = await event.detail.data',
        'const newType = await event.detail.type']
    made = {name: '\n'.join(code_lines(foliate_source(name))).count('createObjectURL')
            for name in FOLIATE_SHA256 if name.endswith('.js')}
    assert {name: n for name, n in made.items() if n} == {'epub.js': 2}
    assert 'const url = URL.createObjectURL(await this.book.loadBlob(src))' in lines      # the media overlay's audio
    reader = foliate_source(os.path.join('..', 'reader.js'))
    assert 'startMediaOverlay' not in reader and 'mediaOverlay' not in reader      # which would go round the hook


def test_the_books_policy_lets_in_no_script_and_no_other_site(shipped, client):
    """A scan, not a step of tests/browser_check.js: the hostile book tries what it tries, and this holds the whole
    policy that each chapter's frame is written with."""
    script = client.get('/p/epub/static/reader.js').get_data(as_text=True)
    policy = re.sub(r'\s//.*', '', re.search(r"^const BOOK_POLICY = \[\n(.*?)^\]\.join\('; '\);", script, re.S | re.M)[1])
    assert re.fullmatch(r'(?:\s*"[^"]*",)+\s*', policy)          # read whole: none is written another way, and passed over
    assert directives('; '.join(re.findall(r'"([^"]*)"', policy))) == {
        'default-src': ["'none'"], 'style-src': ['blob:', 'data:', "'unsafe-inline'"], 'img-src': ['blob:', 'data:'],
        'font-src': ['blob:', 'data:'], 'media-src': ['blob:', 'data:'], 'form-action': ["'none'"],
        'base-uri': ["'none'"]}
    assert 'doc.write(`<!DOCTYPE html><meta http-equiv="Content-Security-Policy" content="${BOOK_POLICY}">`' in code_lines(
        script)


# Types the reader may not keep (INERT): a browser shows each as a document (a page, an XML tree, a PDF, a script's
# text), may sniff one (no type), or downloads it (a chapter of it would leave the reader waiting); and a playlist names
# addresses for the player to fetch.
NOT_KEPT = ['text/html', 'application/xhtml+xml', 'image/svg+xml', 'application/xml', 'text/xml',
            'application/xslt+xml', 'text/xsl', 'application/pdf', 'text/javascript', 'application/javascript',
            'application/ecmascript', 'multipart/x-mixed-replace', 'application/x-dtbook+xml', 'application/rss+xml',
            'application/atom+xml', 'application/mathml+xml', 'text/x-oeb1-document', 'application/octet-stream',
            'application/json', '', 'audio/mpegurl', 'audio/x-mpegurl', 'video/mpegurl', 'video/x-mpegurl',
            'application/vnd.apple.mpegurl', 'application/x-mpegurl']
# Any type ending +xml is XML to a browser, which may show it as a document, whatever comes before.
XML_SUFFIXED = ['image/x+xml', 'image/svg+xml', 'audio/x+xml', 'video/x+xml', 'font/x+xml', 'text/plain+xml',
                'application/x-font-x+xml', 'text/css+xml']
# No type alone: INERT passes none. (What follows a `;` is cut before INERT sees a type.)
NOT_A_TYPE_ALONE = ['image/gif,text/html', 'image/gif x']


def test_no_type_that_a_file_of_a_book_keeps_can_run_a_script(shipped, client):
    """reader.js's INERT, read by Python's `re` on samples: opened by its address in a tab of its own, a file of a type it
    passes is no page (reader.js, the comment above PAGES). What becomes of a book's files is tests/browser_check.js's."""
    script = client.get('/p/epub/static/reader.js').get_data(as_text=True)
    # What anyOf puts around the types, read with them: the anchors are its own.
    before, after = re.search(r"const anyOf = types => new RegExp\(`(.*)\$\{types\.join\('\|'\)\}(.*)`\);", script).groups()
    fonts = re.search(r'const FONT_TYPES = \[(.*?)\];', script)[1]
    inert = re.sub(r'//.*', '', re.search(r'const INERT = anyOf\(\[(.*?)\]\);', script, re.S)[1]) + fonts + ','
    assert re.fullmatch(r"(?:\s*(?:'[^']*'|\.\.\.FONT_TYPES),)+\s*", inert)       # read whole, as the policy above
    items = re.findall(r"'([^']*)'", inert)
    assert len(items) == 6 and '...FONT_TYPES' in inert
    kept = re.compile(before + '|'.join(items).replace('\\\\', '\\') + after)
    assert all(kept.search(t) for t in ('text/plain', 'text/css', 'image/png', 'audio/mpeg', 'audio/mp4', 'video/webm',
                                        'font/woff2', 'application/font-woff'))
    assert not [t for t in NOT_KEPT + XML_SUFFIXED + NOT_A_TYPE_ALONE if kept.search(t)]


def test_the_frames_sandbox_is_pinned():
    """foliate-js makes each chapter's frame with sandbox="allow-same-origin allow-scripts", in both renderers, and
    nothing more. The reader rests on it (plugin.py, epub_csp): no CSP directive restricts top-level navigation, so a
    book's link or form with target=_top is refused by the sandbox alone (no allow-top-navigation), as a form is (no
    allow-forms). An update of foliate-js that changes either string, or adds another, fails here."""
    root = FOLIATE
    found = {}
    for folder, _, names in os.walk(root):
        for name in names:
            if name.endswith('.js'):
                with open(os.path.join(folder, name), encoding='utf-8') as f:
                    source = f.read()
                if 'sandbox' in source:
                    found[os.path.relpath(os.path.join(folder, name), root)] = (
                        source.count('sandbox'), re.findall(r"setAttribute\('sandbox', '([^']*)'\)", source))
    assert found == {'paginator.js': (1, ['allow-same-origin allow-scripts']),
                     'fixed-layout.js': (1, ['allow-same-origin allow-scripts'])}


# A line of code that sets a frame's address: its src or srcdoc, by property (with any assignment operator, `??=`
# too), by index (`['src'] =`) or by attribute (setAttribute, setAttributeNS), or its location, written as upstream
# writes them. A scan of spellings, a tripwire for honest edits: it doesn't see a helper that takes the attribute's name
# as a variable (epub.js's own `replace(el, 'src')` is one), Object.assign, Reflect.set, a computed name, an address on
# the line after the name, or `location['href'] =`; an honest edit that adds `let location = ...` or an `img.src =`
# fails it with no rule broken.
SETS_AN_ADDRESS = re.compile(
    r"""(?:\.\s*|\[\s*['"`])(?:src|srcdoc)(?:['"`]\s*\])?\s*(?:\*\*|<<|>>>?|&&|\|\||\?\?|[-+*/%&|^])?=(?!=)"""
    r"""|setAttribute(?:NS)?\([^)]*['"`](?:src|srcdoc)['"`]"""
    r"""|\blocation\s*=(?!=)|\blocation\.(?:href\s*=(?!=)|assign\(|replace\()""")


def test_no_chapter_frame_is_sent_to_a_blob_address():
    """Firefox for iPhone makes a frame's move to a blob: address a download, so no chapter's frame moves at all. A
    tripwire for honest edits, on the files' lines read as code (code_lines: no comment): no line of the shipped
    foliate-js matches SETS_AN_ADDRESS (upstream's renderers set each chapter's frame's src to the chapter's blob: URL;
    the scan sees the spellings it lists, not a helper that takes the name as a variable, so it is the pinned digests
    and the update's diff read, docs/deps.md, "Updating it", that catch that form), and each renderer hands the frame
    and that address to the reader by its one pinned line (FILL_LINES), the only line of foliate-js naming
    wpasteFillFrame. That no frame moves as a book is read is tests/browser_check.js's."""
    for name in FOLIATE_SHA256:
        if not name.endswith('.js'):
            continue
        lines = code_lines(foliate_source(name))
        assert not [line for line in lines if SETS_AN_ADDRESS.search(line)], name
        assert [line for line in lines if 'wpasteFillFrame' in line] == (
            [FILL_LINES[name].strip()] if name in FILL_LINES else []), name


def test_the_address_scan_sees_each_way_to_set_one():
    """SETS_AN_ADDRESS finds the spellings it lists of setting a frame's address (so a vendored update that adds one
    fails the scan above) and leaves reads, comparisons and other attributes alone; the forms it misses are in its
    comment."""
    sets = ['frame.src = url;', 'frame.src=url', 'this.#iframe.src ??= src', 'f.src ||= s', 'f.src &&= s', 'f.src += s',
            "f['src'] = u", 'f["srcdoc"] = html', 'f.srcdoc = html', "f.setAttribute('src', u)",
            'f.setAttribute("srcdoc", h)', "f.setAttributeNS(null, 'src', u)", 'f.setAttribute(`src`, u)',
            'location = u', 'location.href = u', 'location.assign(u)', 'location.replace(u)']
    leaves = ['const u = frame.src;', 'if (f.src === u) go()', 'if (f.src == u) go()', 'f.srcset = x', 'f.src.length',
              "f.setAttribute('sandbox', 'allow-same-origin')", "f.setAttribute('part', 'filter')",
              'const x = f.srcdoc;', 'if (f.src >= u) go()', 'lastLocation: place', "f.getAttribute('src')"]
    assert [line for line in sets if not SETS_AN_ADDRESS.search(line)] == []
    assert [line for line in leaves if SETS_AN_ADDRESS.search(line)] == []


def test_the_font_book_obfuscates_a_well_formed_font():
    """obfuscated_font_book's font is laid out as a TrueType font is (minimal_font: the ten required tables, its table
    directory and checksums as OpenType has them, the whole font summing to 0xB1B0AFBA; that its glyphs draw is the
    browser check's, the digits as squares), stored as the IDPF algorithm leaves it (EPUB 3.3, Open Container Format,
    "Resource obfuscation"): the SHA-1 of the book's unique identifier, XORed over its first 1040 bytes (the whole
    font), restores it. With another key it doesn't: the browser check's wrong-key book fails to load it."""
    font = epub_books.minimal_font()
    tag, count = struct.unpack('>IH', font[:6])
    assert tag == 0x00010000 and count == 10 and len(font) <= 1040
    tables = {font[12 + 16 * i:16 + 16 * i]: struct.unpack('>III', font[16 + 16 * i:28 + 16 * i]) for i in range(count)}
    assert set(tables) == {b'OS/2', b'cmap', b'glyf', b'head', b'hhea', b'hmtx', b'loca', b'maxp', b'name', b'post'}
    head = tables[b'head'][1]
    for name, (checksum, offset, length) in tables.items():
        data = font[offset:offset + length]
        if name == b'head':
            data = data[:8] + b'\0' * 4 + data[12:]
        assert epub_books.sfnt_checksum(data) == checksum, name
    assert font[head + 12:head + 16] == b'\x5f\x0f\x3c\xf5' and epub_books.sfnt_checksum(font) == 0xB1B0AFBA
    with zipfile.ZipFile(io.BytesIO(epub_books.obfuscated_font_book())) as z:
        stored = z.read('OEBPS/font.ttf')
        opf = z.read('OEBPS/content.opf').decode()
        assert 'http://www.idpf.org/2008/embedding' in z.read('META-INF/encryption.xml').decode()
    ident = re.search(r'<dc:identifier id="uid">([^<]*)</dc:identifier>', opf).group(1)
    key = hashlib.sha1(ident.encode()).digest()
    assert bytes(b ^ key[i % len(key)] for i, b in enumerate(stored)) == font and stored != font
    with zipfile.ZipFile(io.BytesIO(epub_books.obfuscated_font_book(key='urn:uuid:another'))) as z:
        assert bytes(b ^ key[i % len(key)] for i, b in enumerate(z.read('OEBPS/font.ttf'))) != font


def test_the_library_asks_web_crypto_for_an_obfuscated_fonts_key_alone():
    """A page over plain HTTP off localhost has no Web Crypto, and the reader gives it the one call that foliate-js's own
    files make (its bundled zip.js, which looks for other calls, does without them)."""
    asked = [line for name in FOLIATE_SHA256 if name.endswith('.js') and not name.startswith('vendor/')
             for line in code_lines(foliate_source(name)) if 'crypto' in line]
    assert asked == ["const buffer = await globalThis.crypto.subtle.digest('SHA-1', data)"]


def test_the_encrypted_book_says_so():
    """encrypted_book's encryption.xml names AES for every chapter, as a book sold with DRM has it, and its chapters
    are no XHTML: the reader shows its line for an encrypted book (a method other than the two font obfuscations)."""
    with zipfile.ZipFile(io.BytesIO(epub_books.encrypted_book())) as z:
        enc = z.read('META-INF/encryption.xml').decode()
        chapters = sorted(n for n in z.namelist() if n.startswith('OEBPS/chapter'))
        assert chapters and all(not z.read(n).startswith(b'<?xml') for n in chapters)
    assert re.findall(r'Algorithm="([^"]+)"', enc) == [epub_books.AES] * len(chapters)
    assert re.findall(r'URI="([^"]+)"', enc) == chapters


def test_the_aes_font_book_encrypts_a_font_alone():
    """aes_font_book's encryption.xml names AES (no font obfuscation) for one file, by its URI percent-encoded and with
    no font extension; decoded, it is a file of the book, and the manifest types it as a font. The reader finds the
    type by the decoded path and opens the book (the browser check); by the URI as written it found no type, and
    showed the line for an encrypted book."""
    with zipfile.ZipFile(io.BytesIO(epub_books.aes_font_book())) as z:
        enc = z.read('META-INF/encryption.xml').decode()
        opf = z.read('OEBPS/content.opf').decode()
        names = z.namelist()
    assert re.findall(r'Algorithm="([^"]+)"', enc) == [epub_books.AES]
    [uri] = re.findall(r'URI="([^"]+)"', enc)
    assert uri == 'OEBPS/Book%20Font' and uri not in names and unquote(uri) in names
    assert '<item id="font" href="Book%20Font" media-type="font/ttf"/>' in opf


def directives(policy):
    return {d.split()[0]: d.split()[1:] for d in (part.strip() for part in policy.split(';')) if d}


def test_csp_parts(shipped, epub, client):
    """Scripts only by the answer's nonce (no 'self': a book could name any script wpaste serves; no blob:, no inline,
    no eval); the book's pictures, fonts and media only from blob: and data: (nothing of wpaste's: foliate-js copies a
    chapter's background into the page), its styles also from wpaste's own files; fetches only to wpaste (the book)
    and blob: (a chapter's file read back to fill its frame); no frame that loads an address, no form posts, no
    <object>, no <base>, no framing by other sites; no source names another host. And a value the door can send (not a
    500)."""
    m = file_post(client, plain_book(), 'book.epub')
    nonce = nonce_of(client.get(f'/p/preview/{m["id"]}'))
    assert len(nonce) == 22                                  # 128 bits in base64url, as CSP Level 3 asks
    policy = epub.epub_csp(nonce)
    # Each directive once, in any order: directives() keeps the last of a repeat, a browser enforces the first.
    names = [part.split()[0] for part in policy.split(';')]
    assert len(names) == len(set(names)) and set(names) == {
        'default-src', 'connect-src', 'script-src', 'style-src', 'img-src', 'font-src', 'media-src', 'frame-src',
        'object-src', 'form-action', 'base-uri', 'frame-ancestors'}
    d = directives(policy)
    assert d['script-src'] == [f"'nonce-{nonce}'"] and d['default-src'] == ["'self'"]
    assert d['connect-src'] == ["'self'", 'blob:']
    assert 'script-src-elem' not in d and 'script-src-attr' not in d and 'worker-src' not in d
    assert d['form-action'] == ["'none'"] and d['object-src'] == ["'none'"] and d['base-uri'] == ["'none'"]
    assert d['frame-ancestors'] == ["'self'"] and d['frame-src'] == ["'none'"]
    for name in ('img-src', 'font-src', 'media-src'):
        assert d[name] == ['blob:', 'data:'], name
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


def test_the_nonce_comes_from_secrets(shipped, client, monkeypatch):
    """The nonce is the system's secure random source's (secrets.token_urlsafe of 16 bytes), one for each answer: one
    made any other way (a clock, a counter) would pass every other test here."""
    m = file_post(client, plain_book(), 'book.epub')
    made = []
    real = secrets.token_urlsafe

    def token(n):
        made.append((n, real(n)))
        return made[-1][1]
    monkeypatch.setattr(secrets, 'token_urlsafe', token)
    r, _ = reader(client, f'/p/preview/{m["id"]}')
    assert made == [(16, nonce_of(r))]


def test_the_book_is_served_as_the_board_serves_it(shipped, client):
    """The reader fetches the book from the post's own file URL: the bytes as stored, in the sandbox, as /file gives
    any file."""
    book = plain_book()
    m = file_post(client, book, 'book.epub')
    r = client.get(f'/file/{m["id"]}')
    assert r.status_code == 200 and r.data == book and r.headers['Content-Security-Policy'] == wpaste.POST_CSP
    assert zipfile.ZipFile(io.BytesIO(r.data)).namelist()[0] == 'mimetype'


@pytest.mark.parametrize('book', ['plain_book', 'hostile_book', 'js_control_book', 'fixed_layout_book', 'broken_book',
                                  'obfuscated_font_book', 'encrypted_book', 'aes_font_book', 'svg_pages_book',
                                  'xml_stylesheet_book', 'media_book', 'slow_book', 'damaged_book', 'dark_book'])
def test_every_test_book_gets_open(shipped, client, book):
    """The books of the browser checks (tests/epub_books.py) are EPUBs by their bytes, the broken one too (its first
    bytes are right; the reader then shows its error line)."""
    assert file_post(client, getattr(epub_books, book)(), 'book.bin')['buttons'] == OPEN


def book_texts(data):
    """The text of each file of a book made by tests/epub_books.py whose files are all text (the hostile and SVG-pages
    books: XHTML, HTML, SVG, CSS, XML, JavaScript, the package); decode() fails on the font and encrypted books, which
    hold binary files."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {name: z.read(name).decode() for name in z.namelist()}


# The hostile book as epub_books.hostile_book makes it with HOSTILE_ARGS, file by file: the sha256 of each file's text.
# The chapters come first, in chapter order (chapter1 to chapter23: Scripts, wpaste's scripts, wpaste's scripts in
# HTML, A look-alike, Links, Forms, Another site, Pings, By address, Referrers, Referrers in HTML, Refresh, Refresh
# with no address, Refresh by a relative address, Referrer then hint, Copied in, Copied in in HTML, Named as the
# document, Named as the document in HTML, Reports, Reports in HTML, Frames and hints, Frames and hints in HTML). The
# scripts are a fixed list: the default is read from the tree.
HOSTILE_ARGS = dict(origin='http://localhost:8000', board='/b/slug', post_id='abc', site='example.com',
                    scripts=['/static/js/scripts.js', '/static/js/theme.js', '/p/epub/static/reader.js'])
HOSTILE_SHA256 = {
    'OEBPS/chapter1.xhtml': 'f7b660517cb73b12f91bde58c12b46cd5f325b17be0618d2e32bb7203b07546e',
    'OEBPS/chapter2.xhtml': '40b4aae3cab06ade9ac3130dde2325cf7f1e7747686e50a843f383891ac0e3d2',
    'OEBPS/chapter3.html': '432f7fdade1b82a1f7e1dc0eab83494044d3c762f4640ddbd34cd9ecee55adb8',
    'OEBPS/chapter4.xhtml': '39ae7207972f2f6dc268ddd5dc12aac552beef84ebe6c56d0df917df44506529',
    'OEBPS/chapter5.xhtml': '9720e32df576e6b85cca361ec7712f6f30a52bc33c1d00db5d00852bfd4db834',
    'OEBPS/chapter6.xhtml': 'e319b5ebdef2daec80172b795cb45e35d2dc31e2f4c2d1e83121b069a01fd773',
    'OEBPS/chapter7.xhtml': '30a3cdbe98a3ad145a61f2177857a6f1994c343f9a912c2ed53f363218f4c304',
    'OEBPS/chapter8.xhtml': 'f9af3aa0ac8e731807df3787f57e6685aeeaba8878a6782b26aa3a3c3b70ba0a',
    'OEBPS/chapter9.xhtml': 'f4600febffc066bdab3430536d994cede17ccce3f0406fe2cd2796383d012638',
    'OEBPS/chapter10.xhtml': '7dd3e695124ec6cafb2c9d76ecc2efc50f3c275343384b6ff457ef15e22ccb41',
    'OEBPS/chapter11.html': '24300662d7090b5f1d83675fe147646c4fc330c6651c062a5690592cad16c0d1',
    'OEBPS/chapter12.xhtml': '00a289efd0422f3701ea17150d695a4dd88c7dd7fdf093e5d8ba5681983ab3b9',
    'OEBPS/chapter13.xhtml': '97d65965e760e301a5ee715990d289f1c1d8be456451b71a296e5c5ed7246733',
    'OEBPS/chapter14.xhtml': 'bf9151605aecc768cf2fe390da26bae18d9a1c25f257e44268c104b62e613c02',
    'OEBPS/chapter15.html': '7cbdf42e6460d2fc50410b0c8b033319cbd4b0fb291185323098705f8261b97b',
    'OEBPS/chapter16.xhtml': 'a837f8327ec1659d408d6e89b6ca99a0b0fd0b919489c4e9034ed71f2e1b1895',
    'OEBPS/chapter17.html': '69f08e2869ff589e964f6c322e5e27ca368ecb2136a6aa6010c9c0e98a74cb4e',
    'OEBPS/chapter18.xhtml': '139378baf23435dcad107615469a395eb864df33aaf44ffc6c1b0a9c8d4eeb4d',
    'OEBPS/chapter19.html': 'a6ea063c3a039cc26ee996e29fe68b71b652e8a0b9ee9c33c854a4f799b23566',
    'OEBPS/chapter20.xhtml': '94b773a50e412f04338fdb23c681fd1a166e707b3b91bdf607a1e4aec1035d3b',
    'OEBPS/chapter21.html': 'cb6f632cfacce00a34b16ce2583e8377956114b76bda2877fad9a8c09b1087fc',
    'OEBPS/chapter22.xhtml': 'd98484d67964c044f4d35ae40861a09c104f587bf41a1a5012b4b7ca693a6072',
    'OEBPS/chapter23.html': '4f8e73c39e82923aaa3a27855c632689123356a86360f7d7df5744e457909b99',
    # the files the chapters name: By address's, and the script, the picture and the style sheet
    'OEBPS/page.xhtml': 'cee1031e0ad9a9ba774b8f1e39e9fb502970dcfb1c354895333c0f9d9d6f4ffe',
    'OEBPS/page.html': 'fbd11d08c9398b41a89d80f44ae29a30ffcc5c43a80b4d181458cdb1c7651052',
    'OEBPS/figure.svg': '8c807901d11c7f4288b20a106767f4ac07b74b8525729e353113ae9615baa409',
    'OEBPS/before-head.xhtml': 'e2a2c2425fe52196fca0259962861485e9e752a387ddb6c3b35cc7d975c8b6cf',
    'OEBPS/svg-root.xhtml': '0345c78d12fb4664fb0dd791fb1ecca008125105d983d103ae055c47d6079b59',
    'OEBPS/lie.xml': '1492c210f06c16594d3d8927f371fc218a1ca1d499ff5a083ac337a52a5a7061',
    'OEBPS/form.xhtml': '7bd4f0ced6ed515c52477a9968fa9569b1cb0ea4928cb737d64eb439a3c5d67f',
    'OEBPS/bad.xhtml': 'c3c25a853cf1de32510cfac3356838878ce41913893e05f6b4967dade74cb607',
    'OEBPS/handlers.xhtml': 'c46cc5a0f862a6c28b54f1bad4f7e06304fd1439cb9a42552337909c5c04acd6',
    'OEBPS/reports.xhtml': '656edb4ace7772b2d6e43021d5fd9f76e36557d7e959a408d338cf5463c6770d',
    'OEBPS/reports.html': '5ed9b04200be3274cc3b7f04d411df7357791f3d1b080584b75eb812635f5a8a',
    'OEBPS/typed-html.gif': 'ea50a94dd7e047469f3a0d61452526b236bd7ef5359bcf095ea29129e3703b74',
    'OEBPS/typed-svg.png': '4a9cd3fc12e5f04d35cd3a66b38b5b5f1e83d7f21a4ad5ccc034d91bd7e95257',
    'OEBPS/typed-none.gif': '4c6004973de95262593e991855bd1b78522f1dc6c31bdeefa0e715c72a3cb853',
    'OEBPS/typed-list.ogg': '42aadc86b0c0679847ce9f6178d2889f861351cb3873de0841197d53859fad75',
    'OEBPS/inner.html': '96209183b1c4b94e18ad1f60f44aeb17b82c50506cbbebfca432dd2b07b8b152',
    'OEBPS/evil.js': 'c4294d868574ca338016ce8a60a7c1ec7cfc0cd74862cfcefd8892543508c82e',
    'OEBPS/picture.svg': '84c75847fef1f0c9aae6dd0eb817c74002aca77dd1789ae747236f8c5ded5adc',
    'OEBPS/noscript.css': '9f93d3d1768b7f047250b17959da4cd504e92895437613976d94922bac055ea2',
    'OEBPS/own.css': '4b4549ecdde6dc177b56f2af9e2f21b74173a63e5b990f0b7fab077c0b4990a3',
    # the contents page, the package and the zip's first entry and container
    'OEBPS/nav.xhtml': '710da2d36662bc4518a97fe41401e207e521ff71edce2cb77153d1d73a9de994',
    'OEBPS/content.opf': 'b45ba5cf5cca075feb5ad63f414c9db5fa165e328abb79f634efca2fe0f26722',
    'META-INF/container.xml': '53db617ebc44448ce15f91888260f605226920d7812c7369a500f8dd43e926bf',
    'mimetype': 'e468e350d1143eb648f60c7b0bd6031101ec0544a361ca74ecef256ac901f48b',
}


def test_the_hostile_book_is_pinned():
    """Every file of the hostile book, made with HOSTILE_ARGS, is the one its sha256 pins (as the vendored files are),
    and the book holds no other. Each chapter is a trap, and what a trap holds, where it holds it and in what order is
    what it is for (the docstring of hostile_book says what each is, and which engine fires which); an edit to one, a
    harmless one too, fails here instead of one property check for each thing a fixture might lose. An honest edit
    changes its digest: re-run the control run of docs/deps.md ("Updating it") that the trap belongs to, and then
    update the digest here. There are five, each set against the reader as shipped, where no trap fires: the copy
    without the hook, for the script traps (each chapter's file and By address's, opened in a tab of its own); the copy
    without the strip's call, for the referrer traps of chapters 10 and 11, the reports of chapters 20 and 21 (WebKit, a
    board served over https:) and the frames and hints of chapters 22 and 23; the reader at 859e6ee, whose fill wrote
    an HTML chapter's text into the live frame, for chapter 15; the copy with every policy layer gone, for what a
    copy into the frame makes afresh, chapters 16 and 17; and the copies without the strip's loop over names, or with
    .documentElement for the root's getter, for chapters 18 and 19. What a trap does in a browser is those runs', not
    this test's.
    The public board's book is the same text but for the board's path in its addresses (and chapter 4's body, which
    names the board)."""
    named = book_texts(epub_books.hostile_book(**HOSTILE_ARGS))
    assert {name: hashlib.sha256(text.encode()).hexdigest() for name, text in named.items()} == HOSTILE_SHA256
    public = book_texts(epub_books.hostile_book(**{**HOSTILE_ARGS, 'board': ''}))
    assert {name: text.replace('/b/slug', '').replace(' data-board="slug"', ' data-board=""')
            for name, text in named.items()} == public


def test_the_hostile_books_other_site_is_a_parameter():
    """`site` is the host (and port) of every address the hostile book names on another site, all http: but where a
    policy's reports go (a report goes to no http: address): a server of one's own that logs the Referer sees each
    (docs/deps.md, "Updating it"): with another one no file of the book names
    example.com, and the addresses of that site are the only ones beside the board's (the XML namespaces aside). The
    board's is another host than the default `origin` (localhost:8000), so a trap with that address written in is no
    address of the board the book was made for, and fails here."""
    text = '\n'.join(book_texts(epub_books.hostile_book(
        **{**HOSTILE_ARGS, 'origin': 'http://wpaste.test:8123', 'site': 'logger.test:9'})).values())
    assert 'example.com' not in text
    hosts = set(re.findall(r'https?://([^/"\'<>\s)&]+)', text))
    assert hosts - {'wpaste.test:8123', 'logger.test:9', 'www.w3.org', 'www.idpf.org', 'purl.org'} == set()
    assert 'logger.test:9' in hosts
    default = '\n'.join(book_texts(epub_books.hostile_book(**HOSTILE_ARGS)).values())
    assert 'http://example.com/' in default
    assert set(re.findall(r'https://(?!www\.w3\.org)[^&"]+', default)) == {
        f'https://example.com/{prefix}report' for prefix in ('', 'html-', 'framed-', 'framed-html-')}


def served_scripts():
    """Every script wpaste serves, by its URL, found by a walk of its own (pathlib's, not the os.walk of
    epub_books.wpaste_scripts): each .js and .mjs file under static/js/ (the vendored libraries too) and under each
    plugin's static folder."""
    root = pathlib.Path(epub_books.ROOT)
    found = [f'/static/js/{path.relative_to(root / "static" / "js").as_posix()}'
             for path in (root / 'static' / 'js').rglob('*') if path.is_file() and path.suffix in ('.js', '.mjs')]
    for folder in sorted((root / 'plugins').glob('*/static')):
        found += [f'/p/{folder.parent.name}/static/{path.relative_to(folder).as_posix()}'
                  for path in folder.rglob('*') if path.is_file() and path.suffix in ('.js', '.mjs')]
    return found


def test_the_hostile_book_names_every_script_wpaste_serves():
    """The scripts of the hostile book's "wpaste's scripts" chapters, when no list is given (wpaste_scripts), are every
    script wpaste serves, by an independent walk of its tree (a few named ones must be there, so two walks that miss
    the same folder fail too), and those chapters name each of them: classic in both, as a module in the HTML chapter
    (a book can name any of them by its URL; one dropped from the list, or the vendor folders left out of the walk,
    leaves a script that nothing tries)."""
    found = served_scripts()
    assert len(found) == len(set(found))
    assert {'/static/js/scripts.js', '/static/js/theme.js', '/static/js/vendor/purify.min.js',
            '/p/epub/static/reader.js', '/p/epub/static/foliate/vendor/zip.js'} <= set(found)
    assert sorted(epub_books.wpaste_scripts()) == sorted(found)
    files = book_texts(epub_books.hostile_book(**{**HOSTILE_ARGS, 'scripts': None}))
    origin = HOSTILE_ARGS['origin']
    for path in found:
        assert f'<script src="{origin}{path}"></script>' in files['OEBPS/chapter2.xhtml'], path
        assert f'<script src="{origin}{path}"></script>' in files['OEBPS/chapter3.html'], path
        assert f'<script type="module" src="{origin}{path}"></script>' in files['OEBPS/chapter3.html'], path


BOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'epub_books.py')
BOOK_NAMES = ['aes-font.epub', 'arabic.epub', 'broken.epub', 'damaged.epub', 'dark-fixed.epub', 'encrypted.epub',
              'fixed-layout-10.epub', 'fixed-layout.epub',
              'hostile.epub', 'js-control.epub', 'media-fixed.epub', 'media.epub', 'obfuscated-font.epub',
              'plain.epub', 'second.epub', 'slow.epub', 'svg-pages-fixed.epub', 'svg-pages.epub',
              'xml-stylesheet.epub']


def make_books(*args):
    """The command line of the browser check's books, as the docs run it (python3 -I)."""
    return subprocess.run([sys.executable, '-I', BOOKS, *args], capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize('args, why', [
    ([], '0 arguments'),
    (['--help'], '1 argument, '),
    (['{out}', 'http://localhost:8000', '/b/slug/file/abc'], '3 arguments'),         # no BOARD: not the public board
    (['{out}', 'http://localhost:8000', '/b/slug/file/abc', '/b/slug', 'x.test', 'more'], '6 arguments'),
    (['', 'http://localhost:8000', '/b/slug/file/abc', '/b/slug'], 'OUTDIR is empty'),
    (['{out}', 'localhost:8000', '/b/slug/file/abc', '/b/slug'], 'ORIGIN'),
    (['{out}', 'http://localhost:8000/', '/b/slug/file/abc', '/b/slug'], 'ORIGIN'),
    (['{out}', 'http://local"host:8000', '/b/slug/file/abc', '/b/slug'], 'ORIGIN'),    # a quote breaks the book's text
    (['{out}', "http://local\\host:8000", '/b/slug/file/abc', '/b/slug'], 'ORIGIN'),
    (['{out}', 'http://localhost:8000', '/b/slug/file/abc', 'b/slug'], 'BOARD'),
    (['{out}', 'http://localhost:8000', '/b/slug/file/abc', '/b/'], 'BOARD'),
    (['{out}', 'http://localhost:8000', '/b/slug/file/abc', '/b/slug/more'], 'BOARD'),
    # BOARD and JS_URL that agree, and name no board of the server: only BOARD can refuse them
    (['{out}', 'http://localhost:8000', 'b/slug/file/abc', 'b/slug'], 'BOARD'),
    (['{out}', 'http://localhost:8000', '/b/slug/more/file/abc', '/b/slug/more'], 'BOARD'),
    (['{out}', 'http://localhost:8000', '/b/../file/abc', '/b/..'], 'BOARD'),          # a browser drops the dot segment
    (['{out}', 'http://localhost:8000', '/b/%2e%2e/file/abc', '/b/%2e%2e'], 'BOARD'),  # and reaches the public board
    # main and default (in any case) name the public board: /b/main is no board of the server
    (['{out}', 'http://localhost:8000', '/b/main/file/abc', '/b/main'], 'BOARD'),
    (['{out}', 'http://localhost:8000', '/b/Default/file/abc', '/b/Default'], 'BOARD'),
    (['{out}', 'http://localhost:8000', '/b/a"b/file/abc', '/b/a"b'], 'BOARD'),        # a quote breaks the book's text
    (['{out}', 'http://localhost:8000', '/file/abc', '/b/slug'], 'JS_URL'),            # not on that board
    (['{out}', 'http://localhost:8000', '/b/other/file/abc', '/b/slug'], 'JS_URL'),
    (['{out}', 'http://localhost:8000', '/b/slug/file/abc', ''], 'JS_URL'),            # the public board's has no /b/
    (['{out}', 'http://localhost:8000', '/b/slug/file/', '/b/slug'], 'JS_URL'),
    (['{out}', 'http://localhost:8000', '/b/slug/file/abc/more', '/b/slug'], 'JS_URL'),
    (['{out}', 'http://localhost:8000', '/b/slug/text/abc', '/b/slug'], 'JS_URL'),
    (['{out}', 'http://localhost:8000', '/b/slug/file/a"b', '/b/slug'], 'JS_URL'),
    (['{out}', 'http://localhost:8000', '/b/slug/file/abc', '/b/slug', ''], 'SITE'),
    (['{out}', 'http://localhost:8000', '/b/slug/file/abc', '/b/slug', 'x.test/path'], 'SITE'),
    (['{out}', 'http://localhost:8000', '/b/slug/file/abc', '/b/slug', 'x test'], 'SITE'),
    (['{out}', 'http://localhost:8000', '/b/slug/file/abc', '/b/slug', 'x.test:port'], 'SITE'),
])
def test_the_book_command_refuses_a_short_or_inconsistent_command(tmp_path, args, why):
    """The command that makes the browser check's books needs OUTDIR, ORIGIN, JS_URL and BOARD (an empty BOARD is the
    public board, which must be typed), SITE optional: a short command would aim the hostile book at the public
    board's open delete routes or make a js-control naming no post of the board; a BOARD that is no board's path (a dot
    segment, a quote, main or default) aims it at none. Each wrong command prints what is wrong, first (the message
    starts with `epub_books: ` and the reason's own words: the usage line names every argument, so it can't stand for
    the reason), then the usage, makes nothing and exits with 2."""
    out = str(tmp_path / 'books')
    r = make_books(*[out if arg == '{out}' else arg for arg in args])
    assert r.returncode == 2 and r.stdout == '', (r.stdout, r.stderr)
    assert r.stderr.startswith('epub_books: ' + why), r.stderr
    assert 'usage: python3 -I tests/epub_books.py OUTDIR ORIGIN JS_URL BOARD [SITE]' in r.stderr
    assert not os.path.exists(out)


@pytest.mark.parametrize('args, site, note', [
    (['http://localhost:8000', '/b/slug/file/abc', '/b/slug'], 'example.com', False),
    (['http://localhost:8000', '/b/My_slug-2/file/aB3', '/b/My_slug-2'], 'example.com', False),   # a name, as typed
    (['http://localhost:8000', '/file/abc', ''], 'example.com', False),                  # the public board, typed
    (['http://localhost:8000', '/b/slug/file/abc', '/b/slug', 'logger.test:9'], 'logger.test:9', False),
    (['http://localhost:8000', '/b/slug/file/abc', '/b/slug', 'http://logger.test:9/'], 'logger.test:9', True),
])
def test_the_book_command_makes_the_books(tmp_path, args, site, note):
    """A good command writes the eighteen books and names them; the hostile one aims at its board and names its site (a
    scheme and a slash at the end of SITE are dropped, with a line), and the js-control book names the post of the
    board it is told."""
    out = str(tmp_path / 'books')
    r = make_books(out, *args)
    assert r.returncode == 0 and r.stdout.split() == BOOK_NAMES, (r.stdout, r.stderr)
    assert bool(r.stderr) == note and (not note or 'taken as' in r.stderr)
    origin, js_url, board = args[:3]
    with open(os.path.join(out, 'hostile.epub'), 'rb') as f:
        hostile = '\n'.join(book_texts(f.read()).values())
    post_id = js_url.rsplit('/', 1)[1]
    assert f'{origin}{board}/delete/{post_id}' in hostile and f'http://{site}/' in hostile
    assert 'http://http' not in hostile
    with open(os.path.join(out, 'js-control.epub'), 'rb') as f:
        assert f'<script src="{origin}{js_url}"></script>' in '\n'.join(book_texts(f.read()).values())


def test_a_fixed_layout_test_book_has_pages_with_no_background_of_their_own():
    """svg_pages_book(fixed=True)'s XHTML pages (Chapter 2 and Chapter 6) are pre-paginated and set no colour of their
    own, the case in which WebKit showed a filled frame's black text on the dark page (the browser check: docs/deps.md,
    "Updating it", dark theme); Chapter 6 says it can be dark too, and showed white text on that white. Checks the
    fixture only, as text: no `background`, `<style`, `style=`, `bgcolor` or "color" anywhere in either page but that
    one <meta> (a style sheet it links, a `fill=` or a `stroke=` are not looked at, and the word in prose would fail
    it); whether the reader gives the page a white frame in the light scheme is the browser check's."""
    dark_capable = '<meta name="color-scheme" content="light dark"/>'
    files = book_texts(epub_books.svg_pages_book(fixed=True))
    assert '<meta property="rendition:layout">pre-paginated</meta>' in files['OEBPS/content.opf']
    for name in ('OEBPS/chapter2.xhtml', 'OEBPS/chapter6.xhtml'):
        page = files[name].replace(dark_capable, '')
        assert 'viewport' in page and not re.search(r'background|<style|style=|bgcolor|color', page), name
    assert dark_capable in files['OEBPS/chapter6.xhtml'] and dark_capable not in files['OEBPS/chapter2.xhtml']


# The media books as epub_books.media_book makes them, reflowable (False) and fixed-layout (True): the sha256 of each
# text file, and each picture's width and height from its PNG header (a width tells which file a browser took). No
# digest holds a picture's bytes, which another zlib may compress otherwise.
MEDIA_PICTURES = {'OEBPS/plain.png': (10, 10), 'OEBPS/wide.png': (300, 100), 'OEBPS/page.png': (600, 800)}
MEDIA_SHA256 = {
    False: {
        'OEBPS/page1.xhtml': '390499fac52d278a20b952785fee4a77e7b5614d62c968c13e79de4dd3c312da',
        'OEBPS/chapter2.html': '80707328c420f44994e690f2fdb2c240e5faa90bd2f9de421932dee19523c78a',
        'OEBPS/players.xhtml': '7f524ae32744d934bf2100c762959d7436dcb4c58c828f36ae2178f77be10242',
        'OEBPS/portrait.webm': '3d7eec265172998cc187694e5c15a09f588da4e5bff2a25734292745a3ba6364',
        'OEBPS/nav.xhtml': '771481c0850526fb717b14f33e1a3dde0055c42cc3f0aa123308312879f17235',
        'OEBPS/content.opf': '98ebc55dd63fcf4d1478d2e35298a96401d09cdbf740e181da87308387638c09',
        'META-INF/container.xml': '53db617ebc44448ce15f91888260f605226920d7812c7369a500f8dd43e926bf',
        'mimetype': 'e468e350d1143eb648f60c7b0bd6031101ec0544a361ca74ecef256ac901f48b',
    },
    True: {
        'OEBPS/page1.xhtml': '1e41232095ec0e32ecdd657c8ae131be278ff1c160f695eb7adcfe83fdbceb39',
        'OEBPS/page3.svg': '47643876bcb34c013392c602403217001761b7d52e7806330e34533b8d4f3191',
        'OEBPS/nav.xhtml': '771481c0850526fb717b14f33e1a3dde0055c42cc3f0aa123308312879f17235',
        'OEBPS/content.opf': '4d83e5203b5c14bd00564ac958131d1d416da3bb7d1f3ffc72075d3ce96d3998',
        'META-INF/container.xml': '53db617ebc44448ce15f91888260f605226920d7812c7369a500f8dd43e926bf',
        'mimetype': 'e468e350d1143eb648f60c7b0bd6031101ec0544a361ca74ecef256ac901f48b',
    },
}


@pytest.mark.parametrize('fixed', [False, True])
def test_the_media_test_books_are_pinned(fixed):
    """Every text file of each media book is the one its sha256 pins, and the reflowable book's video too, each picture
    has its size, and the book holds no other file but the sound. How a chapter names each picture, sound and video is
    what the books are for (media_book's docstring), so an edit to a file fails here. An honest edit changes its
    digest: re-run the media books' browser
    check of docs/deps.md ("Updating it"), and then update the digest here. What shows and plays, and that every page
    is reached, is that check's, not this test's."""
    with zipfile.ZipFile(io.BytesIO(epub_books.media_book(fixed=fixed))) as z:
        files = {name: z.read(name) for name in z.namelist()}
    del files['OEBPS/tone.wav']
    pictures = {name: struct.unpack('>II', files.pop(name)[16:24]) for name in list(files) if name.endswith('.png')}
    assert pictures == {**MEDIA_PICTURES, **({} if fixed else {'OEBPS/tall.png': (200, 600)})}
    assert {name: hashlib.sha256(data).hexdigest() for name, data in files.items()} == MEDIA_SHA256[fixed]


def test_the_damaged_test_book_has_damaged_files():
    """damaged_book's second chapter's picture and style sheet, and its third chapter, are the files the zip can't give,
    its first and fourth chapters are not in the zip, its fifth has no <body>, and every other file can be read; the
    manifest names the six, all in the reading order: what the browser check opens (docs/deps.md, "Updating it")."""
    unreadable = []
    with zipfile.ZipFile(io.BytesIO(epub_books.damaged_book())) as z:
        chapter = z.read('OEBPS/chapter2.xhtml').decode()
        bodiless = z.read('OEBPS/chapter5.xhtml').decode()
        opf = z.read('OEBPS/content.opf').decode()
        held = z.namelist()
        for name in held:
            try:
                z.read(name)
            except zlib.error:
                unreadable.append(name)
    assert sorted(unreadable) == ['OEBPS/bad.css', 'OEBPS/bad.png', 'OEBPS/chapter3.xhtml']
    assert '<img src="bad.png"' in chapter and '<link rel="stylesheet" href="bad.css"/>' in chapter
    named = set(re.findall(r'<item [^>]*href="(bad\.\w+|chapter\d\.xhtml)"', opf))
    assert named == {'bad.png', 'bad.css', *(f'chapter{n}.xhtml' for n in range(1, 7))}
    assert sorted(n for n in held if 'chapter' in n) == [f'OEBPS/chapter{n}.xhtml' for n in (2, 3, 5, 6)]
    assert re.findall(r'<itemref idref="(\w+)"', opf) == ['c1', 'c2', 'c3', 'c4', 'c5', 'c6']
    assert '<body' not in bodiless and '</head>\n<h1>Chapter 5</h1>' in bodiless


def test_the_plain_books_third_chapter_takes_the_focus():
    """Every numbered paragraph of plain_book's third chapter has a tabindex, which the reader takes out: the control of
    the browser check's taps among them (docs/deps.md, "Updating it"). The first chapter, with its links, has none."""
    files = book_texts(epub_books.plain_book())
    assert files['OEBPS/chapter3.xhtml'].count('<p tabindex="0">') == 40
    assert 'tabindex' not in files['OEBPS/chapter1.xhtml']


def test_the_slow_test_book_has_a_slow_second_chapter():
    """slow_book's second chapter holds 600 pictures, each a file of its own that the manifest names, so that the reader
    reads each from the zip before the chapter shows, between two chapters of text: what the browser check's touches
    meet while it loads (one picture used 600 times would be read once, and load at once)."""
    files = zipfile.ZipFile(io.BytesIO(epub_books.slow_book()))
    pictures = re.findall(r'<img src="([^"]+)"', files.read('OEBPS/chapter2.xhtml').decode())
    assert len(pictures) == len(set(pictures)) == 600 and set(f'OEBPS/{p}' for p in pictures) <= set(files.namelist())
    opf = files.read('OEBPS/content.opf').decode()
    assert set(re.findall(r'<item [^>]*href="(\d+\.png)"', opf)) == set(pictures)     # else no file of the book's
    assert re.findall(r'<itemref idref="(\w+)"', opf) == ['c1', 'c2', 'c3']
    assert all(files.read(f'OEBPS/chapter{n}.xhtml').count(b'<p>') == 30 for n in (1, 3))


def test_the_paginator_does_what_the_reader_rests_on():
    """Lines of foliate-js's paginator that reader.js's touches, loads and places rest on, so that an update which
    changes one fails here and sends its writer to docs/deps.md ("Updating it"): the chapter's touches are heard on its
    document (a player's touch stops below it), each touch's end queues a snap for the next frame (the reader replaces
    `snap`), what a tap or click focused is scrolled back to a frame later (goSoon's wait, for a link), a chapter is
    loaded by its section's `load` (which the reader wraps), the range a turn within a chapter
    reports is the one the paginator holds to go back to (the reader moves it to its end), a range with no box is not
    scrolled to, and a range collapsed in an element is read as the child at its offset, when that is an element
    (each player gets a text first)."""
    lines = code_lines(foliate_source('paginator.js'))
    for line in ("doc.addEventListener('touchstart', this.#onTouchStart.bind(this), opts)",
                 "doc.addEventListener('touchmove', this.#onTouchMove.bind(this), opts)",
                 "doc.addEventListener('touchend', this.#onTouchEnd.bind(this))",
                 'this.snap(this.#touchState.vx, this.#touchState.vy)',
                 "doc.addEventListener('focusin', e => this.scrolled ? null :",
                 'requestAnimationFrame(() => this.#scrollToAnchor(e.target)))',
                 'await this.#display(Promise.resolve(this.sections[index].load())',
                 'this.#anchor = range',
                 'const detail = { reason, range, index }',
                 'if (!rect) return',
                 'const node = endContainer.childNodes[endOffset]',
                 'if (node?.nodeType === 1) return node'):
        assert lines.count(line) == 1, line
    at = lines.index('this.snap(this.#touchState.vx, this.#touchState.vy)')
    assert 'requestAnimationFrame(() => {' in lines[at - 3:at]
