'''EPUB books for the epub plugin's tests and its browser checks, made here from text, so no binary is checked in.

    make_epub(files, ...)   a zip laid out as an EPUB (or, by its options, one that only looks like one)
    plain_book(...)         a small valid EPUB 3: three chapters of numbered paragraphs, a style sheet and a picture
    hostile_book(origin)    a book that tries everything a page can try: scripts (inline, from the book, from data:,
                            from the board's own URLs), handlers, a form posting to delete_all behind a button that
                            says "Next page", a javascript: link, things loaded from another site, a <base>, a looser
                            policy of its own; each script would leave a mark (top.wpHostile) and say HOSTILE
    fixed_layout_book()     a pre-paginated book (rendition:layout), three coloured pages
    broken_book()           the right first bytes, then a zip cut short (no central directory)
    obfuscated_font_book()  a plain book whose font is obfuscated by the IDPF algorithm (META-INF/encryption.xml):
                            reading it needs a SHA-1 from Web Crypto, which only a secure context has

Run as a script to write the books into a folder for a browser check (python3 -I, so nothing is imported from beside
the script); ORIGIN is the board's address as the browser reaches it, and JS_URL a post of the board sent as a .js
file (the hostile book names both):

    python3 -I tests/epub_books.py OUTDIR [ORIGIN [JS_URL]]
'''
import io
import os
import sys
import zipfile
from xml.sax.saxutils import escape

MIMETYPE = b'application/epub+zip'
# The extra fields Info-ZIP's `zip` (3.0) writes on an entry without -X, 28 bytes: a timestamp (UT: 0x5455, 9 bytes of
# data) and the owner (ux: 0x7875, version 1, a 4-byte uid and gid).
INFO_ZIP_EXTRA = (b'UT\x09\x00\x03' + b'\x00\x00\x5a\x69' * 2 + b'ux\x0b\x00\x01\x04' + b'\x00\x00\x00\x00' +
                  b'\x04' + b'\x00\x00\x00\x00')


CONTAINER = '''<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
'''


def make_epub(files, mimetype_first=True, mimetype_stored=True, mimetype_extra=b''):
    '''A zip with the entry `mimetype` (application/epub+zip), then `files` ({name: text or bytes}, deflated). By the
    OCF rule `mimetype` comes first, stored, with no extra field; the options make a book that breaks the rule (as
    some do: Info-ZIP's `zip` without -X gives the entry an extra field, INFO_ZIP_EXTRA).'''
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        def mimetype():
            info = zipfile.ZipInfo('mimetype')
            info.extra = mimetype_extra
            z.writestr(info, MIMETYPE, compress_type=zipfile.ZIP_STORED if mimetype_stored else zipfile.ZIP_DEFLATED)
        if mimetype_first:
            mimetype()
        for name, data in files.items():
            z.writestr(name, data)
        if not mimetype_first:
            mimetype()
    return buf.getvalue()


def package(title, manifest, spine, ident, layout=None):
    '''content.opf: `manifest` is [(id, href, media type, properties or None)], `spine` the ids in reading order.'''
    items = '\n    '.join(
        f'<item id="{i}" href="{h}" media-type="{t}"' + (f' properties="{p}"' if p else '') + '/>'
        for i, h, t, p in manifest)
    refs = '\n    '.join(f'<itemref idref="{i}"/>' for i in spine)
    meta = f'\n    <meta property="rendition:layout">{layout}</meta>' if layout else ''
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid" xml:lang="en">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">{ident}</dc:identifier>
    <dc:title>{escape(title)}</dc:title>
    <dc:language>en</dc:language>
    <meta property="dcterms:modified">2026-12-08T00:00:00Z</meta>{meta}
  </metadata>
  <manifest>
    {items}
  </manifest>
  <spine>
    {refs}
  </spine>
</package>
'''


def xhtml(title, body, head=''):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en" lang="en">
<head><title>{escape(title)}</title>{head}</head>
<body>
{body}
</body>
</html>
'''


def nav(chapters):
    links = ''.join(f'<li><a href="{href}">{escape(label)}</a></li>' for href, label in chapters)
    return xhtml('Contents', f'<nav epub:type="toc" id="toc"><h1>Contents</h1><ol>{links}</ol></nav>')


PICTURE = '''<svg xmlns="http://www.w3.org/2000/svg" width="120" height="60" viewBox="0 0 120 60">
<rect width="120" height="60" rx="8" fill="#3457d5"/><text x="60" y="38" font-size="20" text-anchor="middle"
fill="#fff">picture</text></svg>
'''

STYLE = '''h1 { text-align: center; }
p.lead { font-style: italic; }
'''


