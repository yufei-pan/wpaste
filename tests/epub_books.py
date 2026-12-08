'''EPUB books for the epub plugin's tests and its browser checks, made here from text, so no binary is checked in.

    make_epub(files, ...)   a zip laid out as an EPUB (or, by its options, one that only looks like one)
    plain_book(...)         a small valid EPUB 3: three chapters of numbered paragraphs, a style sheet and a picture

Run as a script to write the books into a folder for a browser check (python3 -I, so nothing is imported from beside
the script):

    python3 -I tests/epub_books.py OUTDIR
'''
import io
import os
import sys
import zipfile
from xml.sax.saxutils import escape

MIMETYPE = b'application/epub+zip'

CONTAINER = '''<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
'''


def make_epub(files, mimetype_first=True, mimetype_stored=True):
    '''A zip with the entry `mimetype` (application/epub+zip), then `files` ({name: text or bytes}, deflated). By the
    OCF rule `mimetype` comes first and stored: either option set False makes a zip that only looks like an EPUB.'''
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        def mimetype():
            z.writestr(zipfile.ZipInfo('mimetype'), MIMETYPE,
                       compress_type=zipfile.ZIP_STORED if mimetype_stored else zipfile.ZIP_DEFLATED)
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


def write_books(outdir):
    '''The books for a browser check, into `outdir`; their names.'''
    books = {'plain.epub': plain_book()}
    for name, data in books.items():
        with open(os.path.join(outdir, name), 'wb') as f:
            f.write(data)
    return sorted(books)


if __name__ == '__main__':
    print('\n'.join(write_books(sys.argv[1])))
