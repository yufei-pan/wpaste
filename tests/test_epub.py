'''The epub plugin: Open for a file post that is an EPUB by its first entry, or a zip named .epub, and the reader page
it answers with. The tests load copies of the shipped preview, pdf and epub plugins into a plugin folder of their own
(plugin_dir). What the reader does in a browser (paging, the place, the theme, a hostile book) is checked by hand in
Chromium and WebKit; no test here runs its script.'''
import hashlib
import io
import os
import re
import secrets
import struct
import zipfile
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
# The vendored files as copied from foliate-js 78914ae (docs/deps.md), but four: epub.js differs by one line
# (LINK_LINE), paginator.js and fixed-layout.js by one line each (FILL_LINES), and vendor/zip.js.LICENSE is the npm
# package @zip.js/zip.js 2.8.22's (foliate-js ships no licence for its bundle). An update changes them here, in the
# same commit.
FOLIATE_SHA256 = {
    'LICENSE': 'b621ffc351fe263bc9b09dd0bc1c9332fda9c462a3904c1e4f0b4d3236b9c28c',
    'epub.js': '9f52f9cc64e850be83a265b21e5389cb41bc5ec1cbdaeb5cb0a616164f6e113c',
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


# The one line of epub.js that differs from foliate-js 78914ae: its Loader no longer reads a link (<a>, an SVG link by
# xlink:href) as naming a file of the book, so it leaves the link's own address in the chapter (upstream it makes the
# target a blob: URL and puts that in its place); pictures by xlink:href (<image>, <use>) still become blob: URLs.
LINK_LINE = "            for (const el of doc.querySelectorAll('[*|href]:not([href]):not(a)'))"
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
    paginator.js and fixed-layout.js, whose changed lines are here (LINK_LINE, FILL_LINES: an update that recomputes the
    digests and forgets a line fails; no other line of epub.js names `[*|href]`), and vendor/zip.js.LICENSE, the npm
    package's. Every module a shipped file names in its code (code_lines: not in a comment) is shipped, by name: each
    static import and export-from (a browser would fail the whole reader on one it can't load), and each import() but
    those an EPUB never reaches (CBZ, FB2, MOBI, PDF)
    and search and text-to-speech, which the reader never calls. That nothing else is reached is the pinned digests'
    and the browser check's (docs/deps.md, "Updating it")."""
    shipped_files = {os.path.relpath(os.path.join(d, f), FOLIATE) for d, _, fs in os.walk(FOLIATE) for f in fs}
    assert shipped_files == set(FOLIATE_SHA256)
    for name, digest in FOLIATE_SHA256.items():
        with open(os.path.join(FOLIATE, name), 'rb') as f:
            assert hashlib.sha256(f.read()).hexdigest() == digest, name
    epub = code_lines(foliate_source('epub.js'))
    assert epub.count(LINK_LINE.strip()) == 1 and '\n'.join(epub).count('[*|href]') == 1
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
    """reader.js writes a policy into each file of a book (onBookFile) on foliate-js's `data` event, and opens no
    book when the event's target is missing. That rests on epub.js: the book's `transformTarget` is its Loader's
    eventTarget, and createURL, where every file of the book becomes a blob: URL but a media overlay's audio (the
    only other blob: URL foliate-js makes, which the reader never plays: view.startMediaOverlay), dispatches `data`
    and makes the blob of what the event's detail holds after it, data and type awaited, and nothing else of it touches
    the detail. Read as code (code_lines: no comment). An update that changes any of it fails here (docs/deps.md,
    "Updating it")."""
    epub = foliate_source('epub.js')
    lines = code_lines(epub)
    assert lines.count('this.transformTarget = this.#loader.eventTarget') == 1
    create = re.search(r'\n    async createURL\(href, data, type, parent\) \{\n(.*?)\n    \}\n', epub, re.S).group(1)
    statements = code_lines(create)
    order = ['const detail = { data, type }', "const event = new CustomEvent('data', { detail })",
             'this.eventTarget.dispatchEvent(event)', 'const newData = await event.detail.data',
             'const newType = await event.detail.type',
             'const url = URL.createObjectURL(new Blob([newData], { type: newType }))']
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
    assert 'startMediaOverlay' not in reader and 'mediaOverlay' not in reader


def js_list(lines, start, end):
    """The string items of a list in reader.js written one per line, from the line `start` to the line `end` (as
    code_lines gives them), as JavaScript reads them (each item quoted, a backslash escaped by another); a line that is
    no string, as the list writes it, is given as it is."""
    block = lines[lines.index(start) + 1:lines.index(end)]
    items = []
    for line in block:
        quoted = re.fullmatch(r"""(["'])(.*)\1,""", line)
        items.append(quoted.group(2).replace('\\\\', '\\') if quoted else line)
    return items


# Types the reader may not keep (INERT): a browser shows each as a document (a page, an XML tree, a PDF, a script's
# text), may sniff one (no type), or downloads it (a chapter of it would leave the reader waiting).
NOT_KEPT = ['text/html', 'application/xhtml+xml', 'image/svg+xml', 'application/xml', 'text/xml',
            'application/xslt+xml', 'text/xsl', 'application/pdf', 'text/javascript', 'application/javascript',
            'application/ecmascript', 'multipart/x-mixed-replace', 'application/x-dtbook+xml', 'application/rss+xml',
            'application/atom+xml', 'application/mathml+xml', 'text/x-oeb1-document', 'application/octet-stream',
            'application/json', '']
# Any type ending +xml is XML to a browser, which may show it as a document, whatever comes before.
XML_SUFFIXED = ['image/x+xml', 'image/svg+xml', 'audio/x+xml', 'video/x+xml', 'font/x+xml', 'text/plain+xml',
                'application/x-font-x+xml', 'text/css+xml']


# reader.js's part of the book's security boundary, as written (code_lines: no comment): the statements the hook rests
# on, the lines that attach it, its two functions whole, and the types a file keeps. An edit to any of it fails here,
# whatever it changes, and sends its writer to the browser check (docs/deps.md, "Updating it").
BOUNDARY_LINES = [
    "const XHTML_NS = 'http://www.w3.org/1999/xhtml';",
    "const XML_ROOTS = { 'application/xhtml+xml': [XHTML_NS, 'html'], 'image/svg+xml': "
    "['http://www.w3.org/2000/svg', 'svg'] };",
    r"const FONT_TYPES = ['font/[a-z0-9.-]+', "
    r"'application/(?:font-woff2?|font-sfnt|vnd\\.ms-opentype|x-font-[a-z0-9-]+)'];",
    "const anyOf = types => new RegExp(`^(?:${types.join('|')})$`);",
    "const FALLBACK = 'text/plain;charset=utf-8';",
]
INERT_ITEMS = ['image/[a-z0-9.-]+', 'audio/[a-z0-9.-]+', 'video/[a-z0-9.-]+', '...FONT_TYPES,', 'text/css', 'text/plain']
# Right after the book is opened, before any file of it becomes a blob: URL (the first chapter loads later).
HOOK_ATTACHED = [
    'await view.open(book);',
    "if (!view.book.transformTarget) throw new Error('foliate-js gives no book.transformTarget');",
    "view.book.transformTarget.addEventListener('data', onBookFile);",
]
ON_BOOK_FILE = [
    'function onBookFile({ detail }) {',
    'const { data, type } = detail;',
    "const essence = String(type ?? '').split(';')[0].trim().toLowerCase();",
    "if (essence !== 'text/html' && !XML_ROOTS[essence]) {",
    'if (!INERT.test(essence)) detail.type = FALLBACK;',
    'return;',
    '}',
    'const file = Promise.resolve(data).then(given => withPolicy(given, essence, detail.name));',
    'detail.data = file.then(([made]) => made);',
    'detail.type = file.then(([, made]) => made, () => type);',
    '}',
]
WITH_POLICY = [
    'async function withPolicy(data, essence, name) {',
    "const text = data instanceof Blob ? await data.text() : String(data ?? '');",
    'const root = XML_ROOTS[essence];',
    'if (root) {',
    'const doc = new DOMParser().parseFromString(text, essence);',
    'let top = doc.documentElement;',
    "if (!doc.querySelector('parsererror') && top?.namespaceURI === root[0] && top.localName === root[1]) {",
    # an SVG page of a reflowable book goes inside an XHTML page, as XHTML
    "if (top.localName === 'svg' && !view.isFixedLayout "
    "&& view.book.sections.some(section => section.id === name)) {",
    'const svg = top;',
    "top = doc.createElementNS(XHTML_NS, 'html');",
    'doc.replaceChild(top, svg);',
    "top.appendChild(doc.createElementNS(XHTML_NS, 'body')).appendChild(svg);",
    "essence = 'application/xhtml+xml';",
    '}',
    # the policy, first in the root
    'const first = top.firstElementChild;',
    "const head = first?.namespaceURI === XHTML_NS && first.localName === 'head' ? first",
    ": top.insertBefore(doc.createElementNS(XHTML_NS, 'head'), top.firstChild);",
    "const meta = head.insertBefore(doc.createElementNS(XHTML_NS, 'meta'), head.firstChild);",
    "meta.setAttribute('http-equiv', 'Content-Security-Policy');",
    "meta.setAttribute('content', BOOK_POLICY);",
    # the style sheet an xml-stylesheet instruction names, after it; nothing before the root is written back
    'let at = meta;',
    'for (const node of doc.childNodes) {',
    'if (node === top) break;',
    'const sheet = styleSheetOf(node);',
    'if (!sheet) continue;',
    "const link = doc.createElementNS(XHTML_NS, 'link');",
    "link.setAttribute('rel', 'stylesheet');",
    "link.setAttribute('href', sheet.href);",
    "if (sheet.media) link.setAttribute('media', sheet.media);",
    'at = head.insertBefore(link, at.nextSibling);',
    '}',
    'return [new XMLSerializer().serializeToString(top), essence];',
    '}',
    "if (essence === 'image/svg+xml') return [data, FALLBACK];",
    '}',
    # HTML: the policy before its text
    'return [`<!DOCTYPE html><meta http-equiv="Content-Security-Policy" content="${BOOK_POLICY}">${text}`,',
    "'text/html;charset=utf-8'];",
    '}',
]


# The frame a chapter shows in (reader.js, fillFrame): its own blank document, opened, whose parser meets the book's
# policy and no-referrer before anything of the chapter; the chapter put in after it (XML adopted as parsed, HTML
# written, a picture, sound or video in its element, anything else as text), and the document closed whatever happens
# (closing fires the load foliate-js waits for).
FILL_FRAME = [
    'async function fillFrame(frame, url) {',
    'let response = null;',
    "try { response = await fetch(url); } catch (e) { console.warn('wpaste epub: a chapter could not be read', e); }",
    "const essence = String(response?.headers.get('Content-Type') ?? '').split(';')[0].trim().toLowerCase();",
    "const media = !XML_ROOTS[essence] && { image: 'img', audio: 'audio', video: 'video' }[essence.split('/')[0]];",
    "const text = response && !media ? await response.text().catch(() => '') : '';",
    'const doc = frame.contentDocument;',
    'if (!doc) return;',
    'doc.open();',
    'doc.write(`<!DOCTYPE html><meta http-equiv="Content-Security-Policy" content="${BOOK_POLICY}">`',
    "+ '<meta name=\"referrer\" content=\"no-referrer\">');",
    'try {',
    "if (essence === 'text/html') doc.write(text);",
    'else if (XML_ROOTS[essence]) {',
    'const root = new DOMParser().parseFromString(text, essence).documentElement;',
    'doc.replaceChild(doc.adoptNode(root), doc.documentElement);',
    '} else if (response) {',
    "const root = doc.createElement('html');",
    "const body = doc.createElement('body');",
    "root.append(doc.createElement('head'), body);",
    'if (media) {',
    'const el = body.appendChild(doc.createElement(media));',
    'el.src = url;',
    "if (media !== 'img') el.controls = true;",
    '} else {',
    "const pre = body.appendChild(doc.createElement('pre'));",
    "pre.style.cssText = 'white-space: pre-wrap; overflow-wrap: break-word';",
    'pre.textContent = text;',
    '}',
    'doc.replaceChild(root, doc.documentElement);',
    '}',
    '} finally {',
    'doc.close();',
    '}',
    '}',
]

# The first statements of onLoad (reader.js), once a chapter has loaded: the book's own referrer policy undone (its
# referrerpolicy attributes dropped, a no-referrer <meta> put in after its own), since a chapter's document has the
# page's address, which a link opened in a new tab would otherwise tell its site.
REFERRER_UNDONE = [
    'function onLoad({ detail: { doc, index } }) {',
    "for (const el of doc.querySelectorAll('[referrerpolicy]')) el.removeAttribute('referrerpolicy');",
    "const noReferrer = Object.assign(doc.createElement('meta'), { name: 'referrer', content: 'no-referrer' });",
    '(doc.head ?? doc.documentElement).append(noReferrer);',
]


def top_level_function(script, name):
    """The function `name` of a script, from its header to the brace that closes it (the first in column 0)."""
    return re.search(r'^(?:async )?function ' + name + r'\b.*?^}$', script, re.M | re.S).group(0)


def test_the_book_policy_is_pinned(shipped, client):
    """The book's own policy, which each file of a book carries (BOOK_POLICY in reader.js, read out of it as text): no
    script and no request but to the book's own files (no 'self': the board), each directive once, in any order. The
    rest of the boundary exactly as written (BOUNDARY_LINES, HOOK_ATTACHED, ON_BOOK_FILE, WITH_POLICY, INERT_ITEMS),
    no other line naming the hook, its function or foliate-js's `transformTarget`; and why INERT's items are those (by
    `anyOf`, anchored): no document type, nothing ending +xml, text/plain in, and FALLBACK one of them. The rest of
    reader.js is the browser check's (docs/deps.md, "Updating it")."""
    script = client.get('/p/epub/static/reader.js').get_data(as_text=True)
    lines = code_lines(script)
    policy = js_list(lines, 'const BOOK_POLICY = [', "].join('; ');")
    names = [part.split()[0] for part in policy]
    assert len(names) == len(set(names))
    assert directives('; '.join(policy)) == {
        'default-src': ["'none'"], 'style-src': ['blob:', 'data:', "'unsafe-inline'"], 'img-src': ['blob:', 'data:'],
        'font-src': ['blob:', 'data:'], 'media-src': ['blob:', 'data:'], 'frame-src': ['blob:'],
        'form-action': ["'none'"], 'base-uri': ["'none'"]}
    for line in BOUNDARY_LINES:
        assert lines.count(line) == 1, line
    assert lines.count(HOOK_ATTACHED[0]) == 1
    at = lines.index(HOOK_ATTACHED[0])
    assert lines[at:at + len(HOOK_ATTACHED)] == HOOK_ATTACHED
    assert code_lines(top_level_function(script, 'onBookFile')) == ON_BOOK_FILE
    assert code_lines(top_level_function(script, 'withPolicy')) == WITH_POLICY
    assert [line for line in lines if 'onBookFile' in line] == [ON_BOOK_FILE[0], HOOK_ATTACHED[2]]
    assert [line for line in lines if 'withPolicy' in line] == [WITH_POLICY[0], ON_BOOK_FILE[7]]
    assert [line for line in lines if 'transformTarget' in line] == HOOK_ATTACHED[1:]
    assert js_list(lines, 'const INERT = anyOf([', ']);') == INERT_ITEMS
    font_types = [item.replace('\\\\', '\\') for item in re.findall(r"'([^']*)'", BOUNDARY_LINES[2])]
    inert = re.compile('^(?:' + '|'.join([item for item in INERT_ITEMS if item != '...FONT_TYPES,'] + font_types)
                       + ')$')
    assert all(inert.match(t) for t in ('text/plain', 'text/css', 'image/png', 'font/woff2', 'application/font-woff'))
    assert not [t for t in NOT_KEPT + XML_SUFFIXED if inert.match(t)]
    assert inert.match(re.fullmatch(r"const FALLBACK = '([^';]*)(?:;[^']*)?';", BOUNDARY_LINES[4]).group(1))


def test_the_frame_fill_is_pinned(shipped, client):
    """Each chapter's frame is filled by fillFrame (reader.js), part of the book's security boundary: in every chapter's
    frame the parser meets BOOK_POLICY and no-referrer before anything of the chapter (a policy put in by script
    doesn't hold: Chromium and WebKit let a style sheet named after it load), and once the chapter has loaded its own
    referrer policy is undone (REFERRER_UNDONE: the chapter's document has the page's address, where a blob: document
    sent no referrer). Pinned exactly as written (code_lines: no comment), and no other line names fillFrame but the
    one that hands it to foliate-js, so an edit fails here and sends its writer to the browser check (docs/deps.md,
    "Updating it")."""
    script = client.get('/p/epub/static/reader.js').get_data(as_text=True)
    lines = code_lines(script)
    assert code_lines(top_level_function(script, 'fillFrame')) == FILL_FRAME
    assert [line for line in lines if 'fillFrame' in line] == [FILL_FRAME[0], 'globalThis.wpasteFillFrame = fillFrame;']
    assert code_lines(top_level_function(script, 'onLoad'))[:len(REFERRER_UNDONE)] == REFERRER_UNDONE
    assert [line for line in lines if re.search(r"""referrerpolicy|['"]referrer['"]""", line)] == [
        line for line in FILL_FRAME + REFERRER_UNDONE if re.search(r"""referrerpolicy|['"]referrer['"]""", line)]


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


# A line of code that sets a frame's address: its src or srcdoc, by property or attribute, or its location.
SETS_AN_ADDRESS = re.compile(r"""\.(?:src|srcdoc)\s*=(?!=)|setAttribute\(\s*['"](?:src|srcdoc)['"]|"""
                             r'\blocation\s*=(?!=)|\blocation\.(?:href\s*=(?!=)|assign\(|replace\()')


def test_no_frame_is_sent_to_a_blob_address():
    """Firefox for iPhone makes a frame's move to a blob: address a download, so no chapter's frame moves at all: no
    line of the shipped foliate-js sets an address (SETS_AN_ADDRESS: upstream's renderers set each chapter's frame's
    src to the chapter's blob: URL), and each renderer hands the frame and that address to the reader by its one
    pinned line (FILL_LINES), the only line of foliate-js naming wpasteFillFrame; reader.js gives it fillFrame, once.
    Read as code (code_lines: no comment). What the frame then shows is the browser check's (docs/deps.md, "Updating
    it")."""
    for name in FOLIATE_SHA256:
        if not name.endswith('.js'):
            continue
        lines = code_lines(foliate_source(name))
        assert not [line for line in lines if SETS_AN_ADDRESS.search(line)], name
        assert [line for line in lines if 'wpasteFillFrame' in line] == (
            [FILL_LINES[name].strip()] if name in FILL_LINES else []), name
    reader = code_lines(foliate_source(os.path.join('..', 'reader.js')))
    assert [line for line in reader if 'wpasteFillFrame' in line] == ['globalThis.wpasteFillFrame = fillFrame;']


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
    and blob: (a chapter's file read back to fill its frame); frames only blob: (a file framed in a chapter); no
    form posts, no <object>, no <base>, no framing by other sites; no source names another host. And a value the door
    can send (not a 500)."""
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
    assert d['frame-ancestors'] == ["'self'"] and d['frame-src'] == ['blob:']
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


def test_the_reader_page_holds_what_its_script_takes(shipped, client):
    """Every element reader.js takes by its id is on the page, and the page keeps its shape: the doctype (standards
    mode), the phone's viewport, the board's style sheet (the palette), the body's class (the reader's layout), and
    its two lines for a book that can't be shown, hidden until the script shows one."""
    m = file_post(client, plain_book(), 'book.epub')
    _, page = reader(client, f'/p/preview/{m["id"]}')
    taken = set(re.findall(r"getElementById\('([^']+)'\)", client.get('/p/epub/static/reader.js').get_data(as_text=True)))
    assert taken == {'book', 'place', 'prev', 'next', 'error', 'encrypted'}
    for element in taken:
        assert len(re.findall(f' id="{element}"', page)) == 1, element
    assert page.startswith('<!DOCTYPE html>\n')
    assert '<meta name="viewport" content="width=device-width, initial-scale=1.0">' in page
    assert '<link rel="stylesheet" href="/static/css/style.css">' in page
    assert re.search(r'<body class="reader" data-', page)
    assert re.findall(r'<p class="reader-error" id="([a-z]+)" hidden>', page) == ['error', 'encrypted']


def test_the_book_is_served_as_the_board_serves_it(shipped, client):
    """The reader fetches the book from the post's own file URL: the bytes as stored, in the sandbox, as /file gives
    any file."""
    book = plain_book()
    m = file_post(client, book, 'book.epub')
    r = client.get(f'/file/{m["id"]}')
    assert r.status_code == 200 and r.data == book and r.headers['Content-Security-Policy'] == 'sandbox'
    assert zipfile.ZipFile(io.BytesIO(r.data)).namelist()[0] == 'mimetype'


@pytest.mark.parametrize('book', ['plain_book', 'hostile_book', 'js_control_book', 'fixed_layout_book', 'broken_book',
                                  'obfuscated_font_book', 'encrypted_book', 'aes_font_book', 'svg_pages_book',
                                  'xml_stylesheet_book'])
def test_every_test_book_gets_open(shipped, client, book):
    """The books of the browser checks (tests/epub_books.py) are EPUBs by their bytes, the broken one too (its first
    bytes are right; the reader then shows its error line)."""
    assert file_post(client, getattr(epub_books, book)(), 'book.bin')['buttons'] == OPEN


def test_reader_script_keeps_its_rules(shipped, client):
    """A few lines of the reader's script, as text (no test runs it: its test is the browser check by hand, docs/deps.md,
    "Updating it"): the two lines that touch storage each start with a `try`; the one window.open names only web
    and mail addresses and opens with no opener and no referrer, and external-link is handled by a function whose
    first statement cancels foliate-js's own open; and no line uses innerHTML, outerHTML, insertAdjacentHTML,
    document.write, eval or new Function, but the two writes of fillFrame into a chapter's own frame (FILL_FRAME: the
    book's policy first, then an HTML chapter's text), never into the reader's page."""
    lines = code_lines(client.get('/p/epub/static/reader.js').get_data(as_text=True))
    storage = [line for line in lines if 'localStorage' in line]
    assert len(storage) == 2 and all(line.startswith('try { ') for line in storage)
    opened = [line for line in lines
              if 'window.open(' in line or '.open(' in line and 'view.open' not in line and line != 'doc.open();']
    assert opened == ["if (['http:', 'https:', 'mailto:'].includes(url.protocol)) "
                      "window.open(url.href, '_blank', 'noopener,noreferrer');"]
    assert "view.addEventListener('external-link', onExternalLink);" in lines
    assert lines[lines.index('function onExternalLink(e) {') + 1] == 'e.preventDefault();'
    assert not [line for line in lines if re.search(r'innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|'
                                                     r'new Function', line)]
    assert [line for line in lines if re.search(r'\.write(?:ln)?\(', line)] == [
        line for line in FILL_FRAME if '.write(' in line]
    assert lines.count('doc.open();') == 1