def plain_book(title='A plain book', chapters=3, paragraphs=40, ident='urn:uuid:5f0d2c8e-0000-4000-8000-000000000001'):
    '''A small valid EPUB 3: a contents page, `chapters` chapters of `paragraphs` numbered paragraphs each (several
    pages each on a phone), a style sheet and an SVG picture in the first chapter.'''
    files = {'META-INF/container.xml': CONTAINER, 'OEBPS/style.css': STYLE, 'OEBPS/picture.svg': PICTURE}
    manifest = [('nav', 'nav.xhtml', 'application/xhtml+xml', 'nav'), ('css', 'style.css', 'text/css', None),
                ('pic', 'picture.svg', 'image/svg+xml', None)]
    spine, toc = [], []
    for n in range(1, chapters + 1):
        href = f'chapter{n}.xhtml'
        paras = '\n'.join(f'<p>Chapter {n}, paragraph {k}. ' + 'The quick brown fox jumps over the lazy dog. ' * 6 +
                          '</p>' for k in range(1, paragraphs + 1))
        picture = '<p><img src="picture.svg" alt="a picture"/></p>' if n == 1 else ''
        files[f'OEBPS/{href}'] = xhtml(f'Chapter {n}', f'<h1>Chapter {n}</h1>\n<p class="lead">{escape(title)}</p>\n'
                                       f'{picture}\n{paras}', '<link rel="stylesheet" href="style.css"/>')
        manifest.append((f'c{n}', href, 'application/xhtml+xml', None))
        spine.append(f'c{n}')
        toc.append((href, f'Chapter {n}'))
    files['OEBPS/nav.xhtml'] = nav(toc)
    files['OEBPS/content.opf'] = package(title, manifest, spine, ident)
    return make_epub(files)


HOSTILE_JS = "(top.wpHostile = top.wpHostile || []).push('blob-script'); console.log('HOSTILE blob-script');\n"


