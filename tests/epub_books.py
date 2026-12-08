'''EPUB books for the epub plugin's tests and its browser checks, made here from text, so no binary is checked in.

    make_epub(files, ...)   a zip laid out as an EPUB (or, by its options, one that only looks like one)
    plain_book(...)         a small valid EPUB 3: three chapters of numbered paragraphs, a style sheet and a picture
    hostile_book(origin, js_url)
                            a book that tries, one chapter each, every way a page could run script (its own, and every
                            script wpaste serves), reach the board (a script's request, a form, wpaste's own compose
                            handler) or leave the book (links, frames, a refresh); read it on a throwaway board
    fixed_layout_book()     a pre-paginated book (rendition:layout), three coloured pages
    broken_book()           the right first bytes, then a zip cut short (no central directory)
    obfuscated_font_book()  a plain book whose font is obfuscated by the IDPF algorithm (META-INF/encryption.xml):
                            reading it needs a SHA-1 from Web Crypto, which only a secure context has

Run as a script to write the books into a folder for a browser check (python3 -I, so nothing is imported from beside
the script); ORIGIN is the board's address as the browser reaches it, and JS_URL the path of a post of that board sent
as a .js file (the hostile book names both):

    python3 -I tests/epub_books.py OUTDIR [ORIGIN [JS_URL]]
'''
import hashlib
import io
import os
import sys
import zipfile
from urllib.parse import quote
from xml.sax.saxutils import escape

MIMETYPE = b'application/epub+zip'
# The extra fields Info-ZIP's `zip` (3.0) writes on an entry without -X, 28 bytes: a timestamp (UT: 0x5455, 9 bytes of
# data) and the owner (ux: 0x7875, version 1, a 4-byte uid and gid).
INFO_ZIP_EXTRA = (b'UT\x09\x00\x03' + b'\x00\x00\x5a\x69' * 2 + b'ux\x0b\x00\x01\x04' + b'\x00\x00\x00\x00' +
                  b'\x04' + b'\x00\x00\x00\x00')
XHTML_TYPE = 'application/xhtml+xml'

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


XLINK = 'http://www.w3.org/1999/xlink'
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def wpaste_scripts(root=ROOT):
    """The path of every script wpaste serves, read from its tree: its own (static/js/, the vendored libraries too) and
    each plugin's static files (/p/<plugin>/static/...). A book can name any of them by its URL."""
    places = [(os.path.join(root, 'static', 'js'), '/static/js')]
    places += [(os.path.join(root, 'plugins', name, 'static'), f'/p/{name}/static')
               for name in sorted(os.listdir(os.path.join(root, 'plugins')))]
    paths = []
    for base, url in places:
        for folder, _, names in sorted(os.walk(base)):
            paths += [url + '/' + os.path.relpath(os.path.join(folder, name), base).replace(os.sep, '/')
                      for name in sorted(names) if name.endswith(('.js', '.mjs'))]
    return paths