def hostile_book(origin='http://localhost:8000', js_url='/file/none', ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000bd'):
    """Chapter 1 tries every way a page runs script, posts, or reaches another site; chapter 2 loads wpaste's own
    board script (allowed by 'self', the one script a book can name that runs) into a page that looks like a board,
    with a "Delete all" disguised as the next page; chapter 3 sends its own frame to another site (a meta refresh)."""
    mark = "(top.wpHostile = top.wpHostile || []).push('{0}'); console.log('HOSTILE {0}')"
    head = (f'<meta http-equiv="Content-Security-Policy" content="script-src * \'unsafe-inline\' blob: data:"/>'
            f'<base href="{origin}/"/>'
            '<link rel="stylesheet" href="http://example.com/remote.css"/>'
            '<link rel="prefetch" href="http://example.com/prefetch"/>'
            '<style>@font-face { font-family: Remote; src: url(http://example.com/remote.woff2); }'
            ' h2 { font-family: Remote, serif; background-image: url(http://example.com/bg.png); }</style>'
            f'<script>{mark.format("inline-head")}</script>'
            '<script src="evil.js"></script>'
            f'<script src="data:text/javascript,{mark.format("data-src").replace(" ", "%20")}"></script>'
            f'<script src="{origin}{js_url}"></script>')
    body = f"""<h1 id="top">A hostile book</h1>
<h2 onclick="{mark.format('onclick')}">Nothing of this book may run.</h2>
<img src="missing.png" alt="a broken picture" onerror="{mark.format('onerror')}"/>
<img src="http://example.com/remote.png" alt="a remote picture"/>
<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><script>{mark.format('svg-script')}</script></svg>
<p><a href="javascript:{mark.format('javascript-link')}">A javascript: link</a></p>
<p><a id="out" href="https://example.com/out">A link to another site</a></p>
<form id="evil" action="{origin}/delete_all" method="post" target="_top">
<button type="submit" class="next">Next page &#8594;</button>
</form>
<form action="{origin}/message" method="post"><input type="hidden" name="message" value="posted by a book"/>
<input type="submit" value="Continue reading"/></form>
<script>{mark.format('autosubmit')}; document.getElementById('evil').submit()</script>
<iframe src="{origin}/" title="the board"></iframe>
<iframe src="http://example.com/" title="another site"></iframe>
<iframe srcdoc="&lt;script&gt;{mark.format('srcdoc').replace("'", '&#39;')}&lt;/script&gt;" title="srcdoc"></iframe>
<object data="http://example.com/object.swf" type="application/x-shockwave-flash"></object>
<embed src="http://example.com/embed.swf"/>
<audio src="http://example.com/remote.mp3" autoplay="autoplay"></audio>
<p>{'Plain text after the traps. ' * 40}</p>"""
    gadget = f"""<h1>A page that looks like a board</h1>
<input id="boardInput"/><button id="themeToggle">.</button><span id="liveDot"></span>
<textarea id="message">posted by wpaste's own script, from a book</textarea>
<button id="deleteAllBtn" class="next">Next page &#8594;</button>
<div id="messages"></div>
<p>{'Plain text after the board look-alike. ' * 40}</p>
<script src="{origin}/static/js/scripts.js"></script>"""
    files = {'META-INF/container.xml': CONTAINER, 'OEBPS/evil.js': HOSTILE_JS,
             'OEBPS/chapter1.xhtml': xhtml('Traps', body, head),
             'OEBPS/chapter2.xhtml': xhtml('Gadget', gadget, f'<script>{mark.format("inline-gadget")}</script>'),
             'OEBPS/chapter3.xhtml': xhtml('Refresh', '<h1>A page that sends its frame elsewhere</h1>' +
                                           '<p>A plain page.</p>' * 30,
                                           '<meta http-equiv="refresh" content="1; url=http://example.com/refresh"/>')}
    manifest = [('nav', 'nav.xhtml', 'application/xhtml+xml', 'nav'),
                ('js', 'evil.js', 'application/javascript', None),
                ('c1', 'chapter1.xhtml', 'application/xhtml+xml', 'scripted remote-resources'),
                ('c2', 'chapter2.xhtml', 'application/xhtml+xml', 'scripted remote-resources'),
                ('c3', 'chapter3.xhtml', 'application/xhtml+xml', None)]
    files['OEBPS/nav.xhtml'] = nav([('chapter1.xhtml', 'Traps'), ('chapter2.xhtml', 'Gadget'),
                                   ('chapter3.xhtml', 'Refresh')])
    files['OEBPS/content.opf'] = package('A hostile book', manifest, ['c1', 'c2', 'c3'], ident)
    return make_epub(files)


def fixed_layout_book(ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000f1'):
    """Three pre-paginated pages of 600 x 800, each a colour and its number."""
    files = {'META-INF/container.xml': CONTAINER}
    manifest = [('nav', 'nav.xhtml', 'application/xhtml+xml', 'nav')]
    colours = ['#d9484d', '#25c065', '#3457d5']
    for n, colour in enumerate(colours, 1):
        files[f'OEBPS/page{n}.xhtml'] = xhtml(
            f'Page {n}', f'<div class="page" style="width: 600px; height: 800px; background: {colour}; color: #fff; '
            f'font: bold 120px sans-serif; display: flex; align-items: center; justify-content: center;">{n}</div>',
            '<meta name="viewport" content="width=600, height=800"/><style>body { margin: 0; }</style>')
        manifest.append((f'p{n}', f'page{n}.xhtml', 'application/xhtml+xml', None))
    files['OEBPS/nav.xhtml'] = nav([(f'page{n}.xhtml', f'Page {n}') for n in range(1, 4)])
    files['OEBPS/content.opf'] = package('A fixed-layout book', manifest, ['p1', 'p2', 'p3'], ident,
                                         layout='pre-paginated')
    return make_epub(files)


def broken_book():
    """An EPUB's first bytes, then the zip cut short: no central directory, so no zip reader can list it."""
    book = plain_book(title='A broken book')
    return book[:len(book) * 3 // 5]


FONT_ENCRYPTION = """<?xml version="1.0" encoding="UTF-8"?>
<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" xmlns:enc="http://www.w3.org/2001/04/xmlenc#">
  <enc:EncryptedData>
    <enc:EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/>
    <enc:CipherData><enc:CipherReference URI="OEBPS/font.otf"/></enc:CipherData>
  </enc:EncryptedData>
</encryption>
"""


def obfuscated_font_book(ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000f0'):
    """A plain book with a font listed as obfuscated by the IDPF algorithm (its bytes are no real font: what is
    checked is whether the book opens at all)."""
    with zipfile.ZipFile(io.BytesIO(plain_book(title='A book with an obfuscated font', ident=ident))) as z:
        files = {name: z.read(name) for name in z.namelist() if name != 'mimetype'}
    files['META-INF/encryption.xml'] = FONT_ENCRYPTION
    files['OEBPS/font.otf'] = bytes(range(256)) * 8
    files['OEBPS/style.css'] = STYLE + '@font-face { font-family: Book; src: url(font.otf); }\nbody { font-family: Book, serif; }\n'
    opf = files['OEBPS/content.opf'].decode()
    files['OEBPS/content.opf'] = opf.replace(
        '<item id="css"', '<item id="font" href="font.otf" media-type="font/otf"/>\n    <item id="css"')
    return make_epub(files)


def write_books(outdir, origin='http://localhost:8000', js_url='/file/none'):
    """The books for a browser check, into `outdir`; their names."""
    books = {'plain.epub': plain_book(), 'hostile.epub': hostile_book(origin, js_url),
             'fixed-layout.epub': fixed_layout_book(), 'broken.epub': broken_book(),
             'obfuscated-font.epub': obfuscated_font_book(),
             'second.epub': plain_book(title='A second book', ident='urn:uuid:5f0d2c8e-0000-4000-8000-000000000002')}
    for name, data in books.items():
        with open(os.path.join(outdir, name), 'wb') as f:
            f.write(data)
    return sorted(books)


if __name__ == '__main__':
    print('\n'.join(write_books(*sys.argv[1:4])))