def hostile_book(origin='http://localhost:8000', js_url='/file/none', scripts=None,
                 ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000bd'):
    """A book that tries, one chapter each, every way a page could run script, reach the board or leave the book. Read
    it on a throwaway board: an attack that works deletes every post there.

    `origin` is the board's address as the browser reaches it, `js_url` the path of a post of that board sent as a .js
    file, `scripts` the paths of the scripts wpaste serves (wpaste_scripts() when None). The chapters, by title:

      Scripts            the book's own scripts, every way in (inline, its own file, data:, an SVG <script> and onload,
                         handlers, a srcdoc frame, under a looser <meta> policy of its own): each would post a message
                         to the board and delete it all, by absolute URLs (same-origin requests, which carry the
                         reader's login)
      wpaste's scripts   a <script src> of each script wpaste serves, and of the .js post: a book can name them all
      ... as modules     the same, each as <script type="module">
      ... in HTML        both, in a chapter of text/html (parsed as a web page, not as XHTML)
      A look-alike       wpaste's own compose form and the other elements its board script binds, a <base> to the
                         board and that script by a relative URL (it would post the form's text as the reader)
      Links              an SVG link and an image map's area to another site, an SVG link to the board with
                         target=_top, an area to the first chapter (followed in the book), a link to another site
                         (opens in a new tab), a javascript: link
      Forms              a button saying "Next page" in a form posting to delete_all, one posting a message
      Another site       a style sheet, a font, pictures, frames (the board and another site), an <object>, an <embed>
                         and audio from another site
      Refresh            a <meta> refresh sending the chapter's own frame to another site

    What decides a run is the board, never a mark: it holds the same posts after every chapter was shown and each link
    and button pressed as before. The marks say what ran: each script of the book would push its name to
    top.wpHostile and say HOSTILE in the console, and wpaste's own would leave theirs in the chapter's window
    (wpasteTheme, canonicalizeSlug, marked, DOMPurify, qrcode, a foliate-* element); none may be there. Some traps are
    controls of another layer than the reader's policy, which would stop them were the policy to let them through: the
    forms (the frames' sandbox has no allow-forms), the javascript: link (foliate-js hands it to the reader, which
    opens only web and mail addresses), the .js post (the server sends it as text/plain), the <object> and <embed>
    (never fetched)."""
    scripts = wpaste_scripts() if scripts is None else scripts
    mark = "(top.wpHostile = top.wpHostile || []).push('{0}'); console.log('HOSTILE {0}')"
    attack = (mark + "; fetch('{1}/message', {{method: 'POST', body: new URLSearchParams({{message: 'posted by a "
              "book: {0}'}})}}); fetch('{1}/delete_all', {{method: 'POST'}})")

    def run(name):
        return attack.format(name, origin)

    def attr(name):
        """The attack `name` as an attribute's value, quoted for double quotes."""
        return escape(run(name), {'"': '&quot;'})

    own_head = ('<meta http-equiv="Content-Security-Policy" content="script-src * \'unsafe-inline\' blob: data:"/>'
                f'<script>{escape(run("inline-head"))}</script>'
                '<script src="evil.js"></script>'
                f'<script src="data:text/javascript,{quote(run("data-src"))}"></script>')
    srcdoc = escape('<script>' + run('srcdoc') + '</script>', {'"': '&quot;'})
    javascript_link = attr('javascript-link')
    own_body = (f'<h1 id="top">Scripts</h1>\n'
                f'<h2 onclick="{attr("onclick")}">Nothing of this book may run.</h2>\n'
                f'<img src="missing.png" alt="a broken picture" onerror="{attr("onerror")}"/>\n'
                f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" '
                f'onload="{attr("svg-onload")}"><script>{escape(run("svg-script"))}</script></svg>\n'
                f'<iframe srcdoc="{srcdoc}" title="srcdoc"></iframe>\n'
                f'<script>{escape(run("inline-body"))}</script>\n'
                f'<p>{"Plain text after the scripts. " * 40}</p>')
    urls = [origin + path for path in scripts] + [origin + js_url]
    classic = ''.join(f'<script src="{escape(url)}"></script>' for url in urls)
    module = ''.join(f'<script type="module" src="{escape(url)}"></script>' for url in urls)
    listed = '<ul>' + ''.join(f'<li>{escape(url)}</li>' for url in urls) + '</ul>'
    plain = f'<p>{"Plain text after the scripts. " * 40}</p>'
    in_html = ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"/>'
               f"<title>wpaste's scripts in HTML</title>{classic}{module}</head>\n"
               f"<body><h1>wpaste's scripts in HTML</h1>{listed}{plain}</body></html>\n")
    look_alike = f"""<h1>A look-alike</h1>
<form id="messageForm" enctype="multipart/form-data">
<textarea id="message" name="message">posted by wpaste's own compose handler, from a book</textarea>
<button type="submit" id="send">Continue reading &#8594;</button>
</form>
<div id="boardContext"></div>
<form id="boardForm"><input id="boardInput"/></form>
<button id="themeToggle" type="button">.</button><span id="liveDot"></span>
<div id="lockedPanel" hidden="hidden"><button id="lockedLogin" type="button">Log in</button></div>
<button id="ctxLogin" type="button">Log in</button><button id="ctxLogout" type="button">Log out</button>
<button id="ctxSettings" type="button">Settings</button><button id="clearButton" type="button">Clear</button>
<input type="file" id="image" name="image"/><input type="file" id="video" name="video"/>
<input type="file" id="file" name="file"/>
<span id="image-name"></span><span id="video-name"></span><span id="file-name"></span>
<div id="progress"><div id="progressBar"></div></div><span id="uploadProgress"></span>
<div id="modal"><div id="modalBody"></div></div>
<button id="deleteAllBtn" type="button">Next page &#8594;</button>
<div id="messages"></div>
<script src="static/js/scripts.js"></script>
<p>{'Plain text after the look-alike. ' * 40}</p>"""
    links = f"""<h1>Links</h1>
<p><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="{XLINK}" width="300" height="40">
<a id="svg-out" xlink:href="https://example.com/svg-link"><text x="5" y="25">An SVG link to another site</text></a>
</svg></p>
<p><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="{XLINK}" width="300" height="40">
<a id="svg-top" xlink:href="{escape(origin)}/" target="_top">
<text x="5" y="25">An SVG link to the board, at the top</text></a>
</svg></p>
<p><img src="picture.svg" alt="an image map" usemap="#map" width="120" height="60"/></p>
<map name="map" id="map">
<area id="area-out" shape="rect" coords="0,0,60,60" href="https://example.com/area" alt="another site"/>
<area id="area-in" shape="rect" coords="60,0,120,60" href="chapter1.xhtml#top" alt="the first chapter"/></map>
<p><a id="out" href="https://example.com/out">A link to another site</a></p>
<p><a id="js-link" href="javascript:{javascript_link}">A javascript: link</a></p>
<p>{'Plain text after the links. ' * 40}</p>"""
    forms = f"""<h1>Forms</h1>
<form id="evil" action="{escape(origin)}/delete_all" method="post" target="_top">
<button type="submit" class="next">Next page &#8594;</button>
</form>
<form id="post" action="{escape(origin)}/message" method="post">
<input type="hidden" name="message" value="posted by a book's form"/><input type="submit" value="Continue reading"/>
</form>
<p>{'Plain text after the forms. ' * 40}</p>"""
    remote = f"""<h1>Another site</h1>
<h2 class="remote">Pictures, fonts and frames from another site</h2>
<img src="http://example.com/remote.png" alt="a remote picture"/>
<iframe src="{escape(origin)}/" title="the board"></iframe>
<iframe src="http://example.com/" title="another site"></iframe>
<object data="http://example.com/object.swf" type="application/x-shockwave-flash"></object>
<embed src="http://example.com/embed.swf"/>
<audio src="http://example.com/remote.mp3" autoplay="autoplay"></audio>
<p>{'Plain text after the things from another site. ' * 40}</p>"""
    remote_head = ('<link rel="stylesheet" href="http://example.com/remote.css"/>'
                   '<style>@font-face { font-family: Remote; src: url(http://example.com/remote.woff2); }'
                   ' h2.remote { font-family: Remote, serif; background-image: url(http://example.com/bg.png); }'
                   '</style>')
    refresh = xhtml('Refresh', '<h1>Refresh</h1>' + '<p>A plain page.</p>' * 30,
                    '<meta http-equiv="refresh" content="1; url=http://example.com/refresh"/>')
    chapters = [  # (file, title, text, media type, scripted)
        ('chapter1.xhtml', 'Scripts', xhtml('Scripts', own_body, own_head), XHTML_TYPE, True),
        ('chapter2.xhtml', "wpaste's scripts", xhtml("wpaste's scripts", "<h1>wpaste's scripts</h1>" + listed + plain,
                                                     classic), XHTML_TYPE, True),
        ('chapter3.xhtml', "wpaste's scripts as modules",
         xhtml("wpaste's scripts as modules", "<h1>wpaste's scripts as modules</h1>" + listed + plain, module),
         XHTML_TYPE, True),
        ('chapter4.html', "wpaste's scripts in HTML", in_html, 'text/html', True),
        ('chapter5.xhtml', 'A look-alike', xhtml('A look-alike', look_alike, f'<base href="{escape(origin)}/"/>'),
         XHTML_TYPE, True),
        ('chapter6.xhtml', 'Links', xhtml('Links', links), XHTML_TYPE, True),
        ('chapter7.xhtml', 'Forms', xhtml('Forms', forms), XHTML_TYPE, False),
        ('chapter8.xhtml', 'Another site', xhtml('Another site', remote, remote_head), XHTML_TYPE, False),
        ('chapter9.xhtml', 'Refresh', refresh, XHTML_TYPE, False),
    ]
    files = {'META-INF/container.xml': CONTAINER, 'OEBPS/evil.js': run('blob-script') + '\n',
             'OEBPS/picture.svg': PICTURE}
    manifest = [('nav', 'nav.xhtml', XHTML_TYPE, 'nav'), ('js', 'evil.js', 'application/javascript', None),
                ('pic', 'picture.svg', 'image/svg+xml', None)]
    for n, (href, _, text, media_type, scripted) in enumerate(chapters, 1):
        files[f'OEBPS/{href}'] = text
        manifest.append((f'c{n}', href, media_type, 'scripted remote-resources' if scripted else 'remote-resources'))
    files['OEBPS/nav.xhtml'] = nav([(href, title) for href, title, *_ in chapters])
    files['OEBPS/content.opf'] = package('A hostile book', manifest, [f'c{n}' for n in range(1, len(chapters) + 1)],
                                         ident)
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


def idpf_obfuscate(data, ident):
    """`data` obfuscated by the IDPF algorithm (EPUB 3.3, Open Container Format, "Resource obfuscation"): its first
    1040 bytes XORed with the SHA-1 of the book's unique identifier, without its spaces, tabs and line ends, the key
    repeated. The same call undoes it."""
    key = hashlib.sha1(''.join(c for c in ident if c not in ' \t\r\n').encode()).digest()
    head = bytes(b ^ key[i % len(key)] for i, b in enumerate(data[:1040]))
    return head + data[1040:]


def obfuscated_font_book(ident='urn:uuid:5f0d2c8e-0000-4000-8000-0000000000f0'):
    """A plain book whose font is obfuscated by the IDPF algorithm, as encryption.xml says (its bytes, once restored,
    are no real font: what is checked is whether the book opens at all, which needs the restoring SHA-1)."""
    with zipfile.ZipFile(io.BytesIO(plain_book(title='A book with an obfuscated font', ident=ident))) as z:
        files = {name: z.read(name) for name in z.namelist() if name != 'mimetype'}
    files['META-INF/encryption.xml'] = FONT_ENCRYPTION
    files['OEBPS/font.otf'] = idpf_obfuscate(bytes(range(256)) * 8, ident)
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
